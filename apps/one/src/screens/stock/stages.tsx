"use client";

import type { Route } from "next";
import { useRouter } from "next/navigation";
import { useWarehouses } from "~/data/stock";
import { STAGE_PAGE_SIZE, useStockByStage, type LocationGroup, type Stage, type StageOnOrder, type StageRow } from "~/data/stock-stages";
import { Page, PageHeader } from "~/shell/page";
import { ErrorBlock } from "~/shell/states";
import {
  Badge,
  ButtonLink,
  Code,
  DataTable,
  EmptyState,
  GlassPanel,
  PageSummary,
  Pagination,
  Qty,
  SearchField,
  Select,
  StatTile,
  TableFooter,
  Tabs,
  type Column,
  type TabItem,
  type Tone,
} from "~/ui";
import { CATEGORY_LABEL } from "./categories";
import { StockViews } from "./parts";
import { stageHref, stockReportHref, unitsText, type StageState } from "./stage-state";
import { VendorBoardsPanel } from "./vendor-boards";

export const STAGE_LABEL: Record<Stage, string> = { board: "Boards", wip: "Work in progress", finished: "Finished goods" };
const STAGE_SHORT: Record<Stage, string> = { board: "Board", wip: "WIP", finished: "Finished" };
const STAGE_TONE: Record<Stage, Tone> = { board: "neutral", wip: "amber", finished: "leaf" };
const STAGE_FOOT: Record<Stage, string> = {
  board: "Sheets before cutting",
  wip: "Issued to work orders",
  finished: "Ready to sell, sample or show",
};
export const GROUP_LABEL: Record<LocationGroup, string> = {
  warehouse: "In warehouses",
  office: "At offices",
  vendor: "With vendors",
  customer: "With customers",
  in_transit: "In transit",
};
const ALL = "all";

function where(r: StageRow): { title: string; caption: string } {
  if (r.location_group === "vendor" || r.location_group === "customer") {
    return { title: r.party_name ?? r.location_name, caption: r.location_group === "vendor" ? "Held by the vendor" : "Out as samples" };
  }
  if (r.location_group === "warehouse") return { title: r.warehouse_name ?? r.location_name, caption: `${r.location_code} · ${r.location_name}` };
  return { title: r.location_name, caption: GROUP_LABEL[r.location_group] };
}

const COLUMNS: Column<StageRow>[] = [
  {
    key: "product",
    header: "Product",
    primary: true,
    cell: (r) => (
      <span className="flex min-w-0 flex-col gap-0.5">
        <Code>{r.product_key}</Code>
        <span className="t-caption truncate text-ink-3">{r.product_name}</span>
      </span>
    ),
  },
  {
    key: "stage",
    header: "Stage",
    cell: (r) => (
      <span className="flex flex-wrap items-center gap-1">
        <Badge size="sm" tone={STAGE_TONE[r.stage]}>
          {STAGE_SHORT[r.stage]}
        </Badge>
        {r.stock_category && r.stock_category !== "inventory" ? (
          <Badge size="sm" outline>
            {CATEGORY_LABEL[r.stock_category as keyof typeof CATEGORY_LABEL] ?? r.stock_category}
          </Badge>
        ) : null}
      </span>
    ),
  },
  {
    key: "where",
    header: "Where",
    cell: (r) => {
      const place = where(r);
      return (
        <span className="flex min-w-0 flex-col gap-0.5">
          <span className="truncate text-ink">{place.title}</span>
          <span className="t-caption truncate text-ink-3">{place.caption}</span>
        </span>
      );
    },
  },
  { key: "quantity", header: "Quantity", numeric: true, cell: (r) => <Qty value={{ value: r.quantity, uom: r.uom ?? "" }} /> },
];

const ON_ORDER_COLUMNS: Column<StageOnOrder>[] = [
  {
    key: "product",
    header: "Product",
    primary: true,
    cell: (r) => (
      <span className="flex min-w-0 flex-col gap-0.5">
        <Code>{r.product_key}</Code>
        <span className="t-caption truncate text-ink-3">{r.product_name}</span>
      </span>
    ),
  },
  { key: "warehouse", header: "Coming into", cell: (r) => r.warehouse_name ?? "Default warehouse" },
  { key: "quantity", header: "On order", numeric: true, cell: (r) => <Qty value={{ value: r.quantity, uom: r.uom ?? "" }} /> },
];

