"""Product images that arrive as links (``lk import marketplace-catalogue``) and are fetched by the worker.

A link is queued as a product media row with ``source_kind = "import_url"`` and ``ingest_status = "pending"``. The
``catalogue.fetch_url_images`` job fetches a small batch per company and run, in three steps so that **no database
transaction is open while an image downloads** (the hosted worker has a pool of a few connections and the database
ends idle transactions):

1. a short transaction claims up to ``BATCH`` pending links (they stay ``pending`` with ``ingest_error`` set to
   ``CLAIMED``, the column's allowed values being fixed; a claim older than ``RECLAIM_AFTER`` is taken back, so a
   crash never strands a link);
2. the images are downloaded without a database connection (https only, hosts in ``FETCH_HOSTS``, ``MAX_BYTES``);
3. one short transaction per image stores it through the file store (type sniffed from the bytes, de-duplicated)
   and marks it ``stored`` (the product's first image becomes primary) or ``failed`` with the reason.

A network error puts the link back to ``pending`` and ends the run, so the next run retries it. Events carry
``origin = "import"``, so a bulk load raises no "Catalogue changed" notices.

Pictures that come *inside* a spreadsheet (the catalogue workbook's embedded product pictures) have no link: the
import puts their bytes in ``catalogue_media_inbox`` (``queue_image_bytes``) and the same job files them
(``file_inbox``), one short transaction each, because only the server may write to the file store.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import timedelta
from urllib.parse import unquote, urlsplit

import httpx
from sqlalchemy import exists, func, or_, select

from app.core.errors import AppError
from app.modules.catalogue import events as ev
from app.modules.catalogue.models import MediaInbox, ProductMedia
from app.platform.authz.context import ActorContext
from app.platform.uow import UnitOfWork

M = ProductMedia
JOB = "catalogue.fetch_url_images"
FETCH_HOSTS = frozenset({"api.lamikraft.com", "m.media-amazon.com", "images-na.ssl-images-amazon.com"})
MAX_BYTES = 15 * 1024 * 1024
BATCH = 8
TIMEOUT_SECONDS = 12
RECLAIM_AFTER = timedelta(minutes=10)
#: embedded pictures filed per company and run (no network involved)
INBOX_BATCH = 25
#: marks a pending link a run is fetching right now
CLAIMED = "fetching"


@dataclass
class FetchSummary:
    stored: int = 0
    failed: int = 0
    #: put back to pending after a network error (retried on the next run)
    retry: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Claim:
    media_id: uuid.UUID
    url: str
    file_name: str | None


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
            sort_order=10 * len(known), source_kind="import_url", source_url_key=key, source_path=url[:1000],
            ingest_status="pending", uploaded_by=uow.actor.user_id, uploaded_at=uow.now(),
        ))
        queued += 1
    uow.flush()
    return queued


def _actor(company_id: uuid.UUID) -> ActorContext:
    return ActorContext.system(company_id, reason=JOB)


def _claim(company_id: uuid.UUID, limit: int) -> list[_Claim]:
    with UnitOfWork(_actor(company_id)) as uow:
        stale = uow.now() - RECLAIM_AFTER
        rows = list(uow.session.scalars(select(M).where(
            M.company_id == company_id, M.deleted_at.is_(None),
            M.ingest_status == "pending",
            or_(M.ingest_error.is_(None), M.ingest_error != CLAIMED, M.updated_at < stale))
            .order_by(M.product_id, M.sort_order).limit(limit).with_for_update(skip_locked=True)))
        for media in rows:
            media.ingest_error, media.updated_at = CLAIMED, uow.now()
        claims = [_Claim(m.id, m.source_path or "", m.file_name) for m in rows]
        uow.flush()
    return claims


def _download(client: httpx.Client, url: str) -> bytes:
    if not allowed(url):
        raise ValueError("only https links on the company site or Amazon's image servers are fetched")
    with client.stream("GET", url, follow_redirects=False, timeout=TIMEOUT_SECONDS) as resp:
        if resp.status_code != 200:
            raise ValueError(f"the server answered {resp.status_code}")
        data = bytearray()
        for chunk in resp.iter_bytes():
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                raise ValueError("the image is larger than 15 MB")
        return bytes(data)


def _finish(company_id: uuid.UUID, claim: _Claim, *, data: bytes | None, error: str | None, retry: bool) -> bool:
    """Store one downloaded image (or record why not) in its own short transaction; True when stored."""
    from app.platform.files import service as files
    from app.platform.files.models import FilePurpose

    with UnitOfWork(_actor(company_id)) as uow:
        media = uow.session.scalars(select(M).where(M.id == claim.media_id).with_for_update()).first()
        if media is None or media.ingest_status != "pending" or media.ingest_error != CLAIMED:
            return False
        if retry:
            media.ingest_status, media.ingest_error = "pending", f"will retry: {error}"[:500]
            uow.flush()
            return False
        if data is not None:
            try:
                with uow.session.begin_nested():
                    stored = files.store_generated(uow, data, filename=claim.file_name or "image",
                                                   purpose=FilePurpose.IMAGE)
                    if uow.session.scalar(select(exists().where(
                            M.product_id == media.product_id, M.file_id == stored.id, M.deleted_at.is_(None)))):
                        raise ValueError("the same image is already on the product")
                    media.file_id, media.content_type = stored.id, stored.content_type
                    media.size_bytes, media.ingest_status, media.ingest_error = int(stored.size_bytes), "stored", None
                    if not uow.session.scalar(select(exists().where(
                            M.product_id == media.product_id, M.is_primary.is_(True), M.deleted_at.is_(None)))):
                        media.is_primary = True
                    uow.flush()
            except (ValueError, AppError) as exc:
                error = getattr(exc, "detail", None) or str(exc) or type(exc).__name__
        if media.ingest_status == "stored":
            uow.emit(ev.MEDIA_UPLOADED, aggregate_id=media.id, aggregate_version=media.version,
                     payload=ev.payload(ev.MediaPayload(media_id=media.id, product_id=media.product_id,
                                                        media_type=media.media_type, origin="import")))
            return True
        media.ingest_status, media.ingest_error = "failed", (error or "not stored")[:500]
        uow.flush()
        return False


def fetch_company(company_id: uuid.UUID, *, limit: int = BATCH, client: httpx.Client | None = None) -> FetchSummary:
    """Fetch up to ``limit`` queued images of one company (claim, download, store; see the module docstring)."""
    summary = FetchSummary()
    claims = _claim(company_id, limit)
    if not claims:
        return summary
    own = client is None
    http = client or httpx.Client(headers={"User-Agent": "LamikraftOne/1.0 (catalogue image import)"})
    try:
        for i, claim in enumerate(claims):
            try:
                data = _download(http, claim.url)
            except httpx.TransportError as exc:
                # the network, not the image: this and the rest of the batch go back to pending
                for rest in claims[i:]:
                    _finish(company_id, rest, data=None, error=str(exc), retry=True)
                summary.retry += len(claims) - i
                break
            except (httpx.HTTPError, ValueError) as exc:
                _finish(company_id, claim, data=None, error=str(exc) or type(exc).__name__, retry=False)
                summary.failed += 1
                summary.errors.append(f"{claim.url}: {exc}")
                continue
            if _finish(company_id, claim, data=data, error=None, retry=False):
                summary.stored += 1
            else:
                summary.failed += 1
    finally:
        if own:
            http.close()
    return summary


def pending_count(uow: UnitOfWork) -> int:
    return int(uow.session.scalar(select(func.count()).select_from(M).where(
        M.company_id == uow.actor.company_id, M.ingest_status == "pending",
        M.deleted_at.is_(None))) or 0)


# ---- pictures that came inside a spreadsheet ---------------------------------------------------------------------
def queue_image_bytes(uow: UnitOfWork, product_ids: Iterable[uuid.UUID], data: bytes, *, file_name: str,
                      alt_text: str | None = None, sort_order: int = 0) -> int:
    """Put picture bytes in the inbox for the worker to store and attach to ``product_ids``. The same bytes are kept
    once; products that already have them are left out. Returns how many products were added. Requires
    ``catalogue.media.manage``."""
    import hashlib

    from app.platform.files.models import FileObject

    uow.actor.require("catalogue.media.manage")
    if len(data) > MAX_BYTES:
        return 0
    sha = hashlib.sha256(data).hexdigest()
    wanted = list(dict.fromkeys(product_ids))
    attached = set(uow.session.scalars(select(M.product_id).join(FileObject, FileObject.id == M.file_id).where(
        M.product_id.in_(wanted), M.deleted_at.is_(None), FileObject.sha256 == sha)))
    row = uow.session.scalars(select(MediaInbox).where(MediaInbox.company_id == uow.actor.company_id,
                                                       MediaInbox.sha256 == sha).with_for_update()).first()
    waiting = set(row.product_ids) if row is not None else set()
    new = [pid for pid in wanted if pid not in attached and pid not in waiting]
    if not new:
        return 0
    now = uow.now()
    if row is None:
        uow.add(MediaInbox(id=uuid.uuid7(), company_id=uow.actor.company_id, product_ids=new, file_name=file_name[:255],
                           sha256=sha, content=data, alt_text=alt_text, sort_order=sort_order, created_at=now,
                           updated_at=now))
    else:
        row.product_ids, row.updated_at, row.error = [*row.product_ids, *new], now, None
    uow.flush()
    return len(new)


def file_inbox(company_id: uuid.UUID, *, limit: int = INBOX_BATCH) -> FetchSummary:
    """Store up to ``limit`` inbox pictures of one company and attach each to its products (one short transaction
    per picture). ``stored`` counts product attachments."""
    from app.modules.catalogue.models import Product
    from app.platform.files import service as files
    from app.platform.files.models import FilePurpose

    summary = FetchSummary()
    with UnitOfWork(_actor(company_id)) as uow:
        ids = list(uow.session.scalars(select(MediaInbox.id).where(
            MediaInbox.company_id == company_id, MediaInbox.error.is_(None))
            .order_by(MediaInbox.sort_order, MediaInbox.created_at).limit(limit)))
    for inbox_id in ids:
        with UnitOfWork(_actor(company_id)) as uow:
            item = uow.session.scalars(select(MediaInbox).where(MediaInbox.id == inbox_id)
                                       .with_for_update(skip_locked=True)).first()
            if item is None or item.error is not None:
                continue
            created: list[ProductMedia] = []
            try:
                with uow.session.begin_nested():
                    stored = files.store_generated(uow, item.content, filename=item.file_name,
                                                   purpose=FilePurpose.IMAGE)
                    live = set(uow.session.scalars(select(Product.id).where(
                        Product.id.in_(item.product_ids), Product.archived_at.is_(None))))
                    has_file = set(uow.session.scalars(select(M.product_id).where(
                        M.product_id.in_(live), M.file_id == stored.id, M.deleted_at.is_(None))))
                    has_primary = set(uow.session.scalars(select(M.product_id).where(
                        M.product_id.in_(live), M.is_primary.is_(True), M.deleted_at.is_(None))))
                    for pid in item.product_ids:
                        if pid not in live or pid in has_file:
                            continue
                        media = ProductMedia(
                            id=uuid.uuid7(), company_id=company_id, product_id=pid, media_type="image",
                            file_id=stored.id, file_name=item.file_name, original_filename=item.file_name,
                            content_type=stored.content_type, size_bytes=int(stored.size_bytes),
                            alt_text=item.alt_text, is_primary=pid not in has_primary, sort_order=item.sort_order,
                            source_kind="import_file", ingest_status="stored", uploaded_by=None,
                            uploaded_at=uow.now())
                        uow.add(media)
                        created.append(media)
                        has_file.add(pid)
                    uow.session.delete(item)
                    uow.flush()
            except (ValueError, AppError) as exc:
                item.error = (getattr(exc, "detail", None) or str(exc) or type(exc).__name__)[:500]
                item.updated_at = uow.now()
                uow.flush()
                summary.failed += 1
                summary.errors.append(f"{item.file_name}: {item.error}")
                continue
            for media in created:
                uow.emit(ev.MEDIA_UPLOADED, aggregate_id=media.id, aggregate_version=media.version,
                         payload=ev.payload(ev.MediaPayload(media_id=media.id, product_id=media.product_id,
                                                            media_type=media.media_type, origin="import")))
            summary.stored += len(created)
    return summary


#: catalogue pictures given their thumb/medium variants per company and run
THUMB_BATCH = 60


def make_thumbnails(company_id: uuid.UUID, *, limit: int = THUMB_BATCH) -> int:
    """Create the ``thumb`` (256 px) and ``medium`` (1024 px) variants of up to ``limit`` stored catalogue pictures
    that have none, one short transaction each, so product grids load small images. Returns the pictures done."""
    from app.platform.files.models import FileObject, FileVariant
    from app.platform.files.variants import IMAGE_KINDS, ensure_variants

    with UnitOfWork(_actor(company_id)) as uow:
        has_thumb = exists().where(FileVariant.file_id == FileObject.id, FileVariant.variant == "thumb")
        ids = list(uow.session.scalars(
            select(FileObject.id).where(
                FileObject.company_id == company_id, FileObject.kind.in_(IMAGE_KINDS), ~has_thumb,
                FileObject.id.in_(select(M.file_id).where(M.company_id == company_id, M.file_id.is_not(None),
                                                         M.deleted_at.is_(None))))
            .limit(limit)))
    done = 0
    for file_id in ids:
        with UnitOfWork(_actor(company_id)) as uow:
            file = uow.session.get(FileObject, file_id)
            if file is None:
                continue
            try:
                ensure_variants(uow, file)
            except (OSError, ValueError, AppError):
                continue  # an unreadable picture keeps its original only; the grid falls back to it
            done += 1
    return done
