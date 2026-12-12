"use client";

import type { Route } from "next";
import { useRouter } from "next/navigation";
import { useVendorBoards, type VendorBoardRow, type VendorBoards } from "~/data/stock-stages";
import { ErrorBlock } from "~/shell/states";
import { Code, DataTable, EmptyState, GlassPanel, Qty, Select, type Column } from "~/ui";

const qty = (value: string, uom: string) => <Qty value={{ value, uom }} />;

const COLUMNS: Column<VendorBoardRow>[] = [
  {
    key: "board",
    header: "Board",
    primary: true,
    cell: (r) => (
      <span className="flex min-w-0 flex-col gap-0.5">
        <Code>{r.product_key}</Code>
        <span className="t-caption truncate text-ink-3">{r.product_name}</span>
      </span>
    ),
  },
  { key: "sent", header: "Sent", numeric: true, cell: (r) => qty(r.sent, r.uom) },
  { key: "converted", header: "Converted", numeric: true, cell: (r) => qty(r.converted, r.uom) },
  { key: "returned", header: "Returned", numeric: true, cell: (r) => qty(r.returned, r.uom) },
  { key: "remaining", header: "With them now", numeric: true, cell: (r) => <strong className="text-ink">{qty(r.remaining, r.uom)}</strong> },
];

function BoardsTable({ vendor }: { vendor: VendorBoards }) {
  return (
    <DataTable
      label={`Boards with ${vendor.party_name}`}
      columns={COLUMNS}
      rows={vendor.rows}
      rowKey={(r) => r.product_id}
      empty={<EmptyState compact icon="layers" title="No boards sent yet" text="Boards appear here once a job-work challan to this vendor is issued." />}
    />
  );
}

const LEAD =
  "Sent on job-work challans, converted against the vendor's receipts, returned on return challans, and what is still with them.";

/** The stock-by-stage panel: every vendor holding boards, one picked at a time (the pick lives in the URL). */
export function VendorBoardsPanel({ vendor, hrefFor }: { vendor: string | null; hrefFor: (vendor: string | null) => string }) {
  const router = useRouter();
  const report = useVendorBoards(null);
  const vendors = report.data?.vendors ?? [];
  const current = vendors.find((v) => v.party_id === vendor) ?? vendors[0] ?? null;

  return (
    <GlassPanel padding="none" className="rise" aria-labelledby="vendor-boards-title">
      <div className="flex flex-col gap-3 p-5 md:flex-row md:items-end md:justify-between">
        <div className="flex min-w-0 flex-col gap-1">
          <h2 id="vendor-boards-title" className="t-h3 text-ink">
            Boards at vendors
          </h2>
          <p className="t-body-sm text-ink-3">{LEAD}</p>
        </div>
        {vendors.length > 1 ? (
          <Select
            className="min-w-0 md:w-72"
            label="Vendor"
            hideLabel
            options={vendors.map((v) => ({ value: v.party_id, label: v.party_name, description: v.party_number }))}
            value={current?.party_id ?? null}
            onChange={(value) => router.push(hrefFor(value) as Route, { scroll: false })}
          />
        ) : null}
      </div>
      {report.isError ? (
        <div className="p-5 pt-0">
          <ErrorBlock error={report.error} what="Boards at vendors" onRetry={() => void report.refetch()} />
        </div>
      ) : report.isPending ? (
        <DataTable label="Boards at vendors" columns={COLUMNS} rows={[]} rowKey={(r) => r.product_id} loading skeletonRows={3} />
      ) : current ? (
        <BoardsTable vendor={current} />
      ) : (
        <EmptyState
          compact
          icon="layers"
          title="No boards are out with a vendor"
          text="When you send boards to a vendor on a job-work challan, they show here until they are converted or come back."
        />
      )}
    </GlassPanel>
  );
}

/** A vendor's record: the boards they hold for you. */
export function VendorBoardsView({ partyId, partyName }: { partyId: string; partyName: string }) {
  const report = useVendorBoards(partyId);
  if (report.isError) return <ErrorBlock error={report.error} what="Boards with this vendor" onRetry={() => void report.refetch()} />;
  const vendor = report.data?.vendors[0];
  return (
    <GlassPanel padding="none" className="rise" aria-label={`Boards with ${partyName}`}>
      <div className="flex flex-col gap-1 p-5">
        <h2 className="t-h3 text-ink">Boards with {partyName}</h2>
        <p className="t-body-sm text-ink-3">{LEAD}</p>
      </div>
      {report.isPending ? (
        <DataTable label={`Boards with ${partyName}`} columns={COLUMNS} rows={[]} rowKey={(r) => r.product_id} loading skeletonRows={3} />
      ) : vendor ? (
        <BoardsTable vendor={vendor} />
      ) : (
        <EmptyState compact icon="layers" title="No boards sent yet" text="Boards appear here once a job-work challan to this vendor is issued." />
      )}
    </GlassPanel>
  );
}
