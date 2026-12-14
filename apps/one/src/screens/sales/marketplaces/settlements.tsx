"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState, type FormEvent } from "react";
import { ProblemError, type ValidationIssue } from "@/lib/api/errors";
import { useSession } from "@/lib/session/context";
import {
  fetchSettlements,
  importSettlement,
  MARKETPLACE_INVALIDATE,
  SETTLEMENT_TEMPLATE_URL,
  useSettlementReport,
  useSettlement,
  useSettlements,
  type ChannelDetail,
  type ProductPayout,
  type Settlement,
  type SettlementParser,
} from "~/data/marketplaces";
import { ErrorBlock } from "~/shell/states";
import {
  Badge,
  Banner,
  Button,
  ButtonLink,
  DataTable,
  DatePicker,
  DateText,
  EmptyState,
  FileField,
  GlassPanel,
  Modal,
  Money,
  Select,
  SkeletonText,
  toast,
  type Column,
} from "~/ui";

export const SETTLEMENT_READ = "marketplaces.settlement.read";
export const SETTLEMENT_IMPORT = "marketplaces.settlement.import";

const LAYOUT_LABEL: Record<SettlementParser, string> = {
  amazon: "Amazon settlement flat file (V2)",
  flipkart: "Flipkart settlement report",
  generic: "Lamikraft template",
};

const defaultLayout = (kind: string): SettlementParser => (kind === "amazon" || kind === "flipkart" ? kind : "generic");

function uploadProblem(error: unknown): string {
  if (error instanceof ProblemError && error.status === 415) return "Only CSV, TXT or XLSX files can be read. Save the report in one of those formats.";
  if (error instanceof ProblemError && error.status === 413) return "The file is too large. Split the report by period and upload each part.";
  if (error instanceof ProblemError && error.status === 409) return "This file was already imported for the channel.";
  if (error instanceof ProblemError) {
    const issues = Array.isArray(error.problem.errors) ? (error.problem.errors as ValidationIssue[]) : [];
    const rows = issues.filter((e) => Array.isArray(e.loc) && e.loc[0] === "file").slice(0, 3);
    const detail = rows.map((e) => `row ${String(e.loc[2] ?? "?")}: ${e.msg}`).join("; ");
    return detail ? `${error.detail ?? error.title} (${detail})` : (error.detail ?? error.title);
  }
  return "The upload did not finish. Check your connection and try again.";
}

function period(s: Pick<Settlement, "period_from" | "period_to">) {
  if (!s.period_from && !s.period_to) return <span className="text-ink-3">No period</span>;
  return (
    <span className="whitespace-nowrap">
      <DateText value={s.period_from} style="business" /> – <DateText value={s.period_to} style="business" />
    </span>
  );
}

