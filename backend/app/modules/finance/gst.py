"""GST split for invoices (December scope L5): place of supply, the supplier's state and CGST + SGST or IGST.

Pure functions only (unit-tested without a database):

- ``state_code(text)`` reads a state from a GST state code (``"27"``), a state abbreviation (``"MH"``) or a state name
  (``"Maharashtra"``); ``state_from_gstin`` takes the first two digits of a GSTIN.
- ``place_of_supply(...)`` decides the treatment: a customer outside India → ``export`` (IGST); the customer's state
  equal to the supplier's → ``intra_state`` (CGST + SGST); a different state → ``inter_state`` (IGST). When either
  state is unknown for an Indian customer the company's ``missing_state_treatment`` applies (default intra-state) and
  the result carries a flag (``customer_state_missing`` / ``company_state_missing``) shown on the invoice.
- ``split(tax, treatment, currency)``: the line tax (already rounded HALF_UP to the minor unit at the full rate) is
  split as CGST = half of the tax rounded HALF_UP to the minor unit and SGST = tax − CGST, so the halves always sum
  to the tax exactly (they differ by one minor unit at most, the odd paisa going to CGST). IGST = the whole tax.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from app.core.money import quantize_money

ZERO = Decimal(0)


class GstTreatment(StrEnum):
    INTRA_STATE = "intra_state"
    INTER_STATE = "inter_state"
    EXPORT = "export"


class GstFlag(StrEnum):
    CUSTOMER_STATE_MISSING = "customer_state_missing"
    COMPANY_STATE_MISSING = "company_state_missing"


#: GST state codes (first two digits of a GSTIN) and their names
STATES: dict[str, str] = {
    "01": "Jammu and Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "25": "Daman and Diu",
    "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra",
    "28": "Andhra Pradesh (before 2014)",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman and Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
    "97": "Other Territory",
}

#: abbreviations (ISO 3166-2:IN and the common vehicle-registration forms) -> GST state code
_ABBREVIATIONS: dict[str, str] = {
    "JK": "01", "HP": "02", "PB": "03", "CH": "04", "UK": "05", "UT": "05", "HR": "06", "DL": "07", "RJ": "08",
    "UP": "09", "BR": "10", "SK": "11", "AR": "12", "NL": "13", "MN": "14", "MZ": "15", "TR": "16", "ML": "17",
    "AS": "18", "WB": "19", "JH": "20", "OD": "21", "OR": "21", "CG": "22", "CT": "22", "MP": "23", "GJ": "24",
    "DD": "26", "DN": "26", "DH": "26", "MH": "27", "KA": "29", "GA": "30", "LD": "31", "KL": "32", "TN": "33",
    "PY": "34", "AN": "35", "TS": "36", "TG": "36", "AP": "37", "LA": "38",
}

#: other spellings of state names
_ALIASES: dict[str, str] = {
    "new delhi": "07",
    "nct of delhi": "07",
    "orissa": "21",
    "pondicherry": "34",
    "uttaranchal": "05",
    "jammu & kashmir": "01",
    "andaman & nicobar islands": "35",
    "andaman and nicobar": "35",
    "dadra and nagar haveli": "26",
    "dadra & nagar haveli and daman & diu": "26",
    "daman & diu": "26",
    "andhra pradesh": "37",
}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower().replace("&", " and ")).replace(" and  ", " and ")


_BY_NAME: dict[str, str] = {
    **{_norm(name): code for code, name in STATES.items() if code not in ("28", "25")},
    **{_norm(k): v for k, v in _ALIASES.items()},
}


def state_code(text: str | None) -> str | None:
    """The GST state code for a code, an abbreviation or a name; None when it is not recognised."""
    if not text or not text.strip():
        return None
    raw = text.strip()
    if re.fullmatch(r"\d{1,2}", raw):
        code = raw.zfill(2)
        return code if code in STATES else None
    if re.fullmatch(r"[A-Za-z]{2}", raw):
        return _ABBREVIATIONS.get(raw.upper())
    return _BY_NAME.get(_norm(raw))


def state_from_gstin(gstin: str | None) -> str | None:
    if not gstin or not re.fullmatch(r"[0-9]{2}[A-Z0-9]{13}", gstin.strip().upper()):
        return None
    code = gstin.strip()[:2]
    return code if code in STATES else None


def state_name(code: str | None) -> str | None:
    return STATES.get(code) if code else None


@dataclass(frozen=True)
class PlaceOfSupply:
    treatment: GstTreatment
    #: the customer's state (None for an export or when unknown)
    place_of_supply: str | None
    supplier_state: str | None
    flags: tuple[str, ...] = field(default_factory=tuple)


def place_of_supply(
    *,
    supplier_state: str | None,
    customer_country: str | None,
    customer_state: str | None,
    missing_state_treatment: str = GstTreatment.INTRA_STATE.value,
) -> PlaceOfSupply:
    """Intra-state, inter-state or export from the two states and the customer's country (default country: IN)."""
    country = (customer_country or "IN").strip().upper()
    if country != "IN":
        return PlaceOfSupply(GstTreatment.EXPORT, None, supplier_state)
    flags: list[str] = []
    if customer_state is None:
        flags.append(GstFlag.CUSTOMER_STATE_MISSING.value)
    if supplier_state is None:
        flags.append(GstFlag.COMPANY_STATE_MISSING.value)
    if flags:
        return PlaceOfSupply(GstTreatment(missing_state_treatment), customer_state, supplier_state, tuple(flags))
    same = customer_state == supplier_state
    return PlaceOfSupply(GstTreatment.INTRA_STATE if same else GstTreatment.INTER_STATE, customer_state, supplier_state)


@dataclass(frozen=True)
class TaxSplit:
    cgst: Decimal
    sgst: Decimal
    igst: Decimal

    @property
    def total(self) -> Decimal:
        return self.cgst + self.sgst + self.igst


def split(tax: Decimal | None, treatment: GstTreatment | str, currency: str) -> TaxSplit | None:
    """CGST/SGST halves (summing exactly to ``tax``) or IGST; None when no tax was calculated."""
    if tax is None:
        return None
    tax = Decimal(tax)
    if GstTreatment(treatment) == GstTreatment.INTRA_STATE:
        half = quantize_money(tax / 2, currency, rounding=ROUND_HALF_UP)
        return TaxSplit(cgst=half, sgst=tax - half, igst=ZERO)
    return TaxSplit(cgst=ZERO, sgst=ZERO, igst=tax)


def split_lines(taxes: list[Decimal | None], treatment: GstTreatment | str, currency: str) -> tuple[list[TaxSplit | None], TaxSplit | None]:
    """Per-line splits and their sum (the invoice-level CGST/SGST/IGST); None totals when no line has tax."""
    parts = [split(t, treatment, currency) for t in taxes]
    present = [p for p in parts if p is not None]
    if not present:
        return parts, None
    return parts, TaxSplit(
        cgst=sum((p.cgst for p in present), ZERO),
        sgst=sum((p.sgst for p in present), ZERO),
        igst=sum((p.igst for p in present), ZERO),
    )
