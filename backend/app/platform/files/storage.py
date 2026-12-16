"""Storage backends. ``local_fs`` (``LK_STORAGE_DIR``) is the default; ``s3`` (``LK_STORAGE_BACKEND=s3``, boto3,
any S3-compatible endpoint via ``LK_S3_ENDPOINT_URL``) implements the same ``StorageBackend`` protocol and shares its
contract tests (moto). Credentials come from ``LK_S3_ACCESS_KEY_ID`` / ``LK_S3_SECRET_ACCESS_KEY`` (and an optional
``LK_S3_SESSION_TOKEN``) when set, otherwise from the standard AWS environment / profile chain.
Downloads always stream through the backend: no presigned URLs.

Storage keys are random (``<company_id>/<shard>/<token>``) and never derived from a filename; the backend
validates every key so a key can never escape the storage root.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import threading
import uuid
from pathlib import Path
from typing import BinaryIO, Protocol

from app.core.config import get_settings
from app.core.errors import NotConfigured

_KEY = re.compile(r"^[0-9a-f-]{36}/[0-9a-f]{2}/[0-9a-f]{32}$")


class StorageBackend(Protocol):
    name: str

    def put_file(self, key: str, source: Path) -> None:
        """Move or copy a fully written staging file into storage under ``key``."""

    def open(self, key: str) -> BinaryIO: ...

    def exists(self, key: str) -> bool: ...

    def delete(self, key: str) -> None: ...


def new_storage_key(company_id: uuid.UUID) -> str:
    token = secrets.token_hex(16)
    return f"{company_id}/{token[:2]}/{token}"


class LocalFsStorage:
    name = "local_fs"

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        if not _KEY.match(key):
            raise ValueError("invalid storage key")
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise ValueError("storage key escapes the storage root")
        return path

    def put_file(self, key: str, source: Path) -> None:
        dest = self._path(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        partial = dest.with_name(dest.name + ".partial")
        try:
            os.replace(source, partial)  # same volume: atomic rename of the staging file
        except OSError:
            shutil.copyfile(source, partial)
        with partial.open("r+b") as fh:
            os.fsync(fh.fileno())
        os.replace(partial, dest)

    def open(self, key: str) -> BinaryIO:
        return self._path(key).open("rb")

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


class S3Storage:
    """Objects in one bucket under the same random keys; reads stream from the response body."""

    name = "s3"

    def __init__(self, bucket: str, *, endpoint_url: str | None = None, region: str | None = None,
                 credentials: dict[str, str] | None = None, client: object | None = None) -> None:
        if not bucket:
            raise NotConfigured("Set LK_S3_BUCKET to use the S3 storage backend.", code="not_configured")
        self.bucket = bucket
        if client is None:
            import boto3

            client = boto3.client("s3", endpoint_url=endpoint_url or None, region_name=region or None, **(credentials or {}))
        self._s3 = client

    @staticmethod
    def _key(key: str) -> str:
        if not _KEY.match(key):
            raise ValueError("invalid storage key")
        return key

    def put_file(self, key: str, source: Path) -> None:
        with Path(source).open("rb") as fh:
            self._s3.put_object(Bucket=self.bucket, Key=self._key(key), Body=fh)  # type: ignore[attr-defined]
        Path(source).unlink(missing_ok=True)

    def open(self, key: str) -> BinaryIO:
        try:
            body = self._s3.get_object(Bucket=self.bucket, Key=self._key(key))["Body"]  # type: ignore[attr-defined]
        except Exception as exc:  # botocore ClientError NoSuchKey -> the same error as a missing local file
            if _missing(exc):
                raise FileNotFoundError(key) from None
            raise
        return body  # type: ignore[no-any-return]  # StreamingBody: read(n), close(), context manager

    def exists(self, key: str) -> bool:
        try:
            self._s3.head_object(Bucket=self.bucket, Key=self._key(key))  # type: ignore[attr-defined]
        except Exception as exc:
            if _missing(exc):
                return False
            raise
        return True

    def delete(self, key: str) -> None:
        self._s3.delete_object(Bucket=self.bucket, Key=self._key(key))  # type: ignore[attr-defined]


def _missing(exc: Exception) -> bool:
    code = str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))
    return code in {"404", "NoSuchKey", "NotFound"}


def s3_credentials(settings: object) -> dict[str, str] | None:
    """boto3 keyword credentials from ``LK_S3_*`` when both key parts are set; None leaves boto3's own chain."""
    key_id = getattr(settings, "s3_access_key_id", None)
    secret = getattr(settings, "s3_secret_access_key", None)
    if not key_id or secret is None or not secret.get_secret_value():
        return None
    creds = {"aws_access_key_id": key_id, "aws_secret_access_key": secret.get_secret_value()}
    token = getattr(settings, "s3_session_token", None)
    if token is not None and token.get_secret_value():
        creds["aws_session_token"] = token.get_secret_value()
    return creds


