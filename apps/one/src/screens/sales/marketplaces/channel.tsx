"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { Route } from "next";
import { useId, useState, type FormEvent } from "react";
import { useProductSearch } from "@/features/sales/pickers";
import { useWarehouses } from "~/data/stock";
import { ProblemError } from "@/lib/api/errors";
import { useSession } from "@/lib/session/context";
import {
  createListing,
  MARKETPLACE_INVALIDATE,
  raiseGstBill,
  simulateOrder,
  syncChannel,
  updateChannel,
  updateListing,
  useChannel,
  type ChannelDetail,
  type Listing,
  type MarketplaceOrder,
} from "~/data/marketplaces";
import { Page, PageHeader, RecordHeader } from "~/shell/page";
import { ErrorBlock } from "~/shell/states";
import {
  Badge,
  Banner,
  Button,
  ComboBox,
  DataTable,
  DateText,
  DecimalField,
  EmptyState,
  FactStrip,
  GlassPanel,
  Modal,
  SegmentedControl,
  Select,
  Skeleton,
  Switch,
  TabPanel,
  Tabs,
  TextField,
  TextLink,
  toast,
  type Column,
} from "~/ui";
import { CHANNEL_HINT, LiveReadiness, ModeBadge } from "./channels";
import { blockedListings, demoBannerText, EXTERNAL_ID_LABEL, LIVE_KINDS } from "./readiness";
import { filterListings, STOCK_FILTER_LABEL, STOCK_FILTERS, STOCK_STATE_LABEL, stockStateCounts, type StockFilter, type StockState } from "./listing-filter";
import { SETTLEMENT_READ, SettlementsPanel } from "./settlements";

const crumbs = [
  { label: "Sales", href: "/sales" as Route },
  { label: "Marketplaces", href: "/sales/marketplaces" as Route },
];

function useRefresh() {
  const queryClient = useQueryClient();
  return () => Promise.all(MARKETPLACE_INVALIDATE.map((queryKey) => queryClient.invalidateQueries({ queryKey })));
}

const problem = (error: unknown) => (error instanceof ProblemError ? (error.detail ?? error.title) : "The connection dropped. Try again.");

export function MarketplaceChannel({ channelId }: { channelId: string }) {
  const query = useChannel(channelId);
  if (query.isPending) {
    return (
      <Page>
        <Skeleton width="40%" height={28} />
      </Page>
    );
  }
  if (query.isError) {
    return (
      <Page>
        <PageHeader breadcrumb={crumbs} title="Marketplace" />
        <ErrorBlock error={query.error} what="This marketplace" onRetry={() => void query.refetch()} />
      </Page>
    );
  }
  return <Loaded channel={query.data} />;
}

const qty = (value: string) => Number(value).toLocaleString();

export function StockStateBadge({ state }: { state: StockState | null | undefined }) {
  if (!state) return <span className="text-ink-3">Not sent yet</span>;
  if (state === "ok") {
    return (
      <Badge tone="leaf" dot size="sm">
        {STOCK_STATE_LABEL.ok}
      </Badge>
    );
  }
  return (
    <Badge tone={state === "paused_low_stock" ? "ember" : "amber"} icon={state === "paused_low_stock" ? "pause" : "alert"} size="sm">
      {STOCK_STATE_LABEL[state]}
    </Badge>
  );
}

