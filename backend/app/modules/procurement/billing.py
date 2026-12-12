"""Billing entities on purchasing documents (December 2026 scope, L4).

The company setting ``billing_entities`` (``app.platform.org.settings``) lists the legal entities the company buys and
pays as, e.g. Crown (export) and Panel Art (domestic). A purchase order stores the entity's code: when the company has
entities a code is always set (the default entity when the request names none); when it has none, no code is accepted.
Names, GSTIN and address are read from the setting when the document is shown or printed.
"""

from __future__ import annotations

from app.modules.procurement.common import invalid
from app.modules.procurement.schemas import BillingEntityBrief, BillingEntityRead
from app.platform.org.settings import BillingEntities, read_billing_entities
from app.platform.uow import UnitOfWork


def entities(uow: UnitOfWork) -> BillingEntities:
    return read_billing_entities(uow)


def resolve_code(uow: UnitOfWork, code: str | None, loc: list[str | int] | None = None) -> str | None:
    """The code to store: the given one when configured, the default when none is given (422 otherwise)."""
    loc = loc or ["billing_entity_code"]
    configured = entities(uow)
    if not configured.entities:
        if code is not None:
            raise invalid("This company has no billing entities set up", loc, "unknown_billing_entity")
        return None
    if code is None:
        default = configured.default()
        return default.code if default is not None else configured.entities[0].code
    if configured.by_code(code) is None:
        raise invalid("Choose one of the company's billing entities", loc, "unknown_billing_entity")
    return code


def brief(configured: BillingEntities, code: str | None) -> BillingEntityBrief | None:
    if code is None:
        return None
    entity = configured.by_code(code)
    return BillingEntityBrief(code=code, name=entity.name if entity is not None else code)


def detail(configured: BillingEntities, code: str | None) -> BillingEntityRead | None:
    if code is None:
        return None
    entity = configured.by_code(code)
    if entity is None:
        return BillingEntityRead(
            code=code, name=code, legal_name=None, gstin=None, address_lines=[], market=None, configured=False
        )
    return BillingEntityRead(
        code=entity.code,
        name=entity.name,
        legal_name=entity.legal_name,
        gstin=entity.gstin,
        address_lines=list(entity.address_lines),
        market=entity.market,
        configured=True,
    )
