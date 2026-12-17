"""Identity verification (KYC) providers behind one protocol; only Aliyun financial-grade face
verification is implemented. Two steps: `start` returns the provider page the browser opens,
`check` reads the outcome once the browser is back. Identity numbers are stored masked plus as a
keyed digest, never in clear."""

from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import uuid4

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.aliyun import rpc_call
from app.core.platform_config import RuntimeConfig, get_runtime_config

KycDevice = Literal["pc", "mobile"]
KycState = Literal["passed", "failed", "pending"]


@dataclass(frozen=True)
class KycSubject:
    user_id: int
    full_name: str
    identity_number: str
    ip: str | None


@dataclass(frozen=True)
class KycStart:
    """`ref` identifies the verification at the provider; `url` is the page the browser opens."""

    ref: str
    url: str


@dataclass(frozen=True)
class KycOutcome:
    """`pending` = not finished, abandoned or still processing at the provider."""

    state: KycState
    detail: str | None = None


class KycError(RuntimeError):
    """Channel failure; callers answer 502."""


class KycSubjectInvalid(KycError):
    """The provider refused the name or identity number as malformed; callers answer 400."""


class KycProvider(Protocol):
    name: str

    async def start(
        self, subject: KycSubject, *, meta_info: str, device: KycDevice, return_url: str
    ) -> KycStart:
        """Raises KycError on channel failure."""
        ...

    async def check(self, ref: str) -> KycOutcome:
        """Raises KycError on channel failure."""
        ...


class AliyunFaceProvider:
    """Aliyun financial-grade face verification (cloudauth 2019-03-07, ProductCode ID_PRO: face
    liveness compared with the authoritative ID photo), Web SDK integration. Shanghai first,
    Beijing on a transport error or Code 500."""

    name = "aliyun_face"
    ENDPOINTS = (
        "https://cloudauth.cn-shanghai.aliyuncs.com/",
        "https://cloudauth.cn-beijing.aliyuncs.com/",
    )
    VERSION = "2019-03-07"
    MODEL = "LIVENESS"
    #: DescribeFaceVerify codes for a verification that has not finished (403) or has no record
    #: yet (424: not started, abandoned or processing).
    PENDING_CODES = frozenset({"403", "424"})

    def __init__(
        self,
        access_key_id: str,
        access_key_secret: str,
        scene_id: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._ak = access_key_id
        self._secret = access_key_secret
        self._scene_id = scene_id
        self._transport = transport

    def start_params(
        self, subject: KycSubject, *, meta_info: str, device: KycDevice, return_url: str
    ) -> dict[str, str]:
        """InitFaceVerify business parameters; OuterOrderNo is 32 hex characters."""
        params = {
            "Action": "InitFaceVerify",
            "Version": self.VERSION,
            "SceneId": self._scene_id,
            "OuterOrderNo": uuid4().hex,
            "ProductCode": "ID_PRO",
            "Model": self.MODEL,
            "CertType": "IDENTITY_CARD",
            "CertName": subject.full_name,
            "CertNo": subject.identity_number,
            "MetaInfo": meta_info,
            "ReturnUrl": return_url,
            "CertifyUrlType": "WEB" if device == "pc" else "H5",
            "UserId": str(subject.user_id),
        }
        if subject.ip:
            params["Ip"] = subject.ip
        return params

    async def _call(self, params: dict[str, str]) -> dict:
        last_error = KycError("kyc: no endpoint answered")
        for endpoint in self.ENDPOINTS:
            try:
                body = await rpc_call(
                    endpoint,
                    params,
                    access_key_id=self._ak,
                    access_key_secret=self._secret,
                    transport=self._transport,
                    error_cls=KycError,
                )
            except KycError as exc:
                last_error = exc
                continue
            if str(body.get("Code")) == "500":
                last_error = KycError(f"kyc {params['Action']} 500: {body.get('Message')}")
                continue
            return body
        raise last_error

    async def start(
        self, subject: KycSubject, *, meta_info: str, device: KycDevice, return_url: str
    ) -> KycStart:
        body = await self._call(
            self.start_params(subject, meta_info=meta_info, device=device, return_url=return_url)
        )
        code = str(body.get("Code"))
        if code == "401":
            raise KycSubjectInvalid(f"kyc InitFaceVerify 401: {body.get('Message')}")
        result = body.get("ResultObject") or {}
        if code != "200" or not result.get("CertifyId") or not result.get("CertifyUrl"):
            raise KycError(f"kyc InitFaceVerify rejected: {code} {body.get('Message')}")
        url = str(result["CertifyUrl"])
        if not url.startswith("https://"):
            raise KycError("kyc InitFaceVerify returned a non-https CertifyUrl")
        return KycStart(ref=str(result["CertifyId"]), url=url)

    async def check(self, ref: str) -> KycOutcome:
        body = await self._call(
            {
                "Action": "DescribeFaceVerify",
                "Version": self.VERSION,
                "SceneId": self._scene_id,
                "CertifyId": ref,
            }
        )
        code = str(body.get("Code"))
        if code in self.PENDING_CODES:
            return KycOutcome("pending", code)
        if code == "406":
            return KycOutcome("failed", "invalid_certify_id")
        if code != "200":
            raise KycError(f"kyc DescribeFaceVerify rejected: {code} {body.get('Message')}")
        result = body.get("ResultObject") or {}
        sub_code = result.get("SubCode")
        if result.get("Passed") == "T":
            return KycOutcome("passed", sub_code)
        if result.get("Passed") == "F":
            return KycOutcome("failed", sub_code)
        raise KycError(f"kyc DescribeFaceVerify unexpected Passed: {result.get('Passed')}")


_provider: KycProvider | None = None


def set_kyc_provider(provider: KycProvider | None) -> None:
    """Test seam; None restores construction from config."""
    global _provider
    _provider = provider


def kyc_credentials_complete(cfg: RuntimeConfig) -> bool:
    return bool(
        cfg.real_name_access_key_id and cfg.real_name_access_key_secret and cfg.real_name_scene_id
    )


def build_kyc_provider(cfg: RuntimeConfig) -> KycProvider:
    """Provider for the effective `kyc_provider`; incomplete settings raise KycError."""
    if not kyc_credentials_complete(cfg):
        raise KycError("Aliyun identity-verification settings incomplete (real_name_* keys)")
    return AliyunFaceProvider(
        cfg.real_name_access_key_id, cfg.real_name_access_key_secret, cfg.real_name_scene_id
    )


async def get_kyc_provider(session: AsyncSession) -> KycProvider:
    if _provider is not None:
        return _provider
    return build_kyc_provider(await get_runtime_config(session))


def mask_identity(identity: str) -> str:
    """First 4 + last 2 characters kept, the rest starred."""
    return f"{identity[:4]}{'*' * (len(identity) - 6)}{identity[-2:]}"


def mask_id_name(name: str) -> str:
    """First character kept, the rest starred; one character or empty → one star."""
    if len(name) <= 1:
        return "*"
    return name[0] + "*" * (len(name) - 1)
