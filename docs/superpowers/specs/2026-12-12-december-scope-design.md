# December scope (Phase 1 cut, marketplaces, Tally, purchasing, stock stages) — design

Date: 2026-12-12 · Status: owner asked to "complete everything at once" (2026-12-12) · Source: the two summaries of
2026-12-12 in `docs/meetings/` and the "December 2026 decisions" digest in `docs/meetings/README.md`.

This spec turns those notes into seven build lanes. Each lane is one branch off `lane/crm-leads`, built in its own
worktree slot, merged back by the integrator. House rules from `AGENTS.md` apply throughout: no placeholder UI, money
and quantities as `DecimalStr`, raw SQL only where allowed, permissions in `docs/architecture/permissions.md` and
events in `docs/architecture/events.md` (then `tools/gen_catalogues.py`), migrations through the helpers, generated
files only through `npm run api:generate`, Demo adapters stay default and labelled "Demo", tests use fixture
constants. New `apps/one` screens register in `apps/one/src/lib/routes.ts` and, when they belong in the menu, in
`apps/one/src/shell/nav.ts` (flat groups, never nested).

## Survey (2026-12-12)

Already present and reused, not rebuilt: marketplace listings map many channel SKUs to one product (the "internal
code ↔ listing code" link); PO `order_date` is set on the server to the business date (no back-dating); challans with
stock movement and print; the audit log (`/settings/audit`) and activity feed (`/activity`); cutting yield
(`POST /cutting/calculate`, board 2440×1220, gap); sample records linked to customers; SAMPLE and EXHIB stock
locations; finance invoices with CSV export; quote margin. Missing: everything listed in the lanes below.

## Wave 1

### L1 — Leads, follow-up drafts, catalogue notifications, samples overview (branch `lane/dec-crm`)

- **Domestic / export leads**: `parties_party.market` (`domestic`, `export`, NULL = not set). Settable on create
  and edit of a lead or customer; `GET /parties?market=` filter; `lk import leads` maps a market column when present,
  otherwise derives it from `country_code` (IN → domestic, any other → export, none → NULL). Web: market field on the
  lead form and record, a Domestic / Export filter on the leads and customers lists, market shown in list rows.
- **Follow-up drafts**: `POST /parties/{id}/follow-up-draft` (permission to read the lead plus `parties.activity.create`)
  returns a draft message (subject, body, suggested channel) built from the lead's stage, requirement, interests,
  last activities and next follow-up. Provider follows the agents module's pattern: a **Demo** provider (deterministic
  template, labelled Demo in the response and the UI) by default, the Anthropic provider when its key is configured.
  Nothing is sent: the user copies the draft or saves it as a logged activity. Web: "Draft follow-up" on the lead
  record.
- **Catalogue change notices**: when a product is created, updated (name, sizes, decor, design no, specification,
  media) or archived, sales users get an inbox item "Catalogue changed: …" through a new rule family in the `tasks`
  module, one item per product per day (coalesced), dismissible. No email (SMTP is not configured; the owner can turn
  email on later).
- **Samples overview**: sample status `in_making` (sample being made) between `requested` and `dispatched`
  (`requested → in_making → dispatched`, and `requested → dispatched` stays valid). `GET /sales/samples/overview`
  returns counts and lists for: open sample orders (requested), in making (WIP), made and sent (dispatched,
  delivered, feedback received, closed), sample stock (SAMPLE-category on hand per product), and the customers who
  received samples with their sample count. Web: an overview tab on the samples screen with those four blocks and the
  customer list linking to each customer.

### L2 — Marketplace thresholds, online stock, settlement reports (branch `lane/dec-marketplaces`)

- **Low-stock rules per channel**: `flag_below` (default 10) and `pause_below` (default 5) on
  `marketplaces_channel`, editable by `marketplaces.channel.manage`. On every push, a listing whose free quantity is
  below `pause_below` pushes 0 and is marked `stock_state = paused_low_stock`; below `flag_below` it is marked
  `low_stock`; otherwise `ok`. The state and the quantity are shown on the channel page with a filter; a low-stock
  count shows on each channel tile.
