from typing import Any

from app.platform.jobs.defs import JobDef, ScheduleDef
from app.platform.manifest import ModuleManifest

KEEP_WARM_JOB = "system.keep_warm"
#: Vercel stops an idle API or web instance after a few minutes and the next visitor waits for a cold start;
#: the always-on worker asks both for a page this often, so one of each stays awake
KEEP_WARM_SECONDS = 240


def _router():  # type: ignore[no-untyped-def]
    from app.platform.system.router import router

    return router


def _integrations_router():  # type: ignore[no-untyped-def]
    from app.platform.system.integrations_router import router

    return router


def _keep_warm_job(ctx: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """Request the API's liveness route and the sign-in page through the public address (production only).
    Failures are reported in the result, never raised: a missed ping only means one slower first visit."""
    import time

    import httpx

    from app.core.config import get_settings

    origin = get_settings().public_origin.rstrip("/")
    result: dict[str, Any] = {}
    try:  # keep the API's copy of the file store key current (also covers a worker that started before the table)
        from app.platform.files.storage import publish_shared_credentials

        result["storage_key_published"] = publish_shared_credentials()
    except Exception as exc:  # noqa: BLE001 - reported, never raised
        result["storage_key_published"] = type(exc).__name__
    with httpx.Client(timeout=30, follow_redirects=False, headers={"user-agent": "lamikraft-keep-warm"}) as client:
        for name, path in (("api", "/api/v1/health/live"), ("web", "/login")):
            started = time.monotonic()
            try:
                status: int | str = client.get(f"{origin}{path}").status_code
            except httpx.HTTPError as exc:
                status = type(exc).__name__
            result[name] = {"status": status, "seconds": round(time.monotonic() - started, 2)}
    return result


def _on_load() -> None:
    from app.platform.bootstrap import UiSection, register_ui_section
    from app.platform.system.service import ui_section

    register_ui_section(UiSection(key="integrations", build=ui_section, in_poll=False))


MANIFEST = ModuleManifest(
    name="system",
    models=("app.platform.system.models",),
    routers=[_router, _integrations_router],
    jobs=[JobDef(KEEP_WARM_JOB, _keep_warm_job, queue="default", max_attempts=1)],
    schedules=[ScheduleDef(KEEP_WARM_JOB, KEEP_WARM_JOB, "interval", interval_seconds=KEEP_WARM_SECONDS, enabled_in_dev=False)],
    on_load=_on_load,
)