#: the sealed row's name and its AES-GCM associated data (binds the ciphertext to this purpose)
SHARED_NAME = "storage.s3"
_AAD = "files.storage_credential:storage.s3"


def _environment_credentials() -> dict[str, str] | None:
    """The ``AWS_*`` key this process received, if any (what boto3's environment provider would use)."""
    key_id, secret = os.environ.get("AWS_ACCESS_KEY_ID", ""), os.environ.get("AWS_SECRET_ACCESS_KEY", "")
    if not key_id or not secret:
        return None
    creds = {"aws_access_key_id": key_id, "aws_secret_access_key": secret}
    if os.environ.get("AWS_SESSION_TOKEN"):
        creds["aws_session_token"] = os.environ["AWS_SESSION_TOKEN"]
    return creds


def publish_shared_credentials() -> bool:
    """Seal this process's S3 key into ``files_storage_credential`` for processes that do not receive it (the API
    on Vercel). The worker calls this at start; True when a row was written or refreshed."""
    import json

    from app.core.db.engine import session_factory
    from app.platform.files.models import StorageCredential
    from app.platform.identity.crypto import seal

    settings = get_settings()
    creds = s3_credentials(settings) or _environment_credentials()
    if settings.storage_backend != "s3" or creds is None:
        return False
    from datetime import UTC, datetime

    with session_factory()() as s, s.begin():
        row = s.get(StorageCredential, SHARED_NAME, with_for_update=True)
        if row is not None and _unchanged(row, creds):
            return False
        sealed = seal(json.dumps(creds, sort_keys=True).encode(), aad=_AAD)
        if row is None:
            s.add(StorageCredential(name=SHARED_NAME, key_id=sealed.key_id, blob=sealed.blob, updated_at=datetime.now(UTC)))
        else:
            row.key_id, row.blob, row.updated_at = sealed.key_id, sealed.blob, datetime.now(UTC)
    return True


def _unchanged(row: object, creds: dict[str, str]) -> bool:
    """Whether the sealed row already holds ``creds``; an unreadable row (a rotated keyring) counts as changed."""
    import json

    from app.platform.identity.crypto import Sealed, unseal

    try:
        return bool(json.loads(unseal(Sealed(row.key_id, bytes(row.blob)), aad=_AAD)) == creds)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return False


def shared_credentials() -> dict[str, str] | None:
    """The key the worker published, unsealed; None when there is none or it cannot be read."""
    import json

    from app.core.db.engine import session_factory
    from app.platform.files.models import StorageCredential
    from app.platform.identity.crypto import Sealed, unseal

    try:
        with session_factory()() as s:
            row = s.get(StorageCredential, SHARED_NAME)
            if row is None:
                return None
            value = json.loads(unseal(Sealed(row.key_id, bytes(row.blob)), aad=_AAD))
    except Exception:  # noqa: BLE001 - no table yet, no row, a rotated keyring: fall back to boto3's own chain
        return None
    return {k: str(v) for k, v in value.items() if k in {"aws_access_key_id", "aws_secret_access_key", "aws_session_token"}}


def _credentials_for(settings: object) -> dict[str, str] | None:
    """Explicit ``LK_S3_*`` first, then boto3's environment, then the key the worker published."""
    explicit = s3_credentials(settings)
    if explicit is not None or _environment_credentials() is not None:
        return explicit
    return shared_credentials()


_lock = threading.Lock()
_backend: StorageBackend | None = None


def get_storage() -> StorageBackend:
    global _backend
    with _lock:
        if _backend is None:
            settings = get_settings()
            if settings.storage_backend == "s3":
                creds = _credentials_for(settings)
                backend = S3Storage(settings.s3_bucket or "", endpoint_url=settings.s3_endpoint_url,
                                    region=settings.s3_region, credentials=creds)
                if creds is None and _environment_credentials() is None:
                    return backend  # no key yet (the worker may not have published it): look again next time
                _backend = backend
            else:
                _backend = LocalFsStorage(settings.storage_dir)
        return _backend


def set_storage(backend: StorageBackend | None) -> None:
    """Tests and the CLI: replace the process-wide backend (None resets to configuration)."""
    global _backend
    with _lock:
        _backend = backend


def staging_dir() -> Path:
    """Where uploads are spooled while streaming (inside the storage root, so ``put_file`` can rename)."""
    root = getattr(get_storage(), "root", None)
    base = Path(root) if root is not None else get_settings().storage_dir
    path = base / "_staging"
    path.mkdir(parents=True, exist_ok=True)
    return path