- **Online stock (blocked cartons)**: a fourth stock category `online` and an `ONLINE` location in every warehouse
  (internal, stock-bearing, not available to regular sales or reservations). Free quantity pushed to a channel =
  ONLINE on hand + inventory available in the channel's warehouse. A marketplace order posts from ONLINE first, then
  inventory. Stock-by-category shows an Online column; the Move stock dialog can move into and out of Online. Nothing
  leaves without a posting.
- **Settlement reports**: `marketplaces_settlement` (channel, period from/to, source file name, uploaded by,
  totals) and `marketplaces_settlement_line` (order id, channel SKU, mapped product, heading, amount, kind
  `sale` / `deduction` / `other`). Upload `POST /marketplaces/channels/{id}/settlements` (CSV or XLSX) with a parser
  per channel kind: Amazon (settlement flat file v2 columns), Flipkart (settlement report columns), and a generic
  template (order id, SKU, heading, amount) for Pepperfry and the website, downloadable from the screen. Each row's
  heading is kept as written (commission, ads, shipping, TCS, TDS …). Unmapped SKUs are listed, not dropped.
  `GET /marketplaces/settlements/{id}/by-product` returns per product (and design no): units, gross sales, each
  deduction heading, net payout. Permissions `marketplaces.settlement.read` (mgt, sal, fin) and
  `marketplaces.settlement.import` (mgt, fin). Event `marketplaces.settlement.imported`. Web: a Settlements tab on
  the channel page (upload, list, report by product with deduction columns and totals). API pull of settlements is
  later work: Amazon needs live credentials and the Flipkart and Pepperfry APIs are not wired.

### L4 — Purchase orders: photos and description, billing entities, vendor payments (branch `lane/dec-purchasing`)

- **Billing entities**: a company setting `org.billing_entities` (list of code, legal name, GSTIN, address, default
  flag). The demo world seeds `CROWN` (Crown, export) and `PANELART` (Panel Art, domestic). `procurement_purchase_order
  .billing_entity_code` (required on create when the company has entities; defaults to the default entity). The PO
  list gets one tab per entity plus All, each with its total and the combined total, and the PO document prints the
  entity's name, GSTIN and address.
- **Line description and photo**: `procurement_po_line.description` (long text) and one optional photo per line
  stored through the platform file storage (same handling as product media). If the line's product has a primary
  photo, it is used when no line photo is set. Both show on the PO screen and in the printed PO.
- **PO date**: stays the server's business date; a test pins that a client-supplied date is ignored or rejected and
  that the date cannot be edited later.
- **Vendor payments**: `procurement_vendor_payment` (vendor, billing entity, date, amount, mode, reference, note) with
  allocations to vendor bills (and, for advances, to a PO). A bill's payment state is `unpaid`, `part_paid`, `paid`
  from its allocations. `GET /procurement/payables` lists bills and advances by step: to approve, to pay (with age),
  part paid, paid, filterable by entity and vendor. Permissions `procurement.payment.read` (mgt, pur, fin) and
  `procurement.payment.record` (mgt, fin). Events `procurement.payment.recorded`. Web: "Record payment" on a vendor
  bill, a Payables screen under Purchasing.

### L7 — Menu, layout, yield calculator, design photos (branch `lane/dec-web`, frontend only)

- **Menu trim** (`apps/one/src/shell/nav.ts`): remove Dispatch, Messages, Quality, Reservations, Taxonomy and Credit
  notes from the left menu and from the hubs and links that point at them (operations hub cards, sales hub, inbox,
  enquiries, order fulfilment view, product links, finance credit-note actions). Routes stay registered; the pages
  still open by URL for anyone with permission. Add **Activity log** (the existing audit screen) to the admin group
  for users with `audit.log.read`.
- **Sales layout**: the sales hub shows Quotations and Proforma invoices side by side, Orders below them, Samples in
  their own block, following the Infinique flow.
- **Products**: the Products group shows only Products and Custom products as kinds; taxonomy screens are hidden as
  above. "Add a design" gains optional photos (uploaded to every created variant through the existing media endpoint)
  and the specification fields the single-product form has, applied to each variant.
- **Yield calculator** (`/products/yield-calculator`, Products group): sheet size (default 1220 × 2440 mm), piece
  length and width, side gap and middle gap (defaults from the cutting config, editable per calculation), optional
  sheet cost; calls `POST /cutting/calculate` and shows pieces per sheet, layout drawing, used and waste percentage
  and cost per piece when a sheet cost is given. The rate calculator (price from cost) waits for the team's formula.

