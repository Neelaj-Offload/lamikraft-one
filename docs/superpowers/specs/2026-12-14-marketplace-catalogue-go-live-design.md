# Marketplace catalogue, sets and go-live — design

Date: 2026-12-14 · Status: owner approved the design in chat (2026-12-14) and asked to push it and make it live ·
Follows `2026-11-25-marketplace-sync-design.md` and the L2 lane of `2026-12-12-december-scope-design.md`.

## Why

The owner gave four files (Downloads, 2026-12-14) and asked to match them, bring the marketplaces and the stock live,
and treat the result as the catalogue:

| File | What it is | Rows |
|---|---|---|
| `Lamikraft Catalogue 2026.xlsx`, sheet *SKU Master* | **the master**: one row per item, design × size, with the decor it is shown in | 795 (117 Domestic, 678 International) |
| `All+Listings+Report_12-14-2026.txt` | Amazon Seller Central "All Listings" report (tab-separated) | 209 |
| `Flipkart Listings.xls` | Flipkart Seller Hub listings export (sheet 1, data from row 3) | 91 |
| `LamiKraft Products Export 2026-12-14.xlsx`, sheet *Variants* | the website (`api.lamikraft.com`) variants; **no stock or price fields** | 804 |

Every channel spells the same item differently (`LAMI-CB02-2-NATURAL-30X20`, `LAMI_CB02-2_PhenolicNatural`,
`LAMI-CB02-NATURAL-20X30`, `CB02-2-PN` …), but each SKU carries the same three facts the catalogue keys products by:
**design** (`CB02`), **size step** (`2`) and **decor** (`953`, `Phenolic Natural`).

Owner decisions (2026-12-14):

1. *Catalogue 2026* is the master; the website export is a third channel, mapped like Amazon and Flipkart.
2. Opening stock in Kolkata is the **lower** of the Amazon and Flipkart quantities for the item (across all of its
   listings), so neither platform oversells. A real count replaces it later.
3. Sets are **built from their parts**: a set's stock is what its parts allow, and selling a set takes the parts out.
4. Listings with no match in the master are **added to the catalogue**.
5. An admin turns a channel Live **from Settings** once its API keys are set; Claude does not switch channels Live.

## Facts the matching rests on

- **Size steps follow the International ladder.** `LAMI-CB02-4-NATURAL-42X30` is 300×420 mm = International `CB02-4`;
  the Domestic sheet numbers the same board `CB02-3`. A Domestic and an International row with the same design, decor
  and dimensions are one product. Where a SKU carries dimensions (`…-42X30`, cm, either orientation), the step is
  taken from the dimensions; a SKU whose step and dimensions disagree is reported.
- **Decor aliases**: `RC958` → `958`; `NATURAL`, `PhenolicNatural`, `PehnolicNatural` → `Phenolic Natural`;
  `RC407MG` → `407MG`; `RT…` codes are kept as they are (`RT7033`).
- **Sets**: `-SO<n>` = a set of n (`CB02-4_3_2-953-SO3` = steps 4, 3 and 2 in 953; `CL01-03-671_582-SO2` = step 3 in
  671 and in 582); `LAMI_CB02-3-2_953` = steps 3 and 2; `4X…`/`6X…` = 4 or 6 mats/coasters; `_4XBLM_4XBLC` = 4 mats +
  4 coasters; `-PMCO-…-SO4` = 4 placemats + 4 coasters.
- Amazon rows ending `-parent` are variation parents, never sold; they are skipped.
- Trial match on the files: Amazon 99 rows and Flipkart 53 rows resolve to master items (sets included); the rest are
  Tabillo tables (`ROUND_`/`SQUARE_`, 47, all at 0), clipboards on the old `CB_` code (29), premium mats and coasters
  (`4X`/`6X`, 26), shaped placemats (`SHN`, Alocasia, Rose, 32) and sizes outside the master ladder (`PB02` 5–6,
  `PB07` 3–4, cake risers `CR02`/`CR03`, 10). Those are created as catalogue products from the listing details.

## Design

### 1. Sets in the catalogue

- `catalogue_product.item_class` gains the value **`set`**. A set product is never stock-tracked
  (`is_stock_tracked = false`).
- New table **`catalogue_product_component`** (tenant table, RLS like every other): `set_product_id`,
  `component_product_id`, `quantity` (Numeric, > 0), unique per (set, component). A component is never itself a set
  (one level only). Migration `0040_product_sets`, one head.