/** Boards, work in progress and finished goods: how far along the stock is, and who is holding it. */
export function StockByStage({ state }: { state: StageState }) {
  const router = useRouter();
  const warehouses = useWarehouses();
  const query = useStockByStage({ stage: state.stage, location_group: state.group, warehouse_id: state.warehouse, q: state.q, offset: state.offset });
  const href = (next: Partial<StageState>) => stageHref({ ...state, offset: 0, ...next }) as Route;
  const data = query.data;
  const limit = data?.limit || STAGE_PAGE_SIZE;
  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / limit));
  const page = Math.floor((data?.offset ?? state.offset) / limit) + 1;
  const totals = data?.totals;
  const allRows = totals ? Object.values(totals).reduce((sum, t) => sum + t.rows, 0) : undefined;
  const tabs: TabItem[] = [
    { id: ALL, label: "All stages", count: allRows, href: href({ stage: null }) },
    ...(["board", "wip", "finished"] as const).map((s) => ({ id: s, label: STAGE_LABEL[s], count: totals?.[s]?.rows, href: href({ stage: s }) })),
  ];
  const showOnOrder = (state.stage === null || state.stage === "wip") && (data?.on_order.length ?? 0) > 0;
  const filtered = Boolean(state.q.trim() || state.group || state.warehouse);

  return (
    <Page>
      <PageHeader
        eyebrow="Operations"
        title="Stock by stage"
        lead="Boards waiting to be cut, work in progress on the shop floor, and finished goods, wherever they are held: your warehouses, offices, vendors and customers."
        actions={
          <ButtonLink external download href={stockReportHref(state)} variant="secondary" iconLeft="download">
            {filtered || state.stage ? "Download this stock report" : "Download stock report"}
          </ButtonLink>
        }
      />
      <StockViews current="stages" />

      <GlassPanel padding="md" className="rise" aria-label="Stock by stage at a glance" role="group">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          {(["board", "wip", "finished"] as const).map((s) => (
            <StatTile
              key={s}
              label={STAGE_LABEL[s]}
              value={totals ? unitsText(totals[s]?.quantity_by_unit) : "…"}
              foot={totals ? `${STAGE_FOOT[s]} · ${totals[s]?.rows ?? 0} ${totals[s]?.rows === 1 ? "line" : "lines"}` : STAGE_FOOT[s]}
              href={href({ stage: state.stage === s ? null : s })}
            />
          ))}
        </div>
      </GlassPanel>

      <div className="rise flex min-w-0 flex-col gap-3">
        <Tabs label="Stage" tabs={tabs} selectedKey={state.stage ?? ALL} />
        <div className="flex min-w-0 flex-col gap-3 md:flex-row md:items-center">
          <SearchField
            key={state.q}
            className="min-w-0 md:max-w-xl md:flex-1"
            label="Search stock"
            placeholder="Product key, name, design or decor"
            defaultValue={state.q}
            onSubmit={(q) => router.push(href({ q }))}
            onChange={(q) => {
              if (q === "" && state.q) router.push(href({ q: "" }));
            }}
          />
          <Select
            className="min-w-0 md:w-56"
            label="Held"
            hideLabel
            options={[{ value: ALL, label: "Everywhere" }, ...(Object.keys(GROUP_LABEL) as LocationGroup[]).map((g) => ({ value: g, label: GROUP_LABEL[g] }))]}
            value={state.group ?? ALL}
            onChange={(v) => router.push(href({ group: v === ALL ? null : ((v as LocationGroup) ?? null) }))}
          />
          {warehouses.data && warehouses.data.length > 1 ? (
            <Select
              className="min-w-0 md:w-64"
              label="Warehouse"
              hideLabel
              options={[{ value: ALL, label: "All warehouses" }, ...warehouses.data.map((w) => ({ value: w.id, label: w.name, description: w.code }))]}
              value={state.warehouse ?? ALL}
              onChange={(v) => router.push(href({ warehouse: v === ALL ? null : v }))}
            />
          ) : null}
        </div>
      </div>

      {query.isError ? (
        <ErrorBlock error={query.error} what="Stock by stage" onRetry={() => void query.refetch()} />
      ) : (
        <GlassPanel padding="none" className="rise">
          <DataTable
            label="Stock by stage"
            columns={COLUMNS}
            rows={data?.items ?? []}
            rowKey={(r) => `${r.product_id}:${r.location_id}`}
            loading={query.isPending}
            skeletonRows={8}
            empty={
              <EmptyState
                compact={filtered}
                icon="layers"
                title={filtered || state.stage ? "Nothing matches" : "No stock recorded yet"}
                text={
                  filtered || state.stage
                    ? state.stage === "wip"
                      ? "Nothing is in work in progress here. Material shows once it is issued to a work order."
                      : "No stock fits this stage and these filters. Clear them to see everything."
                    : "Add opening stock under Stock by category. Boards, work in progress and finished goods then show here."
                }
              />
            }
            footer={
              data && total > 0 ? (
                <TableFooter
                  left={<PageSummary from={data.offset + 1} to={data.offset + data.items.length} total={total} noun="stock lines" />}
                  right={pages > 1 ? <Pagination label="Stock pages" page={page} pages={pages} hrefFor={(t) => href({ offset: (t - 1) * limit })} /> : null}
                />
              ) : undefined
            }
          />
        </GlassPanel>
      )}

      {showOnOrder && data ? (
        <GlassPanel padding="none" className="rise" aria-labelledby="on-order-title">
          <div className="flex flex-col gap-1 p-5">
            <h2 id="on-order-title" className="t-h3 text-ink">
              On order from the factory
            </h2>
            <p className="t-body-sm text-ink-3">
              Finished pieces on open purchase orders, still to come in. Not stock yet, so they are not counted above.
              {data.on_order_total > data.on_order.length ? ` Showing ${data.on_order.length} of ${data.on_order_total}.` : ""}
            </p>
          </div>
          <DataTable label="On order from the factory" columns={ON_ORDER_COLUMNS} rows={data.on_order} rowKey={(r) => `${r.product_id}:${r.warehouse_id ?? "none"}`} />
        </GlassPanel>
      ) : null}

      <VendorBoardsPanel vendor={state.vendor} hrefFor={(vendor) => stageHref({ ...state, vendor })} />
    </Page>
  );
}
