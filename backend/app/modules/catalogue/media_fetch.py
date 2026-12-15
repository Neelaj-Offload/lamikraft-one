"""Product images that arrive as links (``lk import marketplace-catalogue``) and are fetched by the worker.

A link is queued as a product media row with ``source_kind = "import_url"`` and ``ingest_status = "pending"``. The
``catalogue.fetch_url_images`` job downloads pending images in small batches through the same file store as an
upload (type sniffed from the bytes, size limit, de-duplicated by content), then marks each ``stored`` (the first
image of a product becomes primary) or ``failed`` with the reason. A network error leaves the image pending and
ends the run, so the next run retries it. Only https links on the hosts in
``FETCH_HOSTS`` are fetched (the company's own site and Amazon's image CDN): the worker never follows arbitrary URLs.
Events carry ``origin = "import"``, so a bulk load does not raise "Catalogue changed" notices.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

import httpx
from sqlalchemy import exists, select

from app.core.errors import AppError
from app.modules.catalogue import events as ev
from app.modules.catalogue.models import Product, ProductMedia
from app.platform.uow import UnitOfWork

M = ProductMedia
JOB = "catalogue.fetch_url_images"
FETCH_HOSTS = frozenset({"api.lamikraft.com", "m.media-amazon.com", "images-na.ssl-images-amazon.com"})
MAX_BYTES = 15 * 1024 * 1024
BATCH = 60


@dataclass
class FetchSummary:
    stored: int = 0
    failed: int = 0
    #: left pending after a network error (retried on the next run)
    retry: int = 0
    errors: list[str] = field(default_factory=list)


def url_key(url: str) -> str:
    parts = urlsplit(url.strip())
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{parts.path}"[:1000]


def allowed(url: str) -> bool:
    parts = urlsplit(url.strip())
    return parts.scheme == "https" and (parts.hostname or "").lower() in FETCH_HOSTS


def queue_url_images(uow: UnitOfWork, product_id: uuid.UUID, urls: Iterable[str]) -> int:
    """Queue image links for a product; a link already queued, stored or failed for it is skipped. Returns how many
    were queued. Requires ``catalogue.media.manage``."""
    uow.actor.require("catalogue.media.manage")
    known = set(uow.session.scalars(select(M.source_url_key).where(
        M.product_id == product_id, M.source_url_key.is_not(None), M.deleted_at.is_(None))))
    queued = 0
    for url in urls:
        key = url_key(url)
        if not allowed(url) or key in known:
            continue
        known.add(key)
        uow.add(ProductMedia(
            id=uuid.uuid7(), company_id=uow.actor.company_id, product_id=product_id, media_type="image",
            file_name=unquote(urlsplit(url).path.rsplit("/", 1)[-1])[:255] or None, is_primary=False,
            sort_order=10 * (len(known)), source_kind="import_url", source_url_key=key, source_path=url[:1000],
            ingest_status="pending", uploaded_by=uow.actor.user_id, uploaded_at=uow.now(),
        ))
        queued += 1
    uow.flush()
    return queued


def _download(client: httpx.Client, url: str) -> bytes:
    with client.stream("GET", url, follow_redirects=False, timeout=30) as resp:
        if resp.status_code != 200:
            raise ValueError(f"the server answered {resp.status_code}")
        data = bytearray()
        for chunk in resp.iter_bytes():
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                raise ValueError("the image is larger than 15 MB")
        return bytes(data)


def fetch_pending(uow: UnitOfWork, *, limit: int = BATCH, client: httpx.Client | None = None) -> FetchSummary:
    """Download up to ``limit`` pending images of the actor's company and store them."""
    from app.platform.files import service as files
    from app.platform.files.models import FilePurpose

    summary = FetchSummary()
    rows = list(uow.session.scalars(select(M).where(
        M.company_id == uow.actor.company_id, M.ingest_status == "pending", M.deleted_at.is_(None))
        .order_by(M.product_id, M.sort_order).limit(limit).with_for_update(skip_locked=True)))
    own = client is None
    http = client or httpx.Client(headers={"User-Agent": "LamikraftOne/1.0 (catalogue image import)"})
    try:
        for media in rows:
            url = media.source_path or ""
            try:
                if not allowed(url):
                    raise ValueError("only https links on the company site or Amazon's image servers are fetched")
                data = _download(http, url)
                with uow.session.begin_nested():
                    stored = files.store_generated(uow, data, filename=media.file_name or "image",
                                                   purpose=FilePurpose.IMAGE)
                    duplicate = uow.session.scalar(select(exists().where(
                        M.product_id == media.product_id, M.file_id == stored.id, M.deleted_at.is_(None))))
                    if duplicate:
                        raise ValueError("the same image is already on the product")
                    media.file_id, media.content_type = stored.id, stored.content_type
                    media.size_bytes, media.ingest_status, media.ingest_error = int(stored.size_bytes), "stored", None
                    has_primary = uow.session.scalar(select(exists().where(
                        M.product_id == media.product_id, M.is_primary.is_(True), M.deleted_at.is_(None))))
                    if not has_primary:
                        media.is_primary = True
                    uow.flush()
                uow.emit(ev.MEDIA_UPLOADED, aggregate_id=media.id, aggregate_version=media.version,
                         payload=ev.payload(ev.MediaPayload(media_id=media.id, product_id=media.product_id,
                                                            media_type=media.media_type, origin="import")))
                summary.stored += 1
            except httpx.TransportError as exc:
                # the network, not the image: keep it pending for the next run and stop this one
                media.ingest_error = f"will retry: {exc}"[:500]
                summary.retry += 1
                uow.flush()
                break
            except (httpx.HTTPError, ValueError, AppError) as exc:
                media.ingest_status = "failed"
                media.ingest_error = (getattr(exc, "detail", None) or str(exc) or type(exc).__name__)[:500]
                summary.failed += 1
                summary.errors.append(f"{url}: {media.ingest_error}")
                uow.flush()
    finally:
        if own:
            http.close()
    return summary


def pending_count(uow: UnitOfWork) -> int:
    from sqlalchemy import func

    return int(uow.session.scalar(select(func.count()).select_from(M).join(Product, Product.id == M.product_id).where(
        M.company_id == uow.actor.company_id, M.ingest_status == "pending", M.deleted_at.is_(None))) or 0)
