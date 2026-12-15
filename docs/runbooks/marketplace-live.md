# Taking Amazon and Flipkart live

For the operator who receives the API credentials from the commerce team. Everything is built and tested against
mocked platform answers. Only the credentials are missing. Until they are set, every channel runs in **Demo**: nothing
is sent to the platform, and orders only come from "Simulate an order".

Code: `backend/app/modules/marketplaces/` (`amazon.py`, `flipkart.py`, `service.py`, `settlements.py`). Screens:
Sales › Marketplaces in `apps/one`. Specs: `docs/superpowers/specs/2026-11-25-marketplace-sync-design.md` and
`2026-12-12-december-scope-design.md` (L2).

## 1. Before anything: the shipping warehouse

The four channels (Amazon India, Flipkart, Pepperfry, Website) are created in Demo the first time someone opens
Sales › Marketplaces, but **only when the company has an active warehouse**. Until then the screen says "No warehouse
to ship from yet". Someone in management or operations (permission `inventory.warehouse.manage`, granted to both
since 2026-12-14) adds one under Operations › Warehouses; the empty Marketplaces screen links there for them.

Each channel ships from one warehouse. Its **free quantity** (ONLINE stock plus inventory available to sell in that
warehouse) is what the platform is sent. Each imported order takes its stock out of that warehouse, ONLINE first.
Choose the warehouse **before** going live: on the channel page, use **Change the shipping warehouse** (managers,
`marketplaces.channel.manage`; the API is `PATCH /api/v1/marketplaces/channels/{id}` with `warehouse_id`).

## 2. Set the environment variables in Vercel

Vercel project `lamikraft-one` › Settings › Environment Variables › **Production**. The api service and the worker
daemon both read them. After saving, redeploy so the new values are picked up (see `hosting.md`, "Deploy"). The
values are read from the environment only. They are never stored in the database, never logged, and never returned
by the API. The app only shows **"Live credentials set"** or **"Waiting for API keys"**.

### Amazon (Selling Partner API)

