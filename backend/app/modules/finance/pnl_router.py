"""Finance reports API: the profit and loss by month (``GET /api/v1/finance/pnl``, ``finance.report.read``)."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from app.core.http.authz_decl import requires
from app.core.http.deps import Actor
from app.core.money import CurrencyCode
from app.modules.finance import pnl
from app.platform.uow import UnitOfWork

router = APIRouter(prefix="/finance", tags=["finance"])


@router.get("/pnl", openapi_extra=requires(pnl.REPORT_READ))
def get_profit_and_loss(
    actor: Actor,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
    currency: CurrencyCode | None = None,
) -> pnl.PnlReport:
    """Sales (issued invoices net of tax, less credit notes), cost of goods from the costs of record (lines without a
    cost are counted and listed), gross margin, vendor bills by vendor, paid reimbursements by category and net, one
    column per month from ``from`` to ``to`` (default: the last six months), in one currency (default: the company's
    base currency; other currencies are counted, never converted). Cost, gross margin and net need
    ``pricing.cost.read``."""
    with UnitOfWork(actor) as uow:
        return pnl.profit_and_loss(uow, date_from, date_to, currency)