- `catalogue` service: `set_components(uow, product_ids) -> {set_id: [(component_id, qty)]}` for other modules, and
  `replace_set_components(uow, set_id, parts)` used by the loader. The product read shows a set's parts.

### 2. Marketplace sync understands sets

- `_free(product, warehouse)` for a set = the minimum over its parts of `floor(free(part) / qty)`; for anything else,
  unchanged (ONLINE on hand + inventory available).
- `import_order` expands a set line into its parts before checking free stock and posting: one posting, a line per
  (part, source location), ONLINE first, as today. A missing part holds the order as *Needs attention* with the part
  named. The stored order line keeps the set SKU and lists the parts it took.
- **Duplicate listings** (the same product under several SKUs on one channel): all stay mapped so their orders post,
  but stock is pushed to **one**: the active listing with the highest platform quantity; the others get
  `push_stock = false`. Pushing the full free quantity to each would let the platform oversell.
- **Amazon product type**: a live push to a listing without a product type first reads it from Amazon
  (Listings Items `getListingsItem`, `includedData=summaries`, `productType`) and stores it; if Amazon cannot say,
  the listing is not sent and its row says why (as today).

### 3. `lk import marketplace-catalogue`

```
lk import marketplace-catalogue --master CATALOGUE.xlsx --amazon REPORT.txt --flipkart LISTINGS.xls \
    --website EXPORT.xlsx --as EMAIL [--company KEY] [--review OUT.xlsx] [--apply]
```

Dry run unless `--apply`; `--review` writes the review workbook (sheets *Products*, *Sets*, *Listings*,
*Opening stock*, *Problems*). Re-runnable: products upsert by `product_key` (`DESIGN-DECOR-SIZE`, the existing
`variant_key`), sets by key, listings by channel + SKU; a second run with the same files changes nothing.

- Code: `backend/app/modules/marketplaces/catalogue_match.py` (pure: readers' rows in, a plan out — SKU parser, decor
  aliases, dimension lookup, set detection, opening-stock rule) and `backend/app/cli/commands/marketplace_catalogue.py`
  (file readers, apply through the catalogue, marketplaces and inventory services as the named user).
- Products: every master row (Domestic and International merged by design + decor + dimensions), plus the products
  the channel SKUs need (a master design in another decor, the unmatched families). Category from the master (or the
  listing's category for unmatched ones), names from the master or the best listing title, dimensions from the
  master or the SKU, `origin = "import"` with `origin_ref = "marketplace-catalogue:<master|listing>"`.
- Listings: Amazon (SKU, ASIN as external id, active flag from status), Flipkart (SKU trimmed, FSN as external id),
  website (variant SKU, mapped to the master by design/size/decor; Demo only).
- Opening stock: for each stock-tracked product, the lower of its Amazon and Flipkart quantities (per platform, the
  highest quantity among that platform's listings of the product; a platform without the product counts as absent,
  not as 0; set listings do not count). Quantities above 0 go into **one opening-stock batch for Kolkata, submitted for a
  second person's approval** (the existing control); the loader never approves it.
- The Flipkart `.xls` is read with `xlrd` (new backend dependency, pure Python).

### 4. Settings › Integrations: the Live switch

The read-only Integrations screen gains a *Marketplaces* section: per channel the key status ("Live credentials
set" / "Waiting for API keys"), mode, mapped listings, last sync, and for managers (`marketplaces.channel.manage`)
**Turn on Live** / **Switch to Demo**. It calls the existing `PATCH /api/v1/marketplaces/channels/{id}` with `mode`,
so the server's checks stay the only gate (Live refused without keys; Pepperfry and the website have no live
connection, so no switch is shown for them). Keys stay in Vercel's environment, never in the database (AGENTS rule 6).

## Testing

- Unit: the SKU parser on every SKU shape in the files (one case per shape), decor aliases, dimension → step,
  opening-stock rule, duplicate-listing choice.
- Integration (real Postgres): set free quantity; a set order posts its parts (ONLINE first); a set order with a short
  part is held; the loader applied twice is idempotent; the Settings switch is refused without keys.
- apps/one: vitest for the Marketplaces section of Integrations.
- `npm run check -- --keep-going` (7 gates). Then a dry run on the owner's files, apply on the local slot-0 database,
  browser check, deploy, apply on the hosted company, push `main`.

## Out of scope

Switching a channel Live (owner, from Settings, when keys exist); prices and MRP (kept on the platforms); website live
connection; Pepperfry listings (no file given); a physical stock count (owner, later, as an adjustment).