/** The Settlements tab of a channel: upload a report, the list of reports, and the payout by product. */
export function SettlementsPanel({ channel }: { channel: ChannelDetail }) {
  const { permissionKeys } = useSession();
  const canImport = permissionKeys.has(SETTLEMENT_IMPORT);
  const list = useSettlements(channel.id);
  const [selected, setSelected] = useState<string | null>(null);
  const [uploading, setUploading] = useState(0);
  const current = selected ?? list.data?.[0]?.id ?? null;
  const canFetch = channel.capabilities.fetch_settlements?.allowed === true;
  const queryClient = useQueryClient();
  const pull = useMutation({
    mutationFn: () => fetchSettlements(channel.id),
    onSuccess: async (r) => {
      await Promise.all(MARKETPLACE_INVALIDATE.map((queryKey) => queryClient.invalidateQueries({ queryKey })));
      const failed = r.reports.filter((x) => x.outcome === "failed");
      const summary = `${r.imported} imported, ${r.skipped} already here${r.failed ? `, ${r.failed} could not be read` : ""}.`;
      if (failed.length) toast.warning("Some reports were not imported", { description: `${summary} ${failed[0]!.report_id}: ${failed[0]!.reason ?? ""}` });
      else if (r.imported === 0) toast.info("No new settlement reports", { description: summary });
      else toast.success("Settlement reports fetched", { description: r.more_available ? `${summary} More are waiting: fetch again.` : summary });
    },
    onError: (error) =>
      toast.error("Nothing was fetched", { description: error instanceof ProblemError ? (error.detail ?? error.title) : "The connection dropped. Try again." }),
  });

  const columns: Column<Settlement>[] = [
    { key: "period", header: "Period", primary: true, cell: (s) => period(s) },
    {
      key: "file",
      header: "File",
      hideOnMobile: true,
      cell: (s) => (
        <span className="flex min-w-0 flex-col">
          <span className="truncate">{s.source_file_name}</span>
          <span className="t-caption text-ink-3">
            {s.uploaded_by_name ?? "Someone"} · <DateText value={s.uploaded_at} style="relative" />
          </span>
        </span>
      ),
    },
    { key: "gross", header: "Gross sales", numeric: true, cell: (s) => <Money value={{ amount: s.gross, currency: s.currency }} /> },
    { key: "deductions", header: "Deductions", numeric: true, cell: (s) => <Money value={{ amount: s.deductions, currency: s.currency }} /> },
    { key: "net", header: "Net payout", numeric: true, cell: (s) => <Money value={{ amount: s.net, currency: s.currency }} className="text-ink" /> },
    {
      key: "unmapped",
      header: "SKUs",
      hideOnMobile: true,
      cell: (s) =>
        s.unmapped_count > 0 ? (
          <Badge tone="amber" icon="alert" size="sm">
            {s.unmapped_count} not mapped
          </Badge>
        ) : (
          <Badge tone="leaf" dot size="sm">
            All mapped
          </Badge>
        ),
    },
  ];

  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        {canFetch ? (
          <Button iconLeft="download" loading={pull.isPending} onPress={() => pull.mutate()}>
            Fetch settlements
          </Button>
        ) : null}
        {canImport ? (
          <Button variant={canFetch ? "secondary" : "primary"} iconLeft="upload" onPress={() => setUploading((n) => n + 1)}>
            Upload a settlement report
          </Button>
        ) : null}
        <ButtonLink external href={SETTLEMENT_TEMPLATE_URL} download variant="secondary" iconLeft="download">
          Download the template
        </ButtonLink>
        <p className="t-caption text-ink-3">
          {canFetch
            ? "Fetch pulls the settlement reports Amazon generated in the last 90 days; each imports once."
            : channel.kind === "amazon" || channel.kind === "flipkart"
            ? `Upload the ${LAYOUT_LABEL[defaultLayout(channel.kind)]} as the platform gives it.`
            : "Fill the template (order id, SKU, heading, amount) from the platform's statement."}
        </p>
      </div>

      {list.isError ? (
        <ErrorBlock error={list.error} what="Settlement reports" onRetry={() => void list.refetch()} />
      ) : (
        <GlassPanel padding="none" className="rise">
          <DataTable
            label="Settlement reports"
            columns={columns}
            rows={list.data ?? []}
            rowKey={(s) => s.id}
            onRowAction={(s) => setSelected(s.id)}
            selectedKey={current ?? undefined}
            loading={list.isPending}
            skeletonRows={3}
            empty={
              <EmptyState
                icon="receipt"
                title="No settlement reports yet"
                text="Upload each payout report: every amount keeps its heading, and the report shows what each product really earned."
              />
            }
          />
        </GlassPanel>
      )}

      {current ? <SettlementReportView key={current} settlementId={current} /> : null}
      {uploading > 0 ? <UploadDialog key={uploading} channel={channel} onClose={() => setUploading(0)} onImported={setSelected} /> : null}
    </div>
  );
}

function payoutName(row: ProductPayout) {
  if (row.product_id) {
    return (
      <span className="flex min-w-0 flex-col">
        <span className="t-label lk-mono truncate text-ink">{row.product_key}</span>
        <span className="t-caption truncate text-ink-3">
          {row.product_name}
          {row.design_no ? ` · ${row.design_no}` : ""}
        </span>
      </span>
    );
  }
  if (row.channel_sku) {
    return (
      <span className="flex min-w-0 flex-col gap-1">
        <span className="t-label lk-mono truncate text-ink">{row.channel_sku}</span>
        <Badge tone="amber" size="sm">
          Not mapped
        </Badge>
      </span>
    );
  }
  return <span className="text-ink-2">Not tied to a product</span>;
}

