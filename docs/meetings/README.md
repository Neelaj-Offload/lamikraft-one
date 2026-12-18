# Meeting notes and owner instructions

Summaries of Lamikraft team meetings, filed as the owner sends them. Read this folder before designing or building any new feature: it holds the agreed business flow, vocabulary and priorities. Each file keeps the original text; this page is the English digest.

| File | Topic |
|---|---|
| [2026-11-12-sales-crm-scope-and-phases.md](2026-11-12-sales-crm-scope-and-phases.md) | Sales CRM scope, customer page, phases |
| [2026-11-12-stock-categories-crm-vs-erp-po-pi.md](2026-11-12-stock-categories-crm-vs-erp-po-pi.md) | Three stock categories, CRM versus ERP, PO and PI |
| [2026-11-12-amazon-integration-and-catalogue.md](2026-11-12-amazon-integration-and-catalogue.md) | Amazon integration, product variations |
| [2026-12-12-phase-1-scope-and-data-entry.md](2026-12-12-phase-1-scope-and-data-entry.md) | Phase 1 cut down, modules removed, data entry owners, yield calculator |
| [2026-12-12-marketplaces-tally-po-stock-stages.md](2026-12-12-marketplaces-tally-po-stock-stages.md) | Marketplace settlement reports, code mapping, Tally CSV, vendor PO and payments, three-stage stock |

Dates in file names are the day the summary was received. The two December summaries are both from meetings held on **2026-12-08** (Wispr Flow, folder "Lamikraft ERP").

## December 2026 decisions (newest; they win where they differ from November)

**What changed from the November notes**

| November said | December says |
|---|---|
| Leads live in both the Lamikraft CRM and the ERP; the CRM stays unchanged | Leads are now updated **only in the ERP**, not the CRM. One person keeps them current until launch |
| Old data entered record by record, no Excel or batch import | The product catalogue comes in from a **CSV** (from Akshat Bhattacharjee or Francis); other data is filled in sitting with each person, half an hour per module |
| Stock is one pool split by category (sample, inventory, exhibition) | Stock is also tracked by **stage**: board (sheet) → work in progress (board cut for a named product) → finished product, and by **location** (office, with a customer as a sample, Ahmedabad, SoneKraft, Iskandarpur factory). The November categories still apply to finished stock |
| Products: catalogue plus custom, final structure undecided | Only **two kinds**: normal products and custom products. Taxonomy and other catalogue items are removed |

**Phase 1 keeps**: leads, customers, inquiry, quotation, PI, orders, samples, stock overview, marketplaces, yield calculator, delivery challan (Infiniq format).

**Phase 1 removes** from the menu: dispatch and shipment tracking, messages (WhatsApp stays the channel), quality, reservations, taxonomy. Finance is discussed separately later. The backend has `quality`, `logistics` and `channels` modules and inventory reservations; removing them from Phase 1 means not showing them, not deleting code.

**Layout**: quotation and PI side by side, order below them, samples in their own corner, following the Infiniq workflow the team knows. (The left menu stays flat groups, per the November rule.)

**Leads and activity**
- Separate domestic and export leads with their own field and filter.
- Manual calls are recorded with "log activity"; the ERP does not place calls.
- Admin activity page: who created, edited or deleted what, and when.
- Notifications when the catalogue or a design changes (email CC was suggested).
- At launch, a Claude-style assistant drafts follow-ups (the Demo adapter stays default until live keys are placed).

**Samples**: sample orders, samples made so far, sample WIP and sample stock, each linked to the 5 or 6 customers who received samples.

**Products and costing**
- "Add a product" form: photos, specifications, and sizes (customisation) added separately.
- Catalogue changes (for example menu board dimensions) are confirmed with Priya after the update.
- Yield calculator: copy the Emergent demo CRM's calculator in the same format. Side and middle gaps are settings the factory may change (the new CNC machine cuts 25 mm less gap).
- Cost breakup waits for Raj Ji's information from the factory. The rate calculator's variables and formula are still to come from the team.

**Marketplaces**
- Orders from Amazon, Flipkart, the website and others land in one place. Amazon is pulled with an API key; Flipkart by API too; Pepperfry access is still being checked (its report is not on an API today).
- Monthly settlement reports (Excel and PDF) list deductions under headings such as commission and ads; a 300-rupee sale can pay out 150. The system should show sales and net payout per stock code (for example CB2).
- **Product code mapping**: one internal code per product (for example CB02-963), linked once to each marketplace listing code. Several listings can map to one product. Never change or delete the platform code, so history stays intact. (Same approach as linking ESSL device codes to HR OS codes.)
- **Stock sync** (proposal): one order reduces stock on every marketplace, Unicommerce-style. Flag below 10 units, close the listing below 5. Open question: whether Amazon lets a third party write stock back.
- Cartons for online sale are blocked in stock but stay recorded. No stock leaves unrecorded.
- Orders link to products only once product data is entered.

