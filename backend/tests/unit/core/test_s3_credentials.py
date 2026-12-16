"""S3 credentials come from LK_S3_* when set (Vercel withholds AWS_* from the API service), else boto3's own chain."""

from __future__ import annotations

from types import SimpleNamespace

from pydantic import SecretStr

from app.platform.files.storage import s3_credentials


def _settings(key: str | None = None, secret: str | None = None, token: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        s3_access_key_id=key,
        s3_secret_access_key=SecretStr(secret) if secret is not None else None,
        s3_session_token=SecretStr(token) if token is not None else None,
    )


def test_unset_leaves_the_standard_chain() -> None:
    assert s3_credentials(_settings()) is None


def test_half_set_leaves_the_standard_chain() -> None:
    assert s3_credentials(_settings(key="id-only")) is None
    assert s3_credentials(_settings(secret="secret-only")) is None
    assert s3_credentials(_settings(key="id", secret="")) is None


def test_key_and_secret_are_passed_explicitly() -> None:
    assert s3_credentials(_settings(key="id", secret="s3cret")) == {
        "aws_access_key_id": "id", "aws_secret_access_key": "s3cret"}


def test_session_token_only_when_given() -> None:
    assert s3_credentials(_settings(key="id", secret="s3cret", token="tok"))["aws_session_token"] == "tok"
    assert "aws_session_token" not in s3_credentials(_settings(key="id", secret="s3cret", token=""))
