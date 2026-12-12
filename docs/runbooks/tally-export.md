# Tally export, GST split and the invoice number series

> **Status: to be confirmed by the accounts team.** The column layout below is our best reading of a Tally
> sales-voucher import; the accounts team checks it against their Tally company (ledger names, voucher type, date
> format) before the first real month is imported. Until then treat the file as a review copy.

December scope L5 (`docs/superpowers/specs/2026-12-12-december-scope-design.md`). Code:
`backend/app/modules/finance/{tally,gst,gst_invoice,series}.py`. There is no direct link to Tally and credit notes
are not exported (Phase 1 decision of 2026-12-12).

## Monthly export

Finance › Accounting sync › **Export for Tally**: pick the month, optionally tick *Registered customers only*, download.
The file is `GET /api/v1/finance/tally/sales-vouchers.csv?from=YYYY-MM-DD&to=YYYY-MM-DD&registered_only=true|false`
(permission `finance.accounting_export.run`, finance only; at most one year per file; every download is audited as
`finance.tally.exported`).

What is in it: every **invoice issued** with a document date in the range, **one row per invoice line**, ordered by
date, number and line. Drafts, cancelled drafts and credit notes are never included. *Registered customers only*
keeps invoices whose customer had a GSTIN on the invoice (B2B).

### Columns

| # | Column | Source |
|---|---|---|
| 1 | Date | invoice document date, `YYYY-MM-DD` |
| 2 | Voucher type | always `Sales` |
| 3 | Voucher number | the issued invoice number (follows the series below) |
| 4 | Party name | the customer's legal name as frozen on the invoice |
| 5 | GSTIN | the customer's GSTIN on the invoice; blank for unregistered or foreign customers |
| 6 | State | the place of supply (customer's GST state name), or `Export` for a customer outside India |
| 7 | Ledger | the sales account from Finance account codes (`finance_account_mapping.sales_account`); blank when not set |
| 8 | Item | item code · description of the invoice line |
| 9 | HSN | HSN/SAC of the line |
| 10 | Quantity | line quantity (no trailing zeros) |
| 11 | Unit | unit of measure code |
| 12 | Rate | unit price (4 decimals) |
| 13 | Taxable value | line amount before tax |
| 14 | CGST | the line's CGST (0 when inter-state or export) |
| 15 | SGST | the line's SGST (0 when inter-state or export) |
| 16 | IGST | the line's IGST (0 when intra-state) |
| 17 | Total | taxable value + CGST + SGST + IGST |
| 18 | Currency | invoice currency (export invoices may be in EUR / USD / GBP; Tally needs the INR conversion done there) |

The file is UTF-8 with BOM, every cell quoted, CRLF line endings. Text cells that a spreadsheet could read as a
formula (`=`, `+`, `-`, `@` …) are prefixed with an apostrophe (`core/csv_safe`); amounts stay plain numbers.

Open points for the accounts team: the exact ledger names per tax rate (one sales ledger today), whether Tally wants
`DD-MM-YYYY` dates, a separate column for the tax rate, and how export invoices in foreign currency are entered.

## GST split (CGST + SGST or IGST)

Decided on every invoice and **stored when it is issued** (frozen with the invoice by the database trigger); a draft
shows what issue would store with today's data.

- **Supplier state**: the invoice branch's state code, else the branch GSTIN, else the company GSTIN
  (Settings › Company), first two digits.
- **Customer state**: the customer's GSTIN (first two digits), else the billing address *State / region* (a GST code
  such as `27`, an abbreviation such as `MH`, or the name `Maharashtra`). **Customer country**: the billing address
  country, else the party's country.
- Customer outside India → **export** → IGST. Same state → **intra-state** → CGST + SGST. Other state →
  **inter-state** → IGST.
- **A state is missing** (Indian customer without GSTIN or address state, or no company state): the company's rule
  `missing_state_treatment` applies — **intra-state by default** (most domestic customers are local and a wrong IGST is
  the costlier correction), or inter-state if the company chooses so (see the series setting below). The invoice
  carries the flag `customer_state_missing` / `company_state_missing`, shown on the invoice screen and printed
  under the totals as "GST treatment assumed …; check the place of supply". Fix the customer's address or GSTIN
  before issuing.
- **Rounding**: the line tax is computed at the full profile rate, HALF_UP to the paisa (unchanged). For intra-state
  it is split as CGST = half the tax rounded HALF_UP to the paisa and SGST = tax − CGST, so the halves always sum to
  the tax exactly; they differ by one paisa at most (the odd paisa goes to CGST). The invoice CGST/SGST/IGST are the
  sums of the line figures. Database CHECKs enforce both rules.
- Invoices issued before this change have no stored split; the screen, print and Tally file compute it with the
  same rule from the billing details frozen at issue and today's company state.

## Invoice number series

Company setting `finance_invoicing` (Finance › Accounting sync › *Invoice numbers*; `PUT /api/v1/finance/invoice-series`,
permission `finance.configuration.manage` with a recent sign-in):

- **Pattern** (default `INV-{fy}-{seq:04}` → `INV-2026-27-0001`). Letters, digits and `/ - _ .` plus the tokens
  `{fy}` (2026-27), `{fy_short}` (26-27), `{yyyy}`, `{yy}` and exactly one `{seq}` / `{seq:0N}` (zero-padded to N
  digits). Example for a Tally series: `CD/{fy_short}/{seq:03}` → `CD/26-27/041`. A number must fit 30 characters.
- **Restart**: every financial year (April; the pattern must then contain `{fy}` or `{fy_short}` so numbers stay
  unique) or never (the pattern then cannot show the financial year; use `{yyyy}` / `{yy}` if a year is wanted).
- **Continue from** (optional, once): the next invoice number in the current period, to carry on from Tally's count.
  The counter only ever moves forward; numbers already issued keep theirs and are never reused.

Credit notes keep `CN-{fy}-NNNN` (they are not exported to Tally).
