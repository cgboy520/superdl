"""The one API call the agent makes, with the Pod's service-account token: read a ConfigMap of
its namespace."""

import json
import os
import ssl
import urllib.error
import urllib.request
from typing import Any

SA_DIR = "/var/run/secrets/kubernetes.io/serviceaccount"
TIMEOUT_SECONDS = 5


class KubeError(RuntimeError):
    pass


class Kube:
    def __init__(self, base: str, sa_dir: str = SA_DIR) -> None:
        self._base = base
        self._token_path = os.path.join(sa_dir, "token")
        self._context = ssl.create_default_context(cafile=os.path.join(sa_dir, "ca.crt"))

    @classmethod
    def in_cluster(cls) -> "Kube":
        host = os.environ["KUBERNETES_SERVICE_HOST"]
        port = os.environ["KUBERNETES_SERVICE_PORT"]
        return cls(f"https://[{host}]:{port}" if ":" in host else f"https://{host}:{port}")

    def _get(self, path: str) -> Any:
        # The projected token rotates: read it for every request.
        with open(self._token_path, encoding="ascii") as fh:
            token = fh.read().strip()
        request = urllib.request.Request(self._base + path, method="GET")
        request.add_header("Authorization", f"Bearer {token}")
        request.add_header("Accept", "application/json")
        try:
            with urllib.request.urlopen(
                request, timeout=TIMEOUT_SECONDS, context=self._context
            ) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise KubeError(f"GET {path}: HTTP {exc.code}") from exc
        except (OSError, ValueError) as exc:
            raise KubeError(f"GET {path}: {exc}") from exc

    def configmap_data(self, namespace: str, name: str) -> dict[str, str] | None:
        """The ConfigMap's data, {} when it has none, None when the ConfigMap does not exist."""
        obj = self._get(f"/api/v1/namespaces/{namespace}/configmaps/{name}")
        if obj is None:
            return None
        data = obj.get("data") or {}
        if not isinstance(data, dict):
            raise KubeError("configmap data is not an object")
        return data