function Loaded({ channel }: { channel: ChannelDetail }) {
  const refresh = useRefresh();
  const { permissionKeys } = useSession();
  const [mapping, setMapping] = useState(0);
  const [simulating, setSimulating] = useState(0);
  const [editingRules, setEditingRules] = useState(0);
  const [stockFilter, setStockFilter] = useState<StockFilter>("all");
  const canReadSettlements = permissionKeys.has(SETTLEMENT_READ);
  const counts = stockStateCounts(channel.listings);
  const shownListings = filterListings(channel.listings, stockFilter);
  const canManage = channel.capabilities.manage?.allowed === true;
  const canSync = channel.capabilities.sync?.allowed === true;
  const canSimulate = channel.capabilities.simulate?.allowed === true;
  const [editing, setEditing] = useState<Listing | null>(null);
  const [moving, setMoving] = useState(0);
  const [billing, setBilling] = useState<MarketplaceOrder | null>(null);
  const blocked = blockedListings(channel.listings);
  // meeting 2026-12-08: a registered (GST) buyer gets the company's own bill, raised by finance in Tally's series
  const canBill = permissionKeys.has(GST_BILL);
  const showBills = canBill || channel.orders.some((o) => o.invoice_id);

  const sync = useMutation({
    mutationFn: () => syncChannel(channel.id),
    onSuccess: async (s) => {
      await refresh();
      if (s.error) toast.error("The sync stopped", { description: s.error });
      else toast.success("Synced", { description: `${s.orders_posted} orders posted, ${s.orders_held} held, ${s.listings_pushed} stock levels sent.` });
    },
    onError: (error) => toast.error("The sync did not run", { description: problem(error) }),
  });
  const toggle = useMutation({
    mutationFn: (patch: { mode?: "demo" | "live"; is_active?: boolean }) => updateChannel(channel.id, { expected_version: channel.version, ...patch }),
    onSuccess: async () => {
      await refresh();
      toast.success("Channel updated");
    },
    onError: (error) => toast.error("The channel was not changed", { description: problem(error) }),
  });
  const push = useMutation({
    mutationFn: (listing: Listing) => updateListing(listing.id, { expected_version: listing.version, push_stock: !listing.push_stock }),
    onSuccess: () => refresh(),
    onError: (error) => toast.error("Not changed", { description: problem(error) }),
  });

  const listingColumns: Column<Listing>[] = [
    {
      key: "sku",
      header: "Channel SKU",
      primary: true,
      cell: (l) => (
        <span className="flex min-w-0 flex-col">
          <span className="t-label lk-mono text-ink">{l.channel_sku}</span>
          <span className="t-caption text-ink-3">
            {l.product_key} · {l.product_name}
            {l.external_id && EXTERNAL_ID_LABEL[channel.kind] ? ` · ${EXTERNAL_ID_LABEL[channel.kind]} ${l.external_id}` : ""}
          </span>
          {l.push_blocker && l.push_stock ? (
            <span>
              <Badge tone="amber" icon="alert" size="sm">
                {l.push_blocker}
              </Badge>
            </span>
          ) : null}
        </span>
      ),
    },
    {
      key: "free",
      header: "Free to sell",
      numeric: true,
      cell: (l) => (
        <span className="flex flex-col items-end">
          <span className="lk-tnum">{qty(l.free_quantity)}</span>
          {Number(l.online_quantity) > 0 ? <span className="t-caption lk-tnum text-ink-3">{qty(l.online_quantity)} online</span> : null}
        </span>
      ),
    },
    { key: "state", header: "Stock", cell: (l) => <StockStateBadge state={l.stock_state} /> },
    {
      key: "pushed",
      header: "Last sent",
      hideOnMobile: true,
      cell: (l) =>
        l.last_push_error ? (
          <Badge tone="ember" icon="alert">
            {l.last_push_error}
          </Badge>
        ) : l.last_pushed_at ? (
          <span>
            {qty(l.last_pushed_qty ?? "0")} · <DateText value={l.last_pushed_at} style="relative" />
          </span>
        ) : (
          <span className="text-ink-3">Not sent yet</span>
        ),
    },
    {
      key: "push",
      header: "Send stock",
      cell: (l) => (
        <Switch label={`Send stock for ${l.channel_sku}`} isSelected={l.push_stock} isDisabled={!canManage || push.isPending} onChange={() => push.mutate(l)} />
      ),
    },
    ...(canManage && LIVE_KINDS.has(channel.kind)
      ? [
          {
            key: "edit",
            header: channel.kind === "flipkart" ? "FSN" : "Amazon details",
            hideOnMobile: true,
            cell: (l: Listing) => (
              <Button variant="ghost" size="sm" iconLeft="sliders" onPress={() => setEditing(l)}>
                {`Edit ${l.channel_sku}`}
              </Button>
            ),
          } satisfies Column<Listing>,
        ]
      : []),
  ];

  const orderColumns: Column<MarketplaceOrder>[] = [
    {
      key: "id",
      header: "Order",
      primary: true,
      cell: (o) => (
        <span className="flex flex-wrap items-center gap-2">
          <span className="lk-mono">{o.external_order_id}</span>
          {o.is_demo ? <Badge size="sm">Demo</Badge> : null}
        </span>
      ),
    },
    { key: "when", header: "Ordered", cell: (o) => <DateText value={o.ordered_at} style="relative" /> },
    { key: "items", header: "Items", hideOnMobile: true, cell: (o) => o.lines.map((l) => `${l.quantity} × ${l.sku}`).join(", ") },
    {
      key: "status",
      header: "Stock",
      cell: (o) =>
        o.status === "posted" ? (
          <Badge tone="leaf" dot>
            Taken out
          </Badge>
        ) : o.status === "cancelled" ? (
          <Badge>Cancelled</Badge>
        ) : (
          <span className="flex flex-col gap-1">
            <Badge tone="amber" icon="alert">
              Needs attention
            </Badge>
            <span className="t-caption text-ink-3">{o.attention_reason}</span>
          </span>
        ),
    },
    ...(showBills
      ? [
          {
            key: "bill",
            header: "GST bill",
            cell: (o: MarketplaceOrder) =>
              o.invoice_id ? (
                <TextLink href={`/finance/invoices/${o.invoice_id}` as Route}>Open the bill</TextLink>
              ) : canBill && o.status === "posted" ? (
                <Button size="sm" variant="secondary" onPress={() => setBilling(o)}>
                  Raise GST bill
                </Button>
              ) : (
                <span className="text-ink-3">Not needed</span>
              ),
          } satisfies Column<MarketplaceOrder>,
        ]
      : []),
  ];

  return (
    <Page>
      <RecordHeader
        breadcrumb={[...crumbs, { label: channel.name }]}
        code={channel.code}
        title={channel.name}
        status={
          <span className="flex flex-wrap items-center gap-2">
            <ModeBadge channel={channel} />
            <LiveReadiness channel={channel} />
          </span>
        }
        lead={CHANNEL_HINT[channel.kind]}
        facts={
          <FactStrip
            items={[
              { label: "Ships from", value: channel.warehouse_code, icon: "warehouse" },
              { label: "Products mapped", value: String(channel.listing_count), icon: "tag" },
              { label: "Last synced", value: channel.last_synced_at ? <DateText value={channel.last_synced_at} style="relative" /> : "Never", icon: "refresh" },
              { label: "Need attention", value: String(channel.attention_count), icon: "alert" },
              { label: "Low stock", value: String(channel.low_stock_count), icon: "pause" },
            ]}
          />
        }
        actions={
          <>
            {canSync ? (
              <Button iconLeft="refresh" loading={sync.isPending} onPress={() => sync.mutate()}>
                Sync now
              </Button>
            ) : null}
            {canSimulate ? (
              <Button variant="secondary" iconLeft="sparkles" onPress={() => setSimulating((n) => n + 1)}>
                Simulate an order
              </Button>
            ) : null}
            {canManage ? (
              <Button variant="secondary" iconLeft="plus" onPress={() => setMapping((n) => n + 1)}>
                Map a product
              </Button>
            ) : null}
          </>
        }
      />

      {channel.mode === "demo" ? (
        <Banner tone="gold" title="Demo mode.">
          Nothing is sent to {channel.name}. Simulated orders take real stock out of {channel.warehouse_code} so you can try the flow.
          {demoBannerText(channel)}
        </Banner>
      ) : null}
      {channel.mode === "live" && blocked.length > 0 ? (
        <Banner tone="amber" title={`${blocked.length} ${blocked.length === 1 ? "product is" : "products are"} not sent to ${channel.name}.`}>
          {blocked[0]!.push_blocker}
          {blocked.length > 1 ? ` (and on ${blocked.length - 1} more)` : ""}. Until then the platform keeps its last quantity for{" "}
          {blocked.map((l) => l.channel_sku).join(", ")}.
        </Banner>
      ) : null}
      {canManage ? (
        <div className="flex flex-wrap gap-3">
          {channel.mode === "live" ? (
            <Button variant="secondary" size="sm" loading={toggle.isPending} onPress={() => toggle.mutate({ mode: "demo" })}>
              Switch to Demo
            </Button>
          ) : channel.live_available ? (
            <Button variant="secondary" size="sm" loading={toggle.isPending} onPress={() => toggle.mutate({ mode: "live" })}>
              Switch to Live
            </Button>
          ) : null}
          <Button variant="ghost" size="sm" iconLeft="warehouse" onPress={() => setMoving((n) => n + 1)}>
            Change the shipping warehouse
          </Button>
          <Button variant="ghost" size="sm" loading={toggle.isPending} onPress={() => toggle.mutate({ is_active: !channel.is_active })}>
            {channel.is_active ? "Turn this channel off" : "Turn this channel on"}
          </Button>
        </div>
      ) : null}

      <Tabs
        label="Channel views"
        tabs={[
          { id: "products", label: "Products", count: channel.listing_count },
          { id: "orders", label: "Recent orders" },
          ...(canReadSettlements ? [{ id: "settlements", label: "Settlements" }] : []),
        ]}
      >
        <TabPanel id="products" className="flex min-w-0 flex-col gap-4">
          <GlassPanel padding="md" className="rise flex flex-wrap items-center justify-between gap-3" aria-label="Low-stock rules">
            <p className="t-body-sm text-ink-2">
              Below <b className="lk-tnum text-ink">{qty(channel.flag_below)}</b> free a product is flagged low; below{" "}
              <b className="lk-tnum text-ink">{qty(channel.pause_below)}</b> the channel is sent 0 so it stops selling. Free = online stock + inventory
              available in {channel.warehouse_code}.
            </p>
            {canManage ? (
              <Button variant="secondary" size="sm" iconLeft="sliders" onPress={() => setEditingRules((n) => n + 1)}>
                Change the rules
              </Button>
            ) : null}
          </GlassPanel>
          {channel.listings.length > 0 ? (
            <SegmentedControl
              label="Stock filter"
              size="sm"
              options={STOCK_FILTERS.map((f) => ({ value: f, label: `${STOCK_FILTER_LABEL[f]} ${counts[f]}` }))}
              value={stockFilter}
              onChange={(v) => setStockFilter(v as StockFilter)}
            />
          ) : null}
          <GlassPanel padding="none" className="rise">
            <DataTable
              label="Products on this channel"
              columns={listingColumns}
              rows={shownListings}
              rowKey={(l) => l.id}
              empty={
                channel.listings.length > 0 ? (
                  <EmptyState icon="filter" title="No products in this state" text="The state is set each time stock is sent to the channel." />
                ) : (
                  <EmptyState icon="tag" title="No products mapped yet" text="Map each product to its SKU on this platform. Orders for unmapped SKUs wait here for you." />
                )
              }
            />
          </GlassPanel>
        </TabPanel>
        <TabPanel id="orders">
          <GlassPanel padding="none" className="rise">
            <DataTable
              label="Recent orders"
              columns={orderColumns}
              rows={channel.orders}
              rowKey={(o) => o.id}
              empty={<EmptyState icon="cart" title="No orders yet" text="Orders appear here after a sync, each taking its stock out once." />}
            />
          </GlassPanel>
        </TabPanel>
        {canReadSettlements ? (
          <TabPanel id="settlements">
            <SettlementsPanel channel={channel} />
          </TabPanel>
        ) : null}
      </Tabs>

      {editingRules > 0 ? <RulesDialog key={editingRules} channel={channel} onClose={() => setEditingRules(0)} /> : null}
      {mapping > 0 ? <MapProductDialog key={mapping} channel={channel} onClose={() => setMapping(0)} /> : null}
      {simulating > 0 ? <SimulateDialog key={simulating} channel={channel} onClose={() => setSimulating(0)} /> : null}
      {moving > 0 ? <WarehouseDialog key={moving} channel={channel} onClose={() => setMoving(0)} /> : null}
      {billing ? <GstBillDialog key={billing.id} channel={channel} order={billing} onClose={() => setBilling(null)} /> : null}
      {editing ? <EditListingDialog key={editing.id} channel={channel} listing={editing} onClose={() => setEditing(null)} /> : null}
    </Page>
  );
}