function SettlementReportView({ settlementId }: { settlementId: string }) {
  const detail = useSettlement(settlementId);
  const report = useSettlementReport(settlementId);
  if (report.isError) return <ErrorBlock error={report.error} what="This settlement report" onRetry={() => void report.refetch()} />;
  if (report.isPending) {
    return (
      <GlassPanel padding="md">
        <SkeletonText lines={4} />
      </GlassPanel>
    );
  }
  const { settlement, deduction_headings: headings, rows, totals } = report.data;
  const money = (amount: string, strong = false) => <Money value={{ amount, currency: settlement.currency }} className={strong ? "text-ink" : undefined} />;
  type Row = ProductPayout & { key: string; total?: boolean };
  const tableRows: Row[] = [
    ...rows.map((r, i) => ({ ...r, key: r.product_id ?? (r.channel_sku ? `sku:${r.channel_sku}` : `none:${i}`) })),
    { ...totals, key: "totals", total: true },
  ];
  const columns: Column<Row>[] = [
    { key: "product", header: "Product", primary: true, cell: (r) => (r.total ? <span className="t-label text-ink">Total</span> : payoutName(r)) },
    { key: "units", header: "Units", numeric: true, cell: (r) => <span className="lk-tnum">{Number(r.units).toLocaleString()}</span> },
    { key: "gross", header: "Gross sales", numeric: true, cell: (r) => money(r.gross, r.total) },
    ...headings.map((h) => ({ key: `d:${h}`, header: h, numeric: true, hideOnMobile: true, cell: (r: Row) => money(r.deductions[h] ?? "0", r.total) })),
    { key: "other", header: "Other", numeric: true, hideOnMobile: true, cell: (r) => money(r.other, r.total) },
    { key: "net", header: "Net payout", numeric: true, cell: (r) => money(r.net, true) },
  ];
  const unmapped = detail.data?.unmapped_skus ?? [];

  return (
    <section className="flex min-w-0 flex-col gap-3" aria-label="Settlement by product">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="t-h3 text-ink">By product · {period(settlement)}</h3>
        <p className="t-caption text-ink-3">
          {LAYOUT_LABEL[settlement.parser]}
          {settlement.external_ref ? ` · settlement ${settlement.external_ref}` : ""} · {settlement.line_count} amounts
        </p>
      </div>
      {unmapped.length > 0 ? (
        <Banner tone="amber" title={`${unmapped.length} ${unmapped.length === 1 ? "SKU is" : "SKUs are"} not mapped to a product.`}>
          {unmapped.map((u) => u.channel_sku).join(", ")}. Their amounts are kept and shown on their own rows; map them under Products to see
          them per product next time.
        </Banner>
      ) : null}
      <GlassPanel padding="none" className="rise">
        <DataTable label="Settlement by product" columns={columns} rows={tableRows} rowKey={(r) => r.key} dense />
      </GlassPanel>
    </section>
  );
}

function UploadDialog({ channel, onClose, onImported }: { channel: ChannelDetail; onClose: () => void; onImported: (id: string) => void }) {
  const formId = useId();
  const queryClient = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [layout, setLayout] = useState<SettlementParser>(defaultLayout(channel.kind));
  const [from, setFrom] = useState<string | null>(null);
  const [to, setTo] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const run = useMutation({
    mutationFn: (chosen: File) => importSettlement(channel.id, chosen, { parser: layout, period_from: from, period_to: to }),
    onSuccess: async (detail) => {
      await queryClient.invalidateQueries({ queryKey: ["marketplaces", "settlements"] });
      toast.success("Settlement imported", {
        description:
          detail.unmapped_count > 0
            ? `${detail.line_count} amounts; ${detail.unmapped_count} SKUs are not mapped yet.`
            : `${detail.line_count} amounts, every SKU mapped.`,
      });
      onImported(detail.id);
      onClose();
    },
    onError: (e) => setError(uploadProblem(e)),
  });
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!file) return setError("Choose the report file.");
    if (from && to && from > to) return setError("The period ends before it starts.");
    setError(null);
    run.mutate(file);
  };
  return (
    <Modal
      isOpen
      onOpenChange={(open) => (open ? undefined : onClose())}
      title={`Upload a ${channel.name} settlement report`}
      description="Each amount keeps the heading the report gives it. Nothing changes in stock or accounts."
      actions={
        <>
          <Button variant="ghost" onPress={onClose}>
            Cancel
          </Button>
          <Button type="submit" form={formId} loading={run.isPending}>
            Import report
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={submit} noValidate className="flex flex-col gap-4">
        {error ? (
          <Banner tone="ember" title="Not imported.">
            {error}
          </Banner>
        ) : null}
        <FileField label="Report file" accept={[".csv", ".txt", ".xlsx"]} onSelect={(files) => setFile(files[0] ?? null)} isDisabled={run.isPending} />
        <Select
          label="Layout"
          options={(Object.keys(LAYOUT_LABEL) as SettlementParser[]).map((p) => ({ value: p, label: LAYOUT_LABEL[p] }))}
          value={layout}
          onChange={(v) => setLayout(v as SettlementParser)}
        />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <DatePicker label="Period from" optional value={from} onChange={setFrom} help="Only when the report has no period." />
          <DatePicker label="Period to" optional value={to} onChange={setTo} />
        </div>
      </form>
    </Modal>
  );
}
