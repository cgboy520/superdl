"""Kube over the API server: kubernetes_asyncio transport, models and configuration."""

import asyncio
import copy
import json
import re
from collections.abc import AsyncGenerator, Mapping
from typing import Any, Literal

import aiohttp
from kubernetes_asyncio import client, config
from kubernetes_asyncio.client.exceptions import ApiException

from app.core.k8s.kube import (
    FIELD_MANAGER,
    Kind,
    KubeError,
    Propagation,
    WatchEvent,
    from_dict,
)

_APPLY = "application/apply-patch+yaml"
_MERGE = "application/merge-patch+json"
_PAGE_SIZE = 500
#: The server ends a watch after this long; the caller lists and watches again.
WATCH_SECONDS = 300


_NAMESPACED_PATH = re.compile(r"/namespaces/([^/]+)/")
#: KubeError.reason of a call into a namespace that does not exist.
_NO_NAMESPACE = "NamespaceNotFound"


def _error(exc: ApiException) -> KubeError:
    message = ""
    try:
        message = str(json.loads(exc.body or "{}").get("message") or "")
    except (TypeError, ValueError):
        message = str(exc.body or "")[:500]
    return KubeError(exc.status or 0, exc.reason or "", message)


class RealKube:
    def __init__(
        self, *, connect_timeout: float, read_timeout: float, kubeconfig: str | None = None
    ) -> None:
        """In-cluster credentials first, then kubeconfig (None = the default location)."""
        self._kubeconfig = kubeconfig
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._api: client.ApiClient | None = None
        self._loading = asyncio.Lock()

    def _timeout(self, read: float) -> aiohttp.ClientTimeout:
        return aiohttp.ClientTimeout(
            connect=self._connect_timeout, sock_connect=self._connect_timeout, sock_read=read
        )

    async def _client(self) -> client.ApiClient:
        if self._api is None:
            async with self._loading:
                if self._api is None:
                    configuration = client.Configuration()
                    try:
                        config.load_incluster_config(client_configuration=configuration)
                    except config.ConfigException:
                        await config.load_kube_config(
                            config_file=self._kubeconfig, client_configuration=configuration
                        )
                    self._api = client.ApiClient(configuration)
        return self._api

    async def close(self) -> None:
        if self._api is not None:
            await self._api.close()
            self._api = None

    async def _call(
        self,
        method: str,
        path: str,
        *,
        query: list[tuple[str, str]] | None = None,
        body: Any = None,
        content_type: str | None = None,
        response_type: str = "object",
    ) -> Any:
        api = await self._client()
        headers = {"Accept": "application/json"}
        if content_type:
            headers["Content-Type"] = content_type
        try:
            return await api.call_api(
                path,
                method,
                query_params=query or [],
                header_params=headers,
                body=body,
                response_types_map={200: response_type, 201: response_type, 202: response_type},
                auth_settings=["BearerToken"],
                _return_http_data_only=True,
                _request_timeout=self._timeout(self._read_timeout),
            )
        except ApiException as exc:
            error = _error(exc)
            if error.status == 403 and await self._namespace_missing(path):
                raise KubeError(404, _NO_NAMESPACE, error.message) from exc
            raise error from exc
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise KubeError(0, type(exc).__name__, str(exc)) from exc

    async def _namespace_missing(self, path: str) -> bool:
        """True when path names an object inside a namespace that does not exist. Access inside
        a tenant namespace comes from a binding in it, so the API server refuses (403) where it
        would otherwise answer not found."""
        match = _NAMESPACED_PATH.search(path)
        if match is None:
            return False
        api = await self._client()
        try:
            await api.call_api(
                f"/api/v1/namespaces/{match.group(1)}",
                "GET",
                header_params={"Accept": "application/json"},
                response_types_map={200: "object"},
                auth_settings=["BearerToken"],
                _return_http_data_only=True,
                _request_timeout=self._timeout(self._read_timeout),
            )
        except ApiException as exc:
            return exc.status == 404
        except (aiohttp.ClientError, TimeoutError):
            return False
        return False

    @staticmethod
    def _body(kind: Kind, obj: Any) -> Any:
        """obj with apiVersion and kind filled in (both are required by server-side apply)."""
        if isinstance(obj, dict):
            return {**obj, "apiVersion": kind.api_version, "kind": kind.kind}
        typed = copy.copy(obj)
        typed.api_version = kind.api_version
        typed.kind = kind.kind
        return typed

    @staticmethod
    def _ref(obj: Any) -> tuple[str, str | None]:
        if isinstance(obj, dict):
            meta = obj.get("metadata") or {}
            return str(meta.get("name") or ""), meta.get("namespace")
        return obj.metadata.name, obj.metadata.namespace

    async def apply(self, kind: Kind, obj: Any) -> Any:
        name, namespace = self._ref(obj)
        return await self._call(
            "PATCH",
            kind.path(namespace, name),
            query=[("fieldManager", FIELD_MANAGER), ("force", "true")],
            body=self._body(kind, obj),
            content_type=_APPLY,
            response_type=kind.model or "object",
        )

    async def create(self, kind: Kind, obj: Any) -> Any:
        namespace = self._ref(obj)[1]
        return await self._call(
            "POST",
            kind.path(namespace),
            query=[("fieldManager", FIELD_MANAGER)],
            body=self._body(kind, obj),
            content_type="application/json",
            response_type=kind.model or "object",
        )

    async def get(self, kind: Kind, name: str, namespace: str | None = None) -> Any:
        try:
            return await self._call(
                "GET", kind.path(namespace, name), response_type=kind.model or "object"
            )
        except KubeError as exc:
            if exc.not_found:
                return None
            raise

    async def list(
        self,
        kind: Kind,
        *,
        namespace: str | None = None,
        labels: str | None = None,
        fields: str | None = None,
    ) -> list[Any]:
        items: list[Any] = []
        cont: str | None = None
        while True:
            query = [("limit", str(_PAGE_SIZE))]
            if labels:
                query.append(("labelSelector", labels))
            if fields:
                query.append(("fieldSelector", fields))
            if cont:
                query.append(("continue", cont))
            try:
                page = await self._call(
                    "GET",
                    kind.path(namespace),
                    query=query,
                    response_type=f"{kind.model}List" if kind.model else "object",
                )
            except KubeError as exc:
                if exc.reason == _NO_NAMESPACE:
                    return items
                raise
            if kind.model:
                items.extend(page.items or [])
                cont = getattr(page.metadata, "_continue", None)
            else:
                items.extend(page.get("items") or [])
                cont = (page.get("metadata") or {}).get("continue")
            if not cont:
                return items

    async def delete(
        self,
        kind: Kind,
        name: str,
        namespace: str | None = None,
        *,
        grace_seconds: int | None = None,
        propagation: Propagation | None = None,
    ) -> bool:
        query: list[tuple[str, str]] = []
        if grace_seconds is not None:
            query.append(("gracePeriodSeconds", str(grace_seconds)))
        if propagation is not None:
            query.append(("propagationPolicy", propagation))
        try:
            await self._call("DELETE", kind.path(namespace, name), query=query)
        except KubeError as exc:
            if exc.not_found:
                return False
            raise
        return True

    async def patch(
        self,
        kind: Kind,
        name: str,
        body: Mapping[str, Any],
        namespace: str | None = None,
        *,
        subresource: Literal["status"] | None = None,
    ) -> Any:
        path = kind.path(namespace, name)
        return await self._call(
            "PATCH",
            f"{path}/{subresource}" if subresource else path,
            query=[("fieldManager", FIELD_MANAGER)],
            body=dict(body),
            content_type=_MERGE,
            response_type=kind.model or "object",
        )

    async def watch(
        self,
        kind: Kind,
        *,
        namespace: str | None = None,
        labels: str | None = None,
        resource_version: str | None = None,
    ) -> AsyncGenerator[WatchEvent]:
        api = await self._client()
        query = [("watch", "true"), ("timeoutSeconds", str(WATCH_SECONDS))]
        if labels:
            query.append(("labelSelector", labels))
        if resource_version:
            query.append(("resourceVersion", resource_version))
        try:
            response = await api.call_api(
                kind.path(namespace),
                "GET",
                query_params=query,
                header_params={"Accept": "application/json"},
                auth_settings=["BearerToken"],
                _return_http_data_only=True,
                _preload_content=False,
                _request_timeout=self._timeout(WATCH_SECONDS + self._read_timeout),
            )
        except (ApiException, aiohttp.ClientError, TimeoutError) as exc:
            raise KubeError(getattr(exc, "status", 0) or 0, type(exc).__name__, str(exc)) from exc
        async with response:
            if response.status != 200:
                raise KubeError(response.status, response.reason or "", await response.text())
            try:
                async for line in response.content:
                    event = json.loads(line)
                    if event.get("type") == "ERROR":
                        status = event.get("object") or {}
                        raise KubeError(
                            int(status.get("code") or 0),
                            str(status.get("reason") or ""),
                            str(status.get("message") or ""),
                        )
                    if event.get("type") not in ("ADDED", "MODIFIED", "DELETED"):
                        continue
                    obj = event["object"]
                    if kind.model:
                        obj = from_dict(kind, obj)
                    yield WatchEvent(event["type"], obj)
            except (aiohttp.ClientError, TimeoutError) as exc:
                raise KubeError(0, type(exc).__name__, str(exc)) from exc

    async def resource_version(self, kind: Kind) -> str:
        page = await self._call("GET", kind.path(), query=[("limit", "1")])
        return str((page.get("metadata") or {}).get("resourceVersion") or "")

    async def version(self) -> str:
        info = await self._call("GET", "/version")
        return str(info.get("gitVersion") or "")
