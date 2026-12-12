"use client";

import type { Route } from "next";
import Link from "next/link";
import { isProblemError } from "@/lib/api/errors";
import { formatCount } from "@/lib/format/money";
import { useSession } from "@/lib/session/context";
import { useSampleOverview, type SampleOverview, type SampleOverviewRow } from "~/data/sales-crm";
import { Page, PageHeader } from "~/shell/page";
import { ErrorBlock, NotPermitted } from "~/shell/states";
import { Badge, ButtonLink, DataTable, DateText, EmptyState, GlassPanel, Qty, Skeleton, SkeletonText, StatTile, type Column } from "~/ui";
import { stagger } from "../customers/labels";
import { SAMPLE_STATUS_LABEL, SAMPLE_STATUS_TONE } from "./labels";
import { SamplesTabs } from "./list";
import { samplesHref } from "./list-state";

type Block = "open_orders" | "in_making" | "sent";

const BLOCKS: Record<Block, { title: string; lead: string; empty: string; since: string; href: Route }> = {
  open_orders: {
    title: "Open sample orders",
    lead: "Asked for, not started or sent yet. Oldest first.",
    empty: "No sample is waiting. New requests land here.",
    since: "Asked on",
    href: samplesHref({ status: "requested" }) as Route,
  },
  in_making: {
    title: "Being made",
    lead: "Samples the team is making because they are not in stock.",
    empty: "Nothing is being made right now.",
    since: "Started",
    href: samplesHref({ status: "in_making" }) as Route,
  },
  sent: {
    title: "Made and sent",
    lead: "Dispatched, delivered, answered or closed. Newest first.",
    empty: "No sample has left yet.",
    since: "Sent",
    href: samplesHref({}) as Route,
  },
};

const STOCK_COLUMNS: Column<NonNullable<SampleOverview["stock"]>[number]>[] = [
  {
    key: "product",
    header: "Product",
    primary: true,
    cell: (row) => (
      <span className="flex min-w-0 flex-col">
        <span className="t-label truncate text-ink" title={row.product_name}>
          {row.product_name}
        </span>
        <span className="t-caption lk-mono text-ink-3">{row.product_key}</span>
      </span>
    ),
  },
  { key: "on_hand", header: "In sample stock", numeric: true, cell: (row) => <Qty value={{ value: row.on_hand, uom: row.uom_code }} /> },
];

function customerColumns(canOpen: boolean): Column<SampleOverview["customers"][number]>[] {
  return [
    {
      key: "customer",
      header: "Customer",
      primary: true,
      cell: (row) =>
        row.party.display_name ? (
          <span className="flex min-w-0 flex-col">
            <span className="t-label truncate text-ink" title={row.party.display_name}>
              {row.party.display_name}
            </span>
            <span className="t-caption lk-mono text-ink-3">{row.party.party_number}</span>
          </span>
        ) : (
          <span className="text-ink-3">{canOpen ? "A customer outside your list" : "A customer"}</span>
        ),
    },
    { key: "samples", header: "Samples received", numeric: true, cell: (row) => <span className="lk-tnum">{formatCount(row.samples)}</span> },
    {
      key: "last",
      header: "Last sent",
      mobileLabel: "Last sent",
      cell: (row) => (row.last_sent_at ? <DateText value={row.last_sent_at} /> : <span className="text-ink-3">Not recorded</span>),
    },
  ];
}