function RulesDialog({ channel, onClose }: { channel: ChannelDetail; onClose: () => void }) {
  const formId = useId();
  const refresh = useRefresh();
  const [flag, setFlag] = useState(String(Number(channel.flag_below)));
  const [pause, setPause] = useState(String(Number(channel.pause_below)));
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => updateChannel(channel.id, { expected_version: channel.version, flag_below: flag, pause_below: pause }),
    onSuccess: async () => {
      await refresh();
      toast.success("Low-stock rules saved", { description: "They apply from the next sync." });
      onClose();
    },
    onError: (e) => setError(problem(e)),
  });
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (flag === "" || pause === "") return setError("Enter both numbers (0 turns a rule off).");
    if (Number(pause) > Number(flag)) return setError("Pause below cannot be above Flag below.");
    setError(null);
    save.mutate();
  };
  return (
    <Modal
      isOpen
      onOpenChange={(open) => (open ? undefined : onClose())}
      size="sm"
      title={`Low-stock rules for ${channel.name}`}
      description="Checked each time stock is sent to the channel."
      actions={
        <>
          <Button variant="ghost" onPress={onClose}>
            Cancel
          </Button>
          <Button type="submit" form={formId} loading={save.isPending}>
            Save rules
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={submit} noValidate className="flex flex-col gap-4">
        {error ? (
          <Banner tone="ember" title="Not saved.">
            {error}
          </Banner>
        ) : null}
        <DecimalField label="Flag below" value={flag} onChange={setFlag} maxFractionDigits={0} isRequired help="Free stock under this shows as low stock." />
        <DecimalField label="Pause below" value={pause} onChange={setPause} maxFractionDigits={0} isRequired help="Free stock under this is sent as 0." />
      </form>
    </Modal>
  );
}