**Billing and Tally**
- Marketplaces bill each order themselves. Only registered (GST) customers, about 1 in 100, need a company bill; the proposal is to raise those in the ERP following Tally's bill series.
- No direct Tally link for now (access is read-only); a later feature. Instead, a monthly filtered **bulk CSV export** in a format Tally can import. The format is still to be agreed.
- **No credit notes in this system**; they are made in Tally if needed.

**Purchase orders and vendor payments**
- Vendor PO follows the Infiniq/Infinix format plus product photos and a full description.
- **A PO can only be dated today**; no back-dating.
- Small sample POs are entered too. Historic POs arrive as zip files: SoonCraft in one, Metal Risers in another, the rest one zip each, vendors and orders in separate folders.
- Invoice payment tracking per step (for example "pay SoneKraft" or "awaiting customer").
- Two billing entities: **Crown** bills export (US), **Panel Art** bills domestic. Crown is part of Lamikraft yet also acts as a vendor: Crown's POs are paid by Crown, so Crown gets its own tab, with one combined total. Panel Art pays and is invoiced by Crown for board cost. SoneKraft is Crown's customer and Panel Art's vendor; boards sent, converted and remaining are tracked. The payment structure is still being finalised with Raj Ji.

**Other modules named**: margin per order and in total (P&L); reimbursement of daily expense claims (not HR); delivery challan for stock movement, most important for exhibitions.

**Still open**: PO sample formats (owner to share), Tally CSV format, Amazon stock write-back, Pepperfry access, Crown and Panel Art payment structure, rate calculator formula, cost breakup. Stock and order data is in a Drive sheet Raj Ji keeps current.

**Names**: the transcripts spell the CNC vendor several ways (SoneKraft, SoonCraft, Stonecraft, Kronecraft) and the reference ERP as Infinix and Infiniq. The reference ERP is almost certainly Infinique, the flow reference the owner already named (`D:\Infinique_ERP\infinique-ops`); the vendor spellings are most likely one company, not confirmed. Also named: Akshat Bhattacharjee (catalogue CSV), Akshar (activity log example), Shalimouli (source of the current leads).

### From the full transcripts (read 2026-12-18)

The summaries above dropped some details the full transcripts of 2026-12-08 carry. Each was checked against the build
and closed on `lane/crm-leads` (BUILD_STATE §22):

