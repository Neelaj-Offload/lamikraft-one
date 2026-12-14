# What the commerce team needs to send for Amazon and Flipkart

Lamikraft One can already pull orders, push stock and import settlement reports for Amazon and Flipkart. Today both
run in **Demo** mode because the system has no API keys. Once the items below arrive, they are placed in the hosting
settings (not in the app, never in email) and the channel is switched to **Live** in Sales › Marketplaces.

Who does it: the person who owns each Seller account (the **primary user** on Amazon Seller Central, the **admin** on
Flipkart Seller Hub). It takes about 30 minutes per platform.

## How to hand the keys over

- **Do not** send keys by email, WhatsApp or a shared document.
- Send them through a password manager share (1Password, Bitwarden), or a one-time secret link, to Neelaj only.
- Everything marked *secret* below works like a password: anyone holding it can act on the seller account.
- If a secret is ever exposed, regenerate it in Seller Central or Seller Hub and send the new one.

## Amazon India (Selling Partner API)

1. **Developer registration.** In Seller Central: *Apps and Services → Develop Apps*. Register as a **private
   developer** (an app only for your own seller account). Amazon reviews the profile; this can take a few days.
   Ask for these roles only:
   - **Product Listing** (to update stock on your listings)
   - **Inventory and Order Tracking** (to read orders)
   - **Finance and Accounting** (to download settlement reports)

   Do **not** ask for restricted roles that expose buyer names or addresses: the ERP needs only SKU and quantity.
2. **The app.** Once approved, open *Develop Apps*, select the app (it may already be called "LamiKraft ERP"), and
   open *LWA credentials*.
3. **Authorise the app for your own account.** In the app's menu, choose *Authorize*. Amazon shows a refresh token
   once: copy it immediately.
4. **Your seller ID.** In *Settings → Account Info → Your Merchant Token*.

Send:

| Item | Where it is | Secret? |
|---|---|---|
| LWA client ID | Develop Apps → your app → LWA credentials | no |
| LWA client secret | same place | **secret** |
| Refresh token | shown once when you authorise the app | **secret** |
| Seller ID (Merchant Token) | Settings → Account Info | no |

Also send a **listings export** (Inventory → Inventory Reports → All Listings Report, Excel/text) so every Amazon SKU
can be matched to its Lamikraft product code (for example CB02-963).

The marketplace is amazon.in, which the system already knows. The AWS keys that older guides mention are no longer
needed.

## Flipkart (Seller API)

1. **API access.** In Seller Hub, open the developer section (*Manage Profile → Developer Access*, or the "Seller API"
   page in Seller Hub help) and create a **self-access application** for your own seller account, with the
   `Seller_Api` scope (order management and listing management).
2. Flipkart shows the **Application ID** and **Application Secret**. Copy both.
3. **Fulfilment location ID.** Seller Hub lists your pickup / fulfilment location with an ID that starts with
   `LOC`. The ERP pushes stock to this location.

Send:

| Item | Where it is | Secret? |
|---|---|---|
| Application ID | Seller Hub → Developer Access | no |
| Application Secret | same place | **secret** |
| Location ID (`LOC…`) | Seller Hub → your fulfilment location | no |

Also send a **listings export** from Seller Hub (*Listings → Download*) with each listing's **FSN** and **seller SKU**,
so every listing can be matched to its Lamikraft product. Flipkart needs the FSN to accept a stock update.

## Pepperfry and the website

- **Flipkart settlement reports** stay a monthly upload: Flipkart's reports API is a paid service offered only to
  partner software companies.
- **Pepperfry** has no public seller API. Ask Pepperfry seller support whether backend or API access is possible.
- Until then, the monthly Pepperfry settlement report is uploaded in Sales › Marketplaces › Pepperfry › Settlements,
  using the template offered there.
- The website channel stays in Demo mode until the website's platform is chosen.

## What happens after the keys arrive

1. Neelaj (or whoever manages hosting) adds them to the hosting settings and redeploys. This takes about 10 minutes.
2. In Sales › Marketplaces, someone maps each product to its Amazon SKU and its Flipkart SKU and FSN, from the listing
   exports above.
3. The channel is switched to **Live**. Orders are then pulled every 15 minutes and take stock out.
4. Stock goes back up to each platform. A listing is flagged below 10 units, and the system sends 0 to the platform
   below 5 units.
5. Amazon settlement reports can then be fetched with one button; Flipkart's are uploaded monthly from Seller Hub.

Before going live, the company needs the warehouse the online cartons ship from, with its stock entered. Switching
a channel to Live starts importing orders from that moment; older orders are not pulled in, so stock is not taken
out twice for sales already handled by hand.

The operator's steps (variables, mapping, the Live switch, rolling back to Demo) are in
`docs/runbooks/marketplace-live.md`.
