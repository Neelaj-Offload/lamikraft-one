"use client";

import type { Route } from "next";
import { useRouter } from "next/navigation";
import { useNow, useZone } from "@/lib/session/context";
import { monthLabel, pnlRangeFrom, shiftMonth, useProfitAndLoss, type PnlRange, type PnlReport, type PnlRow } from "~/data/expenses";
import { Page, PageHeader } from "~/shell/page";
import { ErrorBlock } from "~/shell/states";
import { Banner, ButtonLink, DataTable, EmptyState, GlassPanel, Money, Select, Skeleton, type Column } from "~/ui";

type Kind = "item" | "subtotal" | "result" | "heading";
interface Line {
  key: string;
  label: string;
  kind: Kind;
  row: PnlRow | null;
}

const crumbs = [{ label: "Finance", href: "/finance" as Route }];

/** The statement's URL: the month range and the currency live in the query string. */
export function hrefFor(r: PnlRange): Route {
  const params = new URLSearchParams({ from: r.from, to: r.to });
  if (r.currency) params.set("currency", r.currency);
  return `/finance/pnl?${params.toString()}` as Route;
}

const plural = (n: number, one: string, many: string) => (n === 1 ? `1 ${one}` : `${n} ${many}`);

/** Every line of the statement in reading order; restricted rows (null) are left out. */
export function statementLines(r: PnlReport): Line[] {
  const lines: Line[] = [
    { key: "h-sales", label: "Sales", kind: "heading", row: null },
    { key: "invoiced", label: "Invoiced, net of tax", kind: "item", row: r.invoiced },
    { key: "credit_notes", label: "Less credit notes", kind: "item", row: r.credit_notes },
    { key: "net_sales", label: "Sales", kind: "subtotal", row: r.net_sales },
  ];
  if (r.cost_of_goods) lines.push({ key: "cost_of_goods", label: "Cost of goods", kind: "item", row: r.cost_of_goods });
  if (r.gross_margin) lines.push({ key: "gross_margin", label: "Gross margin", kind: "subtotal", row: r.gross_margin });
  lines.push({ key: "h-bills", label: "Vendor bills", kind: "heading", row: null });
  for (const row of r.vendor_bills) lines.push({ key: row.key, label: row.label, kind: "item", row });
  lines.push({ key: "vendor_bills_total", label: "Vendor bills", kind: "subtotal", row: r.vendor_bills_total });
  lines.push({ key: "h-claims", label: "Paid reimbursements", kind: "heading", row: null });
  for (const row of r.reimbursements) lines.push({ key: row.key, label: row.label, kind: "item", row });
  lines.push({ key: "reimbursements_total", label: "Paid reimbursements", kind: "subtotal", row: r.reimbursements_total });
  if (r.net) lines.push({ key: "net", label: "Net", kind: "result", row: r.net });
  return lines;
}

function MonthSelect({ label, value, options, onChange }: { label: string; value: string; options: { value: string; label: string }[]; onChange: (v: string) => void }) {
  return <Select label={label} options={options} value={value} onChange={onChange} className="min-w-40" />;
}

/** Month in the reader's time zone, `YYYY-MM`. */
function monthIn(timeZone: string, now: Date): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit" }).format(now).slice(0, 7);
}

export function ProfitAndLoss({ params }: { params: { from?: string | null; to?: string | null; currency?: string | null } }) {
  const router = useRouter();
  const { locale, timeZone } = useZone();
  const now = useNow() ?? new Date();
  const thisMonth = monthIn(timeZone, now);
  const range = pnlRangeFrom(params, thisMonth);
  const query = useProfitAndLoss(range);
  const monthOptions = Array.from({ length: 36 }, (_, i) => shiftMonth(thisMonth, i)).map((m) => ({ value: m, label: monthLabel(m, locale, "long") }));
  const go = (next: Partial<PnlRange>) => router.push(hrefFor({ ...range, ...next }));
  const currency = query.data?.currency ?? range.currency;

  return (
    <Page>
      <PageHeader
        breadcrumb={crumbs}
        title="Profit and loss"
        lead="What came in, what it cost and what is left, month by month, in one currency at a time."
      />
      <div className="flex flex-wrap items-end gap-4">
        <MonthSelect label="From" value={range.from} options={monthOptions} onChange={(from) => go({ from, to: from > range.to ? from : range.to })} />
        <MonthSelect label="To" value={range.to} options={monthOptions} onChange={(to) => go({ to, from: to < range.from ? to : range.from })} />
        {currency ? (
          <Select
            label="Currency"
            options={[currency, ...(query.data?.other_currencies ?? []).map((o) => o.currency)].map((c) => ({ value: c, label: c }))}
            value={currency}
            onChange={(c) => go({ currency: c })}
            className="min-w-28"
          />
        ) : null}
      </div>
      {query.isError ? (
        <ErrorBlock error={query.error} what="The profit and loss" onRetry={() => void query.refetch()} />
      ) : query.isPending ? (
        <GlassPanel padding="lg">
          <Skeleton width="100%" height={320} />
        </GlassPanel>
      ) : (
        <Statement report={query.data} locale={locale} currencyHref={(c) => hrefFor({ ...range, currency: c })} />
      )}
    </Page>
  );
}

