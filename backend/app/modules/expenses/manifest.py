"""Expenses module manifest: the claim model and policy, the ``CLM`` sequence, the ``expenses_policy`` setting
(categories), the API, the source reader, the ``fin.expense_claims`` completion checks, the receipt file access and
the demo claims. Permissions and events come from the frozen catalogues (permissions.md §7.9, events.md §3.13)."""

from __future__ import annotations

from typing import Any

from app.modules.expenses.events import CLAIM_SEQUENCE, SETTINGS
from app.modules.expenses.policies import POLICIES
from app.platform.manifest import ModuleManifest
from app.seed.context import SeedContext, SeedDef


def _router() -> Any:
    from app.modules.expenses.router import router

    return router


def _seed(ctx: SeedContext) -> None:
    from app.seed.world.expenses import seed_expenses

    seed_expenses(ctx)


def _on_load() -> None:
    from app.modules.expenses.readers import READERS
    from app.modules.expenses.rules import register_checks
    from app.modules.expenses.service import file_access
    from app.platform.files.access import register_file_access
    from app.platform.sources import register_reader

    for source_type, reader in READERS.items():
        register_reader(source_type, reader)
    register_checks()
    register_file_access("expenses.claim", file_access)


MANIFEST = ModuleManifest(
    name="expenses",
    models=("app.modules.expenses.models",),
    policies=list(POLICIES),
    sequences=[CLAIM_SEQUENCE],
    settings=list(SETTINGS),
    routers=[_router],
    # after the finance world (70): Meera's submitted taxi claim and Ravi's paid courier claim
    seeds=[SeedDef(name="expenses.world", order=75, run=_seed, slice_no=5)],
    on_load=_on_load,
)
