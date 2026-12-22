"""最小 S3 兼容对象存储客户端。

只实现 AgentGauge 所需的 List/Get/Put/Head。使用标准库完成 SigV4，避免消费方为了
MinIO 再下载 boto3/minio SDK；MinIO 与 AWS S3 均支持 path-style 请求。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol


class ObjectStore(Protocol):
    """AgentGauge 只依赖的对象存储最小面。"""

    def put_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        if_absent: bool = False,
    ) -> None: ...

    def get_bytes(self, key: str) -> bytes: ...

    def exists(self, key: str) -> bool: ...

    def list_keys(self, prefix: str) -> list[str]: ...


@dataclass(frozen=True)
class S3Config:
    endpoint: str
    bucket: str
    access_key: str
    secret_key: str
    region: str = "us-east-1"
    session_token: str = ""

    @classmethod
    def from_env(cls, prefix: str = "AGENTGAUGE_S3_") -> S3Config:
        def required(name: str) -> str:
            value = os.getenv(prefix + name, "").strip()
            if not value:
                raise ValueError(f"缺少对象存储配置 {prefix}{name}")
            return value

        return cls(
            endpoint=required("ENDPOINT"),
            bucket=required("BUCKET"),
            access_key=required("ACCESS_KEY"),
            secret_key=required("SECRET_KEY"),
            region=os.getenv(prefix + "REGION", "us-east-1").strip() or "us-east-1",
            session_token=os.getenv(prefix + "SESSION_TOKEN", "").strip(),
        )


class S3ObjectStore:
    """无额外依赖的 SigV4 path-style S3/MinIO 客户端。"""

    def __init__(self, config: S3Config, *, timeout: float = 15.0) -> None:
        endpoint = config.endpoint.rstrip("/")
        parsed = urllib.parse.urlsplit(endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("S3 endpoint 必须是 http(s) URL")
        if parsed.query or parsed.fragment:
            raise ValueError("S3 endpoint 不能包含 query 或 fragment")
        self.config = config
        self.timeout = timeout
        self._endpoint = endpoint
        self._endpoint_path = parsed.path.rstrip("/")
        self._host = parsed.netloc

    @staticmethod
    def _quote_path(value: str) -> str:
        return urllib.parse.quote(value, safe="/-_.~")

    @staticmethod
    def _query_string(query: dict[str, str]) -> str:
        pairs = sorted((str(key), str(value)) for key, value in query.items())
        return "&".join(
            f"{urllib.parse.quote(key, safe='-_.~')}="
            f"{urllib.parse.quote(value, safe='-_.~')}"
            for key, value in pairs
        )

    def _request(
        self,
        method: str,
        key: str = "",
        *,
        query: dict[str, str] | None = None,
        body: bytes = b"",
        content_type: str = "application/octet-stream",
        if_absent: bool = False,
    ) -> bytes:
        key = key.lstrip("/")
        bucket_path = f"/{self._quote_path(self.config.bucket)}"
        object_path = f"/{self._quote_path(key)}" if key else ""
        canonical_uri = f"{self._endpoint_path}{bucket_path}{object_path}" or "/"
        canonical_query = self._query_string(query or {})
        now = datetime.now(UTC)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        payload_hash = hashlib.sha256(body).hexdigest()
        headers = {
            "content-type": content_type,
            "host": self._host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if self.config.session_token:
            headers["x-amz-security-token"] = self.config.session_token
        if if_absent:
            headers["if-none-match"] = "*"
        signed_headers = ";".join(sorted(headers))
        canonical_headers = "".join(f"{name}:{headers[name].strip()}\n" for name in sorted(headers))
        canonical_request = "\n".join((
            method,
            canonical_uri,
            canonical_query,
            canonical_headers,
            signed_headers,
            payload_hash,
        ))
        scope = f"{date_stamp}/{self.config.region}/s3/aws4_request"
        string_to_sign = "\n".join((
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical_request.encode()).hexdigest(),
        ))
        signing_key = self._signing_key(date_stamp)
        signature = hmac.new(signing_key, string_to_sign.encode(), hashlib.sha256).hexdigest()
        headers["authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self.config.access_key}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )
        url = self._endpoint + bucket_path + object_path
        if canonical_query:
            url += "?" + canonical_query
        request = urllib.request.Request(
            url,
            data=body if method in {"PUT", "POST"} else None,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise FileNotFoundError(key) from error
            if error.code in {409, 412} and if_absent:
                raise FileExistsError(key) from error
            detail = error.read(2048).decode("utf-8", errors="replace")
            target = key or self.config.bucket
            raise RuntimeError(
                f"S3 {method} {target} -> {error.code}: {detail}"
            ) from error
        except urllib.error.URLError as error:
            target = key or self.config.bucket
            raise RuntimeError(
                f"S3 {method} {target} 连接失败: {error.reason}"
            ) from error

    def _signing_key(self, date_stamp: str) -> bytes:
        key_date = hmac.new(
            ("AWS4" + self.config.secret_key).encode(), date_stamp.encode(), hashlib.sha256
        ).digest()
        key_region = hmac.new(key_date, self.config.region.encode(), hashlib.sha256).digest()
        key_service = hmac.new(key_region, b"s3", hashlib.sha256).digest()
        return hmac.new(key_service, b"aws4_request", hashlib.sha256).digest()

    def put_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        if_absent: bool = False,
    ) -> None:
        self._request(
            "PUT", key, body=data, content_type=content_type, if_absent=if_absent
        )

    def get_bytes(self, key: str) -> bytes:
        return self._request("GET", key)

    def exists(self, key: str) -> bool:
        try:
            self._request("HEAD", key)
        except FileNotFoundError:
            return False
        return True

    def list_keys(self, prefix: str) -> list[str]:
        keys: list[str] = []
        continuation = ""
        while True:
            query = {"list-type": "2", "prefix": prefix.lstrip("/")}
            if continuation:
                query["continuation-token"] = continuation
            root = ET.fromstring(self._request("GET", query=query, content_type="application/xml"))
            for element in root.findall("{*}Contents/{*}Key"):
                if element.text:
                    keys.append(element.text)
            truncated = (root.findtext("{*}IsTruncated") or "").lower() == "true"
            continuation = root.findtext("{*}NextContinuationToken") or ""
            if not truncated or not continuation:
                break
        return sorted(keys)


def object_store_from_env() -> ObjectStore | None:
    """按 ``AGENTGAUGE_STORAGE_BACKEND`` 构造存储；默认 local 保持零配置。"""
    backend = os.getenv("AGENTGAUGE_STORAGE_BACKEND", "local").strip().lower()
    if backend in {"", "local", "filesystem", "file"}:
        return None
    if backend == "s3":
        return S3ObjectStore(S3Config.from_env())
    raise ValueError(f"不支持的 AGENTGAUGE_STORAGE_BACKEND={backend!r}")
