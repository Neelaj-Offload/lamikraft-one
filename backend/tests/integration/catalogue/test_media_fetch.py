"""Image links queued by the marketplace catalogue import and fetched by the worker (media_fetch.py)."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from app.modules.catalogue import media_fetch
from app.modules.catalogue.models import ProductMedia
from app.modules.tasks.models import Task
from app.platform.uow import UnitOfWork
from app.seed.world import keys
from tests.integration.catalogue.world import World
from tests.support import drain
from tests.unit.files.test_sniff import PDF, image_bytes

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("media_storage")]

PRIYA = keys.USERS.PRIYA
SITE = "https://api.lamikraft.com/uploads"
PNG_A = image_bytes("PNG", (8, 6))
PNG_B = image_bytes("PNG", (9, 6))


def _client(routes: dict[str, httpx.Response | Exception]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        answer = routes[str(request.url)]
        if isinstance(answer, Exception):
            raise answer
        return answer

    return httpx.Client(transport=httpx.MockTransport(handler))


def _rows(world: World, product: str) -> list[ProductMedia]:
    with UnitOfWork(world.actor(PRIYA)) as uow:
        rows = list(uow.session.scalars(select(ProductMedia).where(
            ProductMedia.product_id == world.ref(product)).order_by(ProductMedia.sort_order)))
        for r in rows:
            uow.session.expunge(r)
    return rows


def test_queued_links_are_fetched_stored_and_the_first_becomes_primary(world: World) -> None:
    with UnitOfWork(world.actor(PRIYA)) as uow:
        queued = media_fetch.queue_url_images(uow, world.ref("OAK_TRAY"), [
            f"{SITE}/a.png", f"{SITE}/b.png", f"{SITE}/a.png",          # the repeat is skipped
            "http://api.lamikraft.com/uploads/plain.png",                # not https: never queued
            "https://example.com/elsewhere.png",                         # not an allowed host: never queued
        ])
    assert queued == 2
    with UnitOfWork(world.actor(PRIYA)) as uow:  # a second import queues nothing new
        assert media_fetch.queue_url_images(uow, world.ref("OAK_TRAY"), [f"{SITE}/a.png"]) == 0

    client = _client({f"{SITE}/a.png": httpx.Response(200, content=PNG_A),
                      f"{SITE}/b.png": httpx.Response(200, content=PNG_B)})
    summary = media_fetch.fetch_company(world.company_id, client=client)
    drain()
    assert (summary.stored, summary.failed) == (2, 0)
    rows = _rows(world, "OAK_TRAY")
    fetched = [r for r in rows if r.source_kind == "import_url"]
    assert [r.ingest_status for r in fetched] == ["stored", "stored"]
    assert all(r.file_id is not None and r.content_type == "image/png" for r in fetched)
    assert sum(r.is_primary for r in rows if r.deleted_at is None) == 1
    # a bulk load is not news: no "Catalogue changed" item for the fetched photos
    with UnitOfWork(world.actor(PRIYA)) as uow:
        assert not list(uow.session.scalars(select(Task).where(Task.kind == "catalogue_notice",
                                                               Task.primary_ref_id == world.ref("OAK_TRAY"))))


def test_a_missing_or_non_image_link_fails_with_the_reason(world: World) -> None:
    with UnitOfWork(world.actor(PRIYA)) as uow:
        media_fetch.queue_url_images(uow, world.ref("OAK_TRAY"), [f"{SITE}/gone.png", f"{SITE}/doc.png"])
    client = _client({f"{SITE}/gone.png": httpx.Response(404), f"{SITE}/doc.png": httpx.Response(200, content=PDF)})
    summary = media_fetch.fetch_company(world.company_id, client=client)
    assert (summary.stored, summary.failed) == (0, 2)
    failed = {r.source_path: r for r in _rows(world, "OAK_TRAY") if r.source_kind == "import_url"}
    assert failed[f"{SITE}/gone.png"].ingest_status == "failed" and "404" in (failed[f"{SITE}/gone.png"].ingest_error or "")
    assert failed[f"{SITE}/doc.png"].ingest_status == "failed" and failed[f"{SITE}/doc.png"].file_id is None


def test_a_network_error_leaves_the_link_pending_for_the_next_run(world: World) -> None:
    with UnitOfWork(world.actor(PRIYA)) as uow:
        media_fetch.queue_url_images(uow, world.ref("OAK_TRAY"), [f"{SITE}/later.png"])
    down = _client({f"{SITE}/later.png": httpx.ConnectError("name resolution failed")})
    assert media_fetch.fetch_company(world.company_id, client=down).retry == 1
    assert [r.ingest_status for r in _rows(world, "OAK_TRAY") if r.source_kind == "import_url"] == ["pending"]
    up = _client({f"{SITE}/later.png": httpx.Response(200, content=PNG_A)})
    assert media_fetch.fetch_company(world.company_id, client=up).stored == 1


def test_no_transaction_is_open_while_an_image_downloads(world: World) -> None:
    """The hosted worker has a pool of a few connections: a download must never hold one."""
    from sqlalchemy import text

    from app.core.db.engine import session_factory

    with UnitOfWork(world.actor(PRIYA)) as uow:
        media_fetch.queue_url_images(uow, world.ref("OAK_TRAY"), [f"{SITE}/watched.png"])
    seen: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        with session_factory()() as s:  # transactions of this database idle in a transaction right now
            seen.append(int(s.execute(text(
                "select count(*) from pg_stat_activity where datname = current_database() "
                "and state = 'idle in transaction' and pid <> pg_backend_pid()")).scalar() or 0))
        return httpx.Response(200, content=PNG_A)

    summary = media_fetch.fetch_company(world.company_id, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert summary.stored == 1 and seen == [0]


def test_a_picture_from_a_spreadsheet_is_stored_once_and_attached_to_each_product(world: World) -> None:
    from app.modules.catalogue.models import MediaInbox

    oak, other = world.ref("OAK_TRAY"), next(iter(
        pid for key, pid in world.ctx.refs.items() if key != "OAK_TRAY" and _is_product(world, pid)))
    with UnitOfWork(world.actor(PRIYA)) as uow:
        assert media_fetch.queue_image_bytes(uow, [oak, other], PNG_A, file_name="CB02 892.png") == 2
        assert media_fetch.queue_image_bytes(uow, [oak], PNG_A, file_name="CB02 892.png") == 0  # already waiting
        assert media_fetch.queue_image_bytes(uow, [oak], PDF, file_name="not a picture.png") == 1
    summary = media_fetch.file_inbox(world.company_id)
    assert (summary.stored, summary.failed) == (2, 1)
    stored = {pid: [r for r in _rows_of(world, pid) if r.source_kind == "import_file"] for pid in (oak, other)}
    assert all(len(rows) == 1 and rows[0].ingest_status == "stored" for rows in stored.values())
    assert stored[oak][0].file_id == stored[other][0].file_id                     # one file, two products
    with UnitOfWork(world.actor(PRIYA)) as uow:
        left = list(uow.session.scalars(select(MediaInbox)))
        assert [r.file_name for r in left] == ["not a picture.png"] and left[0].error   # refused, reason kept
        assert media_fetch.queue_image_bytes(uow, [oak], PNG_A, file_name="again.png") == 0  # already attached


def test_stored_catalogue_pictures_get_their_thumbnails_once(world: World) -> None:
    from app.platform.files.models import FileVariant

    oak = world.ref("OAK_TRAY")
    with UnitOfWork(world.actor(PRIYA)) as uow:
        media_fetch.queue_image_bytes(uow, [oak], image_bytes("PNG", (600, 400)), file_name="wide.png")
    media_fetch.file_inbox(world.company_id)
    file_id = next(r.file_id for r in _rows_of(world, oak) if r.source_kind == "import_file")
    assert media_fetch.make_thumbnails(world.company_id) >= 1
    assert media_fetch.make_thumbnails(world.company_id) == 0          # nothing left to do
    with UnitOfWork(world.actor(PRIYA)) as uow:
        variants = {v.variant: v for v in uow.session.scalars(select(FileVariant).where(FileVariant.file_id == file_id))}
    assert set(variants) == {"thumb", "medium"}
    assert max(variants["thumb"].width, variants["thumb"].height) == 256


def _is_product(world: World, pid: object) -> bool:
    from app.modules.catalogue.models import Product

    with UnitOfWork(world.actor(PRIYA)) as uow:
        return uow.session.get(Product, pid) is not None


def _rows_of(world: World, product_id: object) -> list[ProductMedia]:
    with UnitOfWork(world.actor(PRIYA)) as uow:
        rows = list(uow.session.scalars(select(ProductMedia).where(ProductMedia.product_id == product_id)))
        for r in rows:
            uow.session.expunge(r)
    return rows
