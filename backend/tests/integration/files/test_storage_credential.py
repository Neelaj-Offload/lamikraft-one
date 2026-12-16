"""The worker hands the file store's key to the API through the database, sealed (Vercel withholds AWS_* from the API)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import delete

from app.core.config import get_settings
from app.core.db.engine import session_factory
from app.platform.files import storage
from app.platform.files.models import StorageCredential

pytestmark = pytest.mark.db

KEY = {"aws_access_key_id": "AKIDEXAMPLE", "aws_secret_access_key": "secret/value+example"}


@pytest.fixture
def s3_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    settings = get_settings().model_copy(update={"storage_backend": "s3", "s3_bucket": "files"})
    monkeypatch.setattr(storage, "get_settings", lambda: settings)
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    yield
    with session_factory()() as s, s.begin():
        s.execute(delete(StorageCredential))


def test_the_worker_publishes_and_the_api_reads_the_same_key(s3_settings: None, monkeypatch: pytest.MonkeyPatch) -> None:
    assert storage.shared_credentials() is None                      # nothing published yet
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", KEY["aws_access_key_id"])
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", KEY["aws_secret_access_key"])
    assert storage.publish_shared_credentials() is True              # the worker, which has the variables
    assert storage.publish_shared_credentials() is False             # unchanged: no rewrite
    with session_factory()() as s:
        blob = bytes(s.get(StorageCredential, storage.SHARED_NAME).blob)  # type: ignore[union-attr]
    assert KEY["aws_secret_access_key"].encode() not in blob          # sealed, not plain text
    monkeypatch.delenv("AWS_ACCESS_KEY_ID")
    monkeypatch.delenv("AWS_SECRET_ACCESS_KEY")
    assert storage.shared_credentials() == KEY                       # the API, which has none of its own


def test_a_process_with_its_own_key_never_reads_the_shared_one(s3_settings: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "own")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "own-secret")
    storage.publish_shared_credentials()
    assert storage._credentials_for(storage.get_settings()) is None  # boto3's own environment provider applies