## Wave 2 (branches from wave 1 merged)

### L3 — Three-stage stock and exhibition challans (branch `lane/dec-stock`)

- **Stock by stage** `GET /inventory/stock-by-stage`: per product and location, quantity in **board** (raw-material
  items, i.e. sheets), **WIP** (WIP and production locations, plus open factory-order quantities shown separately as
  "on order"), **finished** (finished items in stock-bearing locations), with location grouping: warehouses
  (Ahmedabad, factory …), offices, vendors holding stock (supplier / external holding locations with their party, e.g.
  SoneKraft), customers holding samples. Web: a "Stock by stage" screen under Stock with stage tabs and a location
  filter.
- **Boards at a vendor**: `GET /inventory/vendor-boards?party_id=` per vendor: boards sent (job-work challans issued),
  converted (consumed against job-work receipts), returned, remaining at the vendor. Web: a panel on the stage screen
  and on the vendor's party page.
- **Exhibition challan**: challan purpose `exhibition` (a returnable transfer into a warehouse's EXHIB location, with
  the exhibition name and dates); returning closes it and moves stock back. Shown as a filter on the challans list.

### L5 — Tally export, GST split, invoice series, order margin (branch `lane/dec-finance`)

- **GST split** on invoices: place of supply from the customer's billing state vs the company's (or billing
  entity's) state; intra-state → CGST + SGST halves, inter-state or export → IGST. Stored on issue and shown on the
  invoice and print.
- **Invoice series**: a company setting for the invoice number pattern so it can follow Tally's series (default stays
  `INV-{fy}-NNNN`).
- **Tally CSV**: `GET /finance/tally/sales-vouchers.csv?from=&to=&registered_only=` — one row per invoice line in a
  Tally-importable sales-voucher layout (date, voucher type, voucher number, party name, GSTIN, state, ledger, item,
  HSN, quantity, rate, taxable value, CGST, SGST, IGST, total). Column layout is documented in
  `docs/runbooks/tally-export.md` and marked "to be confirmed by the accounts team". Web: an "Export for Tally" panel
  on the accounting sync screen with month picker and registered-only toggle.
- **Credit notes**: hidden from the menu by L7; nothing is removed in the backend.
- **Order margin** `GET /finance/orders/{id}/margin` and a margin column on the orders list: revenue (order value net
  of tax) − cost (cost of record × quantity) = margin and margin %; lines without a cost of record are flagged.

### L6 — Reimbursements and P&L (branch `lane/dec-expenses`)

- **Reimbursement claims**: new module `expenses`. `expenses_claim` (claimant, date, category, amount, description,
  receipt file, status `draft → submitted → approved → paid`, or `rejected` with reason), categories as a company
  setting (travel, food, courier, exhibition, other). Permissions `expenses.claim.create` (everyone, own),
  `expenses.claim.read` (own; mgt/fin company), `expenses.claim.approve` (mgt), `expenses.claim.pay` (mgt, fin).
  Events `expenses.claim.submitted|approved|rejected|paid`. Approvals appear in the inbox. Web: "My claims" and a
  "Claims to approve / pay" list, under a Finance menu item "Reimbursements".
- **P&L** `GET /finance/pnl?from=&to=`: sales (issued invoices net of tax), cost of goods (cost of record of invoiced
  quantities), gross margin, vendor bills by category, paid reimbursements by category, net. By month columns. Web: a
  P&L screen under Finance.

## Waits on the owner (not built, not shown)

PO sample formats (the PO print can be adjusted once shared), the Tally CSV column layout confirmation, Amazon stock
write-back and settlement API (needs live credentials; the adapter already patches listings), Pepperfry access, the
Crown / Panel Art payment structure beyond entity tabs, the rate calculator formula, the cost breakup from the factory,
the Emergent demo CRM's yield calculator format (not reachable from here; the calculator above uses the cutting
engine).

## Testing

Each lane: integration tests for its endpoints and rules on its own slot's test database, unit tests for parsers and
pure functions, vitest for new list state and helpers, `npm run api:generate`, ruff, eslint and tsc on what it
touched. The integrator runs `npm run check -- --keep-going` and the full `npm run test:api` once on the merged
branch and records the evidence in `docs/BUILD_STATE.md` §20.