function Statement({ report, locale, currencyHref }: { report: PnlReport; locale: string; currencyHref: (currency: string) => Route }) {
  const lines = statementLines(report);
  const money = (amount: string) => <Money value={{ amount, currency: report.currency }} />;
  const columns: Column<Line>[] = [
    {
      key: "label",
      header: "",
      mobileLabel: "Line",
      primary: true,
      cell: (l) =>
        l.kind === "heading" ? (
          <span className="t-overline text-ink-3">{l.label}</span>
        ) : (
          <span className={l.kind === "item" ? "t-body text-ink-2" : "t-label text-ink"}>{l.label}</span>
        ),
    },
    ...report.months.map((m, i) => ({
      key: m,
      header: monthLabel(m, locale),
      numeric: true,
      cell: (l: Line) => (l.row ? <span className={l.kind === "item" ? "text-ink-2" : "text-ink"}>{money(l.row.amounts[i] ?? "0")}</span> : null),
    })),
    {
      key: "total",
      header: "Total",
      numeric: true,
      cell: (l) => (l.row ? <span className="t-label text-ink">{money(l.row.total)}</span> : null),
    },
  ];
  const nothing = report.invoiced.total === report.credit_notes.total && !/[1-9]/.test(report.invoiced.total) && report.vendor_bills.length === 0 && report.reimbursements.length === 0;

  return (
    <div className="stack gap-5">
      {(report.redacted_fields ?? []).length > 0 ? (
        <Banner tone="cobalt" title="Cost, gross margin and net are hidden">
          They come from the costs of record, which are not part of your role.
        </Banner>
      ) : null}
      {report.lines_without_cost > 0 && report.cost_of_goods ? (
        <Banner tone="amber" title={`${plural(report.lines_without_cost, "invoice line has", "invoice lines have")} no cost of record in ${report.currency}`}>
          Cost of goods and gross margin leave {report.lines_without_cost === 1 ? "it" : "them"} out:{" "}
          {report.uncosted_lines
            .slice(0, 5)
            .map((u) => `${u.document_number ?? "draft"} line ${u.line_no}`)
            .join(", ")}
          {report.lines_without_cost > 5 ? " and more" : ""}. Record a cost in {report.currency} for those products to complete the picture.
        </Banner>
      ) : null}
      {report.other_currencies.length > 0 ? (
        <Banner
          tone="cobalt"
          title="Some documents are in other currencies"
          action={
            <span className="flex flex-wrap gap-2">
              {report.other_currencies.map((o) => (
                <ButtonLink key={o.currency} size="sm" variant="secondary" href={currencyHref(o.currency)}>
                  {`View in ${o.currency}`}
                </ButtonLink>
              ))}
            </span>
          }
        >
          {report.other_currencies
            .map((o) => {
              const parts = [
                o.invoices ? plural(o.invoices, "invoice", "invoices") : null,
                o.credit_notes ? plural(o.credit_notes, "credit note", "credit notes") : null,
                o.vendor_bills ? plural(o.vendor_bills, "vendor bill", "vendor bills") : null,
                o.reimbursements ? plural(o.reimbursements, "reimbursement", "reimbursements") : null,
              ].filter(Boolean);
              return `${o.currency}: ${parts.join(", ")}`;
            })
            .join(" · ")}
          . Amounts are never converted, so each currency has its own statement.
        </Banner>
      ) : null}
      <GlassPanel padding="none">
        {nothing ? (
          <EmptyState
            icon="chartLine"
            title={`Nothing in ${report.currency} for these months`}
            text="Issued invoices, vendor bills and paid reimbursements appear here as they happen."
            compact
          />
        ) : (
          <DataTable label={`Profit and loss in ${report.currency}`} columns={columns} rows={lines} rowKey={(l) => l.key} mobile="scroll" />
        )}
      </GlassPanel>
    </div>
  );
}