| Variable | Value |
|---|---|
| `LK_AMAZON_LWA_CLIENT_ID` | the LWA client id of the "LamiKraft ERP" developer app (its LWA credentials in Seller Central's developer console) |
| `LK_AMAZON_LWA_CLIENT_SECRET` | its LWA client secret |
| `LK_AMAZON_REFRESH_TOKEN` | the refresh token shown when the app is authorised for the seller account (self-authorisation in the developer console) |
| `LK_AMAZON_SELLER_ID` | the seller id (merchant token) from Seller Central's account information |
| `LK_AMAZON_ENDPOINT` | optional, default `https://sellingpartnerapi-eu.amazon.com` (India is served by the EU endpoint) |
| `LK_AMAZON_MARKETPLACE_ID` | optional, default `A21TJRUUN4KGV` (Amazon.in) |

Roles the developer app needs (the minimum, and none of them a restricted/PII role):

- **Inventory and Order Tracking**: orders (Orders API v2026-01-01 `searchOrders`, without buyer or address data).
- **Product Listing**: stock (Listings Items `patchListingsItem`, `fulfillment_availability`).
- **Finance and Accounting**: settlement reports (`GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2`).

Do not request the restricted roles (Direct-to-Consumer Shipping, Tax Invoicing, Tax Remittance). Nothing here uses a
Restricted Data Token.

### Flipkart (Marketplace Seller API)

| Variable | Value |
|---|---|
| `LK_FLIPKART_APP_ID` | the application id of the self-access application created in Seller Hub's developer (API) access page |
| `LK_FLIPKART_APP_SECRET` | its application secret |
| `LK_FLIPKART_LOCATION_ID` | the dispatch location id stock is sent for (the seller's warehouse location in Seller Hub; listings v3 shows it under `locations[].id`) |
| `LK_FLIPKART_ENDPOINT` | optional, default `https://api.flipkart.net`; `https://sandbox-api.flipkart.net` for the sandbox |

Access Flipkart must grant: the Seller API scope `Seller_Api` for the self-access application. It covers order
management (shipments v3 search) and listing management (inventory update). The Reports API is a paid, partner-only
service, so Flipkart settlements stay an upload.

Points to check on the first sandbox or production call are listed at the top of
`backend/app/modules/marketplaces/flipkart.py` ("UNVERIFIED ASSUMPTIONS"), for example the sandbox host and the shape
of `nextPageUrl`.

## 3. Map SKUs (and FSNs) before switching

On the channel page, **Map a product** links each platform SKU to a catalogue product. The SKU must be exactly what the
platform shows.

- **Amazon**: the SKU (seller SKU) and optionally the ASIN. The **Amazon product type** (for example `CUTTING_BOARD`)
  is read from Amazon on the first live sync and kept on the listing; set it by hand only if Amazon cannot say (the
  row then shows the error).
- **Flipkart**: the SKU and the **FSN** (Flipkart's product id, on the listing in Seller Hub). Stock is sent by FSN, so
  a listing without one is **not sent**. Its row shows "Add the Flipkart FSN to send stock", and the sync summary lists
  it under "not sent". Add or correct the FSN with **Edit** on the listing.

An order for an SKU that is not mapped is kept as **Needs attention** with the reason. It is never dropped. Map the SKU,
then post the stock by hand or wait for the next order.

### Loading every listing at once (2026-12-14)

`lk import marketplace-catalogue` maps whole platform exports in one go (spec
`docs/superpowers/specs/2026-12-14-marketplace-catalogue-go-live-design.md`). Run it from `backend/`:

```
uv run --locked python -m app.cli import marketplace-catalogue \
    --master "Lamikraft Catalogue 2026.xlsx" --amazon "All+Listings+Report_<date>.txt" \
    --flipkart "Flipkart Listings.xls" --website "LamiKraft Products Export <date>.xlsx" \
    --as <admin email> --company lamikraft --warehouse KOL --review review.xlsx   # add --apply to write
```

It creates the catalogue products (key `DESIGN-DECOR-STEP` on the International size ladder), **sets** made of their
parts (`CB02-4_3_2-953-SO3`, `LAMI_4XBLM` …), the Amazon / Flipkart / website listings (ASIN or FSN as the
external id; of several SKUs for one product on a channel only the active one with most stock is sent stock) and one
**opening-stock batch** for the warehouse (the lower of the Amazon and Flipkart quantities), submitted for a second
person to approve at `/operations/inventory/opening/<id>` (the command prints the link). Without `--apply` nothing is saved. Running it again with newer exports
adds what is new and changes nothing else. `review.xlsx` lists every product, set, listing, opening line and problem.

A set never holds stock: its free quantity is what its parts allow, and an order for a set takes its parts out.

Settings › Integrations › **Marketplaces** › **Turn on Live**, or the channel page › **Switch to Live** (managers
only; both call the same server check). The button appears only when the credentials are set. The server
refuses Live without them, and Pepperfry and the Website have no live connection yet.

- Orders are imported **from the moment of the switch**. Earlier platform orders are not imported, so stock already
  taken out by hand is not taken out twice.
- Press **Sync now** once and check the summary: orders posted or held, stock levels sent, products not sent.
- Amazon only: Settlements tab › **Fetch settlements** pulls the settlement reports Amazon generated in the last 90
  days. Each report imports once, and a report already imported (or the same file uploaded by hand) is skipped. Up to
  10 reports are taken per press. If more are waiting, the message says so: press again. Flipkart, Pepperfry and the
  Website: upload the settlement file as before.

## 5. The 15-minute sync and the low-stock pause

- The worker daemon syncs every **Live** and active channel every 15 minutes (`marketplaces.sync_live_channels`). Demo
  channels are never synced by the schedule. If the worker is scaled to 0 (Vercel Hobby limit, see `hosting.md`),
  only **Sync now** runs.
- Each sync fetches orders changed since the previous sync, posts each order (or order item, on Flipkart) **once**,
  then sends every push-enabled listing its free quantity.
- **Low-stock rules** (per channel, **Change the rules**): below **Flag below** (default 10) a listing is sent its
  quantity and marked *Low stock*. Below **Pause below** (default 5) it is sent **0** and marked *Paused*, so the
  platform stops selling it before the warehouse runs out. When stock comes back above the rule, the next sync sends the
  real quantity again.
- When the platform limits requests (HTTP 429) the call is retried up to four times. If it is still limited, the
  sync stops with "limiting requests" and the next sync tries again. A listing the platform refuses keeps its error on
  the row until the next successful send.
- A cancellation that arrives after an order was posted does not put the stock back by itself. Move it back with a
  stock movement.

## 6. Roll back to Demo

- One channel: channel page › **Switch to Demo**. This is always available on a Live channel. Nothing more is fetched
  or sent, and the platform keeps the last quantity it was sent. To stop the platform selling, set the quantity in
  Seller Central / Seller Hub, or send 0 first by raising **Pause below** above the free stock and pressing **Sync now**
  before switching.
- Everything: remove the `LK_AMAZON_*` / `LK_FLIPKART_*` variables in Vercel and redeploy. Channels already Live show
  "Waiting for API keys", and the sync reports that credentials are missing until each is switched to Demo.
- Rotating a secret: replace the value in Vercel and redeploy. The cached access token is dropped with the old process.