function MapProductDialog({ channel, onClose }: { channel: ChannelDetail; onClose: () => void }) {
  const refresh = useRefresh();
  const [text, setText] = useState("");
  const [productId, setProductId] = useState<string | null>(null);
  const [sku, setSku] = useState("");
  const [externalId, setExternalId] = useState("");
  const [productType, setProductType] = useState("");
  const [error, setError] = useState<string | null>(null);
  const search = useProductSearch(text);
  const options = (search.data ?? []).map((p) => ({ id: p.id, label: p.product_key, description: p.product_name }));
  const save = useMutation({
    mutationFn: () =>
      createListing(channel.id, {
        product_id: productId!,
        channel_sku: sku.trim(),
        external_id: externalId.trim() || null,
        product_type: productType.trim() || null,
      }),
    onSuccess: async () => {
      await refresh();
      toast.success(`${sku.trim()} mapped`);
      onClose();
    },
    onError: (e) => setError(problem(e)),
  });
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!productId || !sku.trim()) return setError("Pick the product and enter its SKU on this platform.");
    if (channel.kind === "flipkart" && channel.mode === "live" && !externalId.trim()) return setError("Enter the FSN: Flipkart stock is sent by FSN.");
    save.mutate();
  };
  return (
    <Modal
      isOpen
      onOpenChange={(open) => (open ? undefined : onClose())}
      title={`Map a product on ${channel.name}`}
      description="The SKU is exactly what the platform shows for this product."
      actions={
        <>
          <Button variant="ghost" onPress={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="map-product" loading={save.isPending}>
            Map product
          </Button>
        </>
      }
    >
      <form id="map-product" onSubmit={submit} noValidate className="flex flex-col gap-4">
        {error ? (
          <Banner tone="ember" title="Not mapped.">
            {error}
          </Banner>
        ) : null}
        <ComboBox
          label="Product"
          placeholder="Type a product key or name"
          emptyText={text.trim().length < 2 ? "Type at least two letters" : "No product matches"}
          items={options}
          inputValue={text}
          onInputChange={setText}
          selectedKey={productId}
          onSelectionChange={(id) => {
            setProductId(id);
            const option = options.find((o) => o.id === id);
            if (option) setText(option.label);
          }}
          isLoading={search.isFetching}
          isRequired
        />
        <TextField label="SKU on the platform" isRequired value={sku} onChange={setSku} maxLength={80} />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          {channel.kind === "flipkart" ? (
            <TextField
              label="FSN"
              isRequired={channel.mode === "live"}
              optional={channel.mode !== "live"}
              value={externalId}
              onChange={setExternalId}
              maxLength={80}
              help="Flipkart's product id for this listing. Needed to send stock in Live."
            />
          ) : (
            <TextField label={channel.kind === "amazon" ? "ASIN" : "Listing id"} optional value={externalId} onChange={setExternalId} maxLength={80} />
          )}
          {channel.kind === "amazon" ? (
            <TextField label="Amazon product type" optional value={productType} onChange={setProductType} maxLength={80} help="Needed to send stock, for example CUTTING_BOARD." />
          ) : null}
        </div>
      </form>
    </Modal>
  );
}