| Said in the meeting | Built |
|---|---|
| Stock must drop on every marketplace "jaise hi stock kam ho raha hai", not at the next sync; never risk an order that cannot be filled | A stock posting, reversal or reservation change queues an immediate push to every live channel shipping from that warehouse; only listings whose quantity changed are sent |
| Below 10 the product is flagged "ki at least next production wala part ready ho jaye" | Inbox item "Plan more …: low on Amazon, Flipkart" for the people who run the channels, one per product, closing itself when stock is back |
| The yield calculator: copy the Emergent demo CRM's "same format, that works perfectly" (the Emergent CRM is the legacy portal in `CURRENT_STATE_SPEC.md` §5.7) | Yield calculator rebuilt as that cut list: several pieces with decor, thickness, size and quantity, from the catalogue or typed, grouped by decor and thickness on as many sheets as needed, every sheet drawn; side and middle gap editable per calculation; sheet cost shared over the pieces by area |
| A stock report "generate karne ka option", as in Infinique | Download stock report (CSV) on Stock by stage, for the screen's filters |
| Products hold only two things: "Products me bas do hi rakho" (price list named among what goes) | Price lists left the menu (the pages still open from a product's prices) |
| Delivery challans "Crown se bhi aayega, different type ka format" | A challan is issued as Crown or Panel Art; the print shows that entity's legal name, address and GSTIN |
| A registered buyer's bill "system se hi develop karwa dena, instead of Amazon", in Tally's series | "Raise GST bill" on a posted marketplace order (finance): the buyer found by GSTIN or added as a customer, a draft invoice in the invoice series |

Also in the transcripts and already true: enquiries stay ("Theek hai, add kar do"); the ERP never places calls, calls
are logged; the admin activity log; cut plans hidden; WhatsApp stays the message channel; credit notes stay in Tally.

## Phases and priority

1. **Phase one, sales modules** (target: "next Friday" as of the meeting): leads, customers, quotations, proforma invoices (PI), samples, products (catalogue and custom), stock inventory of finished products, e-commerce stock sync. All with the old data, entered record by record (no Excel or batch import).
2. **Phase two**: production and operations (orders to Crown, Kronecraft, the Moradabad metal vendor, the glass and porcelain vendor), finance (all cost heads in one place, including Google Ads, Meta Ads and website costs), website integration.
3. The system must be hosted and handed to the team so they can start entering data. Hosting target: Railway and/or Supabase (owner's message, 2026-11-12).

## Vocabulary the team uses

| Team says | Meaning |
|---|---|
| Lead | Anyone who has not bought and has not received a sample |
| Customer | Anyone who has bought, or has been sent a sample. Every customer has a profile page; every quotation attaches to a customer |
| Quotation | The price offer to a customer |
| PI (proforma invoice) | Sent to the client, based on selling price. It has no link to the client's own PO |
| PO (purchase order) | In-house only: to Crown (Ahmedabad) for sheets, to Stonecraft for CNC cutting. Sheet size HBI 1220 x 244; use stock if available, otherwise order |
| Sample | Always taken from stock. One of two kinds (see below) |
| Custom product | A separate item from catalogue products, for example a riser in a changed colour |

## Flow rules

- **Navigation**: custom products and the other sales items sit directly in the left-side menu (owner action item).
- **Customers and orders** are linked, but the CRM is its own section and orders are fully separate. Leads live in both CRM and ERP; the ERP records everything from conception to sale and processes orders. The existing Lamikraft CRM stays unchanged.
- **Quotations, customers, leads and PI** follow the Infiniq process the team already knows.
- **Stock is one pool with a category filter**: sample stock, stock inventory, exhibition stock. Taking units out of any category is a plus or minus movement.
  - Exhibition stock exists in both domestic and international warehouses.
  - Netherlands and US warehouse stock must be visible, so orders can be drop-shipped from there.
  - Domestic and export catalogues differ, so domestic and export stock are kept apart.
  - Consignment shipments are not outright purchases: they stay as stock in the warehouse.
  - Work in progress ordered from the factory (for example 50 or 200 pieces) shows with a status.
  - Only complete, finished products are stocked first (not PRM, BRW or IP).
- **Samples** (owner instruction, 2026-11-12): a sample is taken from stock and must be clearly categorised as one of
  - **Exhibition sample**: goes to an exhibition. Must be A+ quality.
  - **Customer sample**: goes to a customer. Any party that received a sample has a record under samples and counts as a customer.
- **Products**: one unit is design number + decor number + size. Example: chopping boards CB01 to CB26, each in 4 or 5 sizes (small, medium, large, XL). A different decor (for example 892 and 959) is a different SKU. Sizes stay as variations but count as one unit for stock; the final structure is not decided.
- **E-commerce**: sales on Amazon, Flipkart, Pepperfry and the website must reduce stock automatically. Marketplace APIs connect directly (Unicommerce is not needed). Order of work: Amazon first, then Flipkart and the website. Amazon production API access needs developer profile approval, still to be researched.

## People named

Sahil (hosting, sales modules), Neelaj Debnath (left menu, build), Priya (leads, customers, samples data, PO and PI), Priyanka (samples), Francis (stock and consignment updates), Anirudh (stock inventory including risers), Raj Ji / Rajji (operations, PO and PI), Sharman (new clients). Customers mentioned: Luka / Lukka, Nayla (SRL), Ida.

## Gap against the backend today

Checked by searching `backend/app` on 2026-11-12. The frontend rebuild is frontend-only, so anything in the right-hand column needs backend work before a screen can exist for it (house rule: no control that does not work).

| Requirement | Backend today |
|---|---|
| Leads | Enquiries exist (`sales` module: received, assigned, quoted, closed). Closest match; no separate lead record |
| Customers | Parties exist (`parties` module) |
| Quotations | Quotes exist (`sales` module), each attached to a party |
| Proforma invoice (PI) | Not found. Finance has invoices, receipts and credit notes |
| Samples | Exist (`sales` module). No exhibition or customer category and no quality grade field found |
| Catalogue and custom products | Exist (`catalogue`, custom products) |
| Stock in three categories, consignment | Inventory exists. No sample, inventory or exhibition category and no consignment concept found |
| Domestic, export, Netherlands and US warehouses | Not verified |
| Marketplace stock sync (Amazon, Flipkart, Pepperfry, website) | Not found |
| In-house PO to Crown and Stonecraft | Procurement module exists; fit not verified |

## Not about the ERP

The Amazon meeting also covered side-business ideas (digital products, a companionship report, a one-product store, faceless YouTube). They are kept in the original file and do not affect this product.