function SampleRows({ block, data }: { block: Block; data: SampleOverview[Block] }) {
  const copy = BLOCKS[block];
  return (
    <GlassPanel
      as="section"
      padding="lg"
      title={copy.title}
      titleAs="h2"
      className="rise flex min-w-0 flex-col gap-4"
      action={
        data.count > data.items.length ? (
          <ButtonLink variant="ghost" size="sm" href={copy.href} iconRight="arrowRight">
            See all {formatCount(data.count)}
          </ButtonLink>
        ) : undefined
      }
    >
      <p className="t-body-sm text-ink-3">{copy.lead}</p>
      {data.items.length === 0 ? (
        <p className="t-body text-ink-2">{copy.empty}</p>
      ) : (
        <ul className="m-0 flex list-none flex-col p-0">
          {data.items.map((row: SampleOverviewRow, index) => (
            <li key={row.id} className={index > 0 ? "hairline-top" : undefined}>
              <Link href={row.path as Route} className="flex min-w-0 flex-col gap-1 py-3 no-underline">
                <span className="flex min-w-0 items-center justify-between gap-3">
                  <span className="t-label truncate text-ink" title={row.description}>
                    {row.description}
                  </span>
                  {block === "sent" ? (
                    <Badge tone={SAMPLE_STATUS_TONE[row.status] ?? "neutral"} size="sm" dot>
                      {SAMPLE_STATUS_LABEL[row.status] ?? row.status}
                    </Badge>
                  ) : (
                    <Qty value={{ value: row.quantity, uom: row.unit_code }} />
                  )}
                </span>
                <span className="t-caption truncate text-ink-3">
                  <span className="lk-mono">{row.sample_number}</span>
                  {row.party.display_name ? ` · ${row.party.display_name}` : ""}
                  {row.since ? (
                    <>
                      {` · ${copy.since} `}
                      <DateText value={row.since} />
                    </>
                  ) : null}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </GlassPanel>
  );
}

/** The samples desk: what is asked for, what is being made, what has gone out, what is in sample stock, and who has
 * received samples. */
export function SampleOverviewScreen() {
  const { permissionKeys } = useSession();
  const canRead = permissionKeys.has("sales.sample.read");
  const canOpenCustomers = permissionKeys.has("parties.party.read");
  const query = useSampleOverview(canRead);
  const forbidden = !canRead || (query.isError && isProblemError(query.error) && query.error.status === 403);

  const header = (
    <PageHeader
      eyebrow="Sales"
      title="Customer samples"
      lead="Where every sample stands, what is in sample stock and who has received samples."
    />
  );

  if (forbidden) {
    return (
      <Page>
        {header}
        <SamplesTabs view="overview" />
        <GlassPanel>
          <NotPermitted what="Samples" icon="packageOpen" />
        </GlassPanel>
      </Page>
    );
  }

  const data = query.data;
  return (
    <Page>
      {header}
      <SamplesTabs view="overview" />

      {query.isError ? (
        <ErrorBlock error={query.error} what="The samples overview" onRetry={() => void query.refetch()} />
      ) : (
        <>
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            {data ? (
              <>
                <StatTile label="Open sample orders" value={formatCount(data.open_orders.count)} foot="Asked for, not sent" href={BLOCKS.open_orders.href} />
                <StatTile label="Being made" value={formatCount(data.in_making.count)} foot="Not in stock, in work" href={BLOCKS.in_making.href} />
                <StatTile label="Made and sent" value={formatCount(data.sent.count)} foot="Dispatched or later" />
                <StatTile label="Customers with samples" value={formatCount(data.customer_count)} foot="Received at least one" />
              </>
            ) : (
              [0, 1, 2, 3].map((n) => (
                <GlassPanel key={n} padding="md" className="flex flex-col gap-3">
                  <Skeleton width={120} height={12} />
                  <Skeleton width={56} height={28} />
                </GlassPanel>
              ))
            )}
          </div>

          {data ? (
            <div className="grid grid-cols-1 gap-5 lg:grid-cols-3" style={stagger(2)}>
              <SampleRows block="open_orders" data={data.open_orders} />
              <SampleRows block="in_making" data={data.in_making} />
              <SampleRows block="sent" data={data.sent} />
            </div>
          ) : (
            <GlassPanel padding="lg">
              <SkeletonText lines={6} />
            </GlassPanel>
          )}

          {data ? (
            <div className="split">
              <GlassPanel as="section" padding="none" title="Who has received samples" titleAs="h2" className="rise" style={stagger(3)}>
                <DataTable
                  label="Customers who received samples"
                  columns={customerColumns(canOpenCustomers)}
                  rows={data.customers}
                  rowKey={(row) => row.party.id}
                  rowHref={canOpenCustomers ? (row) => `/sales/parties/${encodeURIComponent(row.party.id)}?view=samples` as Route : undefined}
                  empty={<EmptyState compact icon="users" title="No customer has received a sample yet" text="When a sample is dispatched, its customer appears here with a count." />}
                />
              </GlassPanel>
              {data.stock !== null ? (
                <GlassPanel as="section" padding="none" title="Sample stock" titleAs="h2" className="rise" style={stagger(4)}>
                  <DataTable
                    label="Sample stock by product"
                    columns={STOCK_COLUMNS}
                    rows={data.stock}
                    rowKey={(row) => row.product_id}
                    rowHref={(row) => `/products/${encodeURIComponent(row.product_id)}` as Route}
                    empty={<EmptyState compact icon="boxes" title="No sample stock on hand" text="Move pieces into a warehouse's sample location from Stock and they show here." />}
                  />
                </GlassPanel>
              ) : null}
            </div>
          ) : null}
        </>
      )}
    </Page>
  );
}