function SimulateDialog({ channel, onClose }: { channel: ChannelDetail; onClose: () => void }) {
  const refresh = useRefresh();
  const [sku, setSku] = useState<string | null>(channel.listings[0]?.channel_sku ?? null);
  const [quantity, setQuantity] = useState("1");
  const run = useMutation({
    mutationFn: () => simulateOrder(channel.id, { channel_sku: sku ?? "", quantity: Number(quantity) || 1 }),
    onSuccess: async (order) => {
      await refresh();
      if (order.status === "posted") toast.success(`${order.external_order_id}: stock taken out`);
      else toast.warning(`${order.external_order_id} needs attention`, { description: order.attention_reason ?? undefined });
      onClose();
    },
    onError: (e) => toast.error("No order was simulated", { description: problem(e) }),
  });
  return (
    <Modal
      isOpen
      onOpenChange={(open) => (open ? undefined : onClose())}
      size="sm"
      title="Simulate an order"
      description={`Demo: an order arrives on ${channel.name} and takes real stock out, as a live order would.`}
      actions={
        <>
          <Button variant="ghost" onPress={onClose}>
            Cancel
          </Button>
          <Button isDisabled={!sku} loading={run.isPending} onPress={() => run.mutate()}>
            Simulate order
          </Button>
        </>
      }
    >
      {channel.listings.length === 0 ? (
        <p className="t-body text-ink-2">Map a product first.</p>
      ) : (
        <div className="flex flex-col gap-4">
          <Select label="SKU" options={channel.listings.map((l) => ({ value: l.channel_sku, label: l.channel_sku, description: l.product_name }))} value={sku} onChange={setSku} />
          <TextField label="Quantity" inputMode="numeric" value={quantity} onChange={setQuantity} maxLength={4} />
        </div>
      )}
    </Modal>
  );
}

