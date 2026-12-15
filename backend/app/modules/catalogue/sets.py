"""Sets built from their parts (marketplace catalogue, 2026-12-14).

A product with ``item_class = 'set'`` is never stock-tracked: its stock is what its parts allow, and selling one takes
the parts out (the marketplaces module does both through ``set_components``). Parts are one level deep: a part is
never itself a set. ``replace_set_components`` is the only writer (the marketplace catalogue loader calls it);
the product read shows a set's parts through ``component_reads``.

Spec: docs/superpowers/specs/2026-12-14-marketplace-catalogue-go-live-design.md (1. Sets in the catalogue)
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, exists, select

from app.core.db.base import new_id
from app.core.errors import Conflict, ValidationFailed
from app.modules.catalogue.models import Product, ProductComponent
from app.modules.catalogue.normalise import plain_decimal
from app.modules.catalogue.schemas import ProductComponentRead
from app.platform.uow import UnitOfWork

SET = "set"
PC = ProductComponent

__all__ = ["SET", "component_reads", "is_component", "replace_set_components", "set_components"]


def set_components(uow: UnitOfWork, product_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, list[tuple[uuid.UUID, Decimal]]]:
    """The parts of every set among ``product_ids``: set id -> [(part id, quantity per set)], ordered by part key.

    A set without parts maps to an empty list; a product that is not a set (or not in the company) is absent. No
    permission is needed: other modules (marketplace stock and orders) read it for the stock they already show."""
    ids = list(set(product_ids))
    if not ids:
        return {}
    set_ids = uow.session.scalars(select(Product.id).where(
        Product.company_id == uow.actor.company_id, Product.id.in_(ids), Product.item_class == SET))
    out: dict[uuid.UUID, list[tuple[uuid.UUID, Decimal]]] = {sid: [] for sid in set_ids}
    if not out:
        return out
    rows = uow.session.execute(
        select(PC.set_product_id, PC.component_product_id, PC.quantity)
        .join(Product, Product.id == PC.component_product_id)
        .where(PC.company_id == uow.actor.company_id, PC.set_product_id.in_(list(out)))
        .order_by(PC.set_product_id, Product.product_key, PC.component_product_id)
    ).all()
    for set_id, part_id, quantity in rows:
        out[set_id].append((part_id, Decimal(quantity)))
    return out


def is_component(uow: UnitOfWork, product_id: uuid.UUID) -> bool:
    """Whether the product is a part of any set (it then cannot become a set itself)."""
    return bool(uow.session.scalar(select(exists().where(
        PC.company_id == uow.actor.company_id, PC.component_product_id == product_id))))


def component_reads(uow: UnitOfWork, product: Product) -> list[ProductComponentRead]:
    """A set's parts for the product read (empty for anything that is not a set)."""
    if product.item_class != SET:
        return []
    rows = uow.session.execute(
        select(PC.component_product_id, Product.product_key, Product.display_sku, PC.quantity)
        .join(Product, Product.id == PC.component_product_id)
        .where(PC.company_id == product.company_id, PC.set_product_id == product.id)
        .order_by(Product.product_key, PC.component_product_id)
    ).all()
    return [
        ProductComponentRead(product_id=pid, product_key=key, display_sku=sku, quantity=Decimal(plain_decimal(qty)))
        for pid, key, sku, qty in rows
    ]


def _validate(
    uow: UnitOfWork, set_product: Product, parts: Sequence[tuple[uuid.UUID, Decimal]]
) -> dict[uuid.UUID, Decimal]:
    errors: list[dict[str, Any]] = []

    def add(index: int, code: str, msg: str) -> None:
        errors.append({"loc": ["body", "parts", index], "msg": msg, "code": code})

    wanted: dict[uuid.UUID, Decimal] = {}
    for i, (part_id, quantity) in enumerate(parts):
        qty = Decimal(quantity)
        if not qty.is_finite() or qty <= 0:
            add(i, "quantity_not_positive", "A part's quantity must be more than 0")
        elif part_id == set_product.id:
            add(i, "part_is_the_set", "A set cannot be a part of itself")
        elif part_id in wanted:
            add(i, "duplicate_part", "The same product is listed twice in the set")
        else:
            wanted[part_id] = qty
    found = dict(uow.session.execute(select(Product.id, Product.item_class).where(
        Product.company_id == uow.actor.company_id, Product.id.in_(list(wanted)))).all()) if wanted else {}
    for i, (part_id, _qty) in enumerate(parts):
        if part_id not in wanted:
            continue
        if part_id not in found:
            add(i, "unknown_product", "The part is not a product of this company")
        elif found[part_id] == SET:
            add(i, "part_is_a_set", "A set cannot contain another set (one level only)")
    if errors:
        raise ValidationFailed("Some parts of the set are not valid", errors=errors)
    return wanted


def replace_set_components(uow: UnitOfWork, set_product_id: uuid.UUID, parts: list[tuple[uuid.UUID, Decimal]]) -> bool:
    """Make the set's parts exactly ``parts`` ((part id, quantity per set), quantity > 0, no part a set).

    Needs ``catalogue.product.update`` on the set. Rows are inserted, updated or deleted only where they differ, so
    replacing with the same parts changes nothing and is not audited; returns whether anything changed."""
    product = uow.repo(Product).get(set_product_id, "update", for_update=True)
    if product.item_class != SET:
        raise Conflict("Only a set product has parts; make the product a set first", code="not_a_set")
    wanted = _validate(uow, product, parts)
    current = {row.component_product_id: row for row in uow.session.scalars(select(PC).where(
        PC.company_id == uow.actor.company_id, PC.set_product_id == product.id))}
    removed = [pid for pid in current if pid not in wanted]
    changed = bool(removed)
    if removed:
        uow.session.execute(delete(PC).where(PC.company_id == uow.actor.company_id, PC.set_product_id == product.id,
                                             PC.component_product_id.in_(removed)))
    for part_id, qty in wanted.items():
        row = current.get(part_id)
        if row is None:
            uow.add(PC(id=new_id(), company_id=uow.actor.company_id, set_product_id=product.id,
                       component_product_id=part_id, quantity=qty))
            changed = True
        elif Decimal(row.quantity) != qty:
            row.quantity = qty
            row.updated_at = uow.now()
            changed = True
    uow.flush()
    if changed:
        keys = dict(uow.session.execute(select(Product.id, Product.product_key).where(
            Product.id.in_(list(wanted)))).all()) if wanted else {}
        uow.audit(
            "catalogue.product.set_components_replaced",
            resource_type="catalogue.product",
            resource_id=product.id,
            resource_label=f"{product.product_key} · {product.product_name}",
            details={
                "changed_fields": ["components"],
                "parts": [{"product_key": keys.get(pid), "quantity": plain_decimal(qty)} for pid, qty in wanted.items()],
            },
        )
    return changed