const GST_BILL = "finance.invoice.create";

/**
 * The company's GST bill for a registered buyer: the marketplace already billed the order, but a buyer with a GSTIN gets
 * the company's own bill. The buyer is found by GSTIN or added as a customer; a draft invoice opens with the order's
 * items at the prices entered here (before GST, which is added on issue); finance approves and issues it in Tally's series.
 */
function GstBillDialog({ channel, order, onClose }: { channel: ChannelDetail; order: MarketplaceOrder; onClose: () => void }) {
  const refresh = useRefresh();
  const [buyer, setBuyer] = useState({ name: "", gstin: "", address: "", city: "", state: "", pin: "" });
  const billed = order.lines.flatMap((line, index) => (line.product_id ? [{ index, line }] : []));
  const [prices, setPrices] = useState<Record<number, string>>({});
  const [errors, setErrors] = useState<string | null>(null);
  const set = (key: keyof typeof buyer) => (value: string) => setBuyer((b) => ({ ...b, [key]: value }));
  const ready = buyer.name.trim() && buyer.gstin.trim() && billed.length > 0 && billed.every(({ index }) => Number(prices[index] ?? "0") > 0);
  const run = useMutation({
    mutationFn: () =>
      raiseGstBill(order.id, {
        buyer_name: buyer.name.trim(),
        gstin: buyer.gstin.trim(),
        address_line: buyer.address.trim() || null,
        city: buyer.city.trim() || null,
        state: buyer.state.trim() || null,
        postal_code: buyer.pin.trim() || null,
        lines: billed.map(({ index }) => ({ index, unit_price: prices[index] ?? "0" })),
      }),
    onSuccess: async (bill) => {
      await refresh();
      toast.success(`Draft bill opened for ${order.external_order_id}`, {
        description: bill.party_created ? "The buyer was added as a customer. Finance approves and issues it." : "Finance approves and issues it.",
      });
      onClose();
    },
    onError: (e) => setErrors(problem(e)),
  });
  return (
    <Modal
      isOpen
      onOpenChange={(open) => (open ? undefined : onClose())}
      size="md"
      title={`GST bill for ${order.external_order_id}`}
      description={`${channel.name} billed this order already. Raise the company's own bill only for a buyer registered for GST.`}
      actions={
        <>
          <Button variant="ghost" onPress={onClose}>
            Cancel
          </Button>
          <Button isDisabled={!ready} loading={run.isPending} onPress={() => run.mutate()}>
            Open the draft bill
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {errors ? (
          <Banner tone="ember" title="The bill was not opened.">
            {errors}
          </Banner>
        ) : null}
        <TextField label="Buyer's registered name" isRequired value={buyer.name} onChange={set("name")} maxLength={200} />
        <TextField
          label="GSTIN"
          isRequired
          value={buyer.gstin}
          onChange={(value) => set("gstin")(value.toUpperCase())}
          maxLength={15}
          help="A buyer already on record with this GSTIN is used; otherwise they are added as a customer."
        />
        <TextField label="Billing address" optional value={buyer.address} onChange={set("address")} maxLength={200} />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <TextField label="City" optional value={buyer.city} onChange={set("city")} maxLength={120} />
          <TextField label="State" optional value={buyer.state} onChange={set("state")} maxLength={120} />
          <TextField label="PIN code" optional value={buyer.pin} onChange={set("pin")} maxLength={20} />
        </div>
        {billed.length === 0 ? (
          <p className="t-body text-ink-2">No item in this order is mapped to a product, so there is nothing to bill.</p>
        ) : (
          billed.map(({ index, line }) => (
            <DecimalField
              key={index}
              label={`${line.quantity} × ${line.sku}: price per piece before GST`}
              prefix="₹"
              maxFractionDigits={2}
              isRequired
              value={prices[index] ?? ""}
              onChange={(value) => setPrices((p) => ({ ...p, [index]: value }))}
              help={typeof line.title === "string" ? line.title : undefined}
            />
          ))
        )}
      </div>
    </Modal>
  );
}

/** Amazon: ASIN and product type; Flipkart: the FSN stock is sent by. */
function EditListingDialog({ channel, listing, onClose }: { channel: ChannelDetail; listing: Listing; onClose: () => void }) {
  const formId = useId();
  const refresh = useRefresh();
  const [externalId, setExternalId] = useState(listing.external_id ?? "");
  const [productType, setProductType] = useState(listing.product_type ?? "");
  const [error, setError] = useState<string | null>(null);
  const flipkart = channel.kind === "flipkart";
  const save = useMutation({
    mutationFn: () =>
      updateListing(listing.id, {
        expected_version: listing.version,
        external_id: externalId.trim() || null,
        ...(flipkart ? {} : { product_type: productType.trim() || null }),
      }),
    onSuccess: async () => {
      await refresh();
      toast.success(`${listing.channel_sku} saved`, { description: "Stock is sent with the next sync." });
      onClose();
    },
    onError: (e) => setError(problem(e)),
  });
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (flipkart && !externalId.trim()) return setError("Enter the FSN: Flipkart stock is sent by FSN.");
    setError(null);
    save.mutate();
  };
  return (
    <Modal
      isOpen
      onOpenChange={(open) => (open ? undefined : onClose())}
      size="sm"
      title={`${listing.channel_sku} on ${channel.name}`}
      description={flipkart ? "The FSN is on the listing in Flipkart Seller Hub." : "As Seller Central shows them for this SKU."}
      actions={
        <>
          <Button variant="ghost" onPress={onClose}>
            Cancel
          </Button>
          <Button type="submit" form={formId} loading={save.isPending}>
            Save
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={submit} noValidate className="flex flex-col gap-4">
        {error ? (
          <Banner tone="ember" title="Not saved.">
            {error}
          </Banner>
        ) : null}
        {flipkart ? (
          <TextField label="FSN" isRequired value={externalId} onChange={setExternalId} maxLength={80} help="Needed to send stock to Flipkart." />
        ) : (
          <>
            <TextField label="ASIN" optional value={externalId} onChange={setExternalId} maxLength={80} />
            <TextField
              label="Amazon product type"
              optional
              value={productType}
              onChange={setProductType}
              maxLength={80}
              help="Needed to send stock, for example CUTTING_BOARD."
            />
          </>
        )}
      </form>
    </Modal>
  );
}

/** The warehouse the channel ships from: its free stock is what is sent, and its orders take stock out there. */
function WarehouseDialog({ channel, onClose }: { channel: ChannelDetail; onClose: () => void }) {
  const refresh = useRefresh();
  const warehouses = useWarehouses();
  const [warehouseId, setWarehouseId] = useState<string | null>(channel.warehouse_id);
  const save = useMutation({
    mutationFn: () => updateChannel(channel.id, { expected_version: channel.version, warehouse_id: warehouseId! }),
    onSuccess: async () => {
      await refresh();
      toast.success("Shipping warehouse changed", { description: "Free stock is counted from it from the next sync." });
      onClose();
    },
    onError: (e) => toast.error("Not changed", { description: problem(e) }),
  });
  const options = (warehouses.data ?? []).filter((w) => w.is_active).map((w) => ({ value: w.id, label: w.name, description: w.code }));
  return (
    <Modal
      isOpen
      onOpenChange={(open) => (open ? undefined : onClose())}
      size="sm"
      title={`${channel.name} ships from`}
      description="Orders take their stock out of this warehouse, and its free stock is what the platform is sent."
      actions={
        <>
          <Button variant="ghost" onPress={onClose}>
            Cancel
          </Button>
          <Button isDisabled={!warehouseId || warehouseId === channel.warehouse_id} loading={save.isPending} onPress={() => save.mutate()}>
            Save
          </Button>
        </>
      }
    >
      {warehouses.isError ? (
        <ErrorBlock error={warehouses.error} what="Warehouses" onRetry={() => void warehouses.refetch()} />
      ) : warehouses.isPending ? (
        <Skeleton width="60%" height={24} />
      ) : (
        <Select label="Warehouse" options={options} value={warehouseId} onChange={setWarehouseId} />
      )}
    </Modal>
  );
}
