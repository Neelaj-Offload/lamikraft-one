"use client";

import { useMemo, useState } from "react";
import { useFinanceCommand } from "@/features/finance/use-finance-command";
import { useSession } from "@/lib/session/context";
import { invoiceSeriesKey, updateInvoiceSeries, useInvoiceSeries, type InvoiceSeries } from "~/data/finance-tally";
import { monthOptions, patternProblems, samplePattern, tallyHref } from "~/data/tally-export";
import { isoToday } from "~/screens/sales/leads/labels";
import { useStepUp } from "~/screens/settings-access/step-up";
import { PageSection } from "~/shell/page";
import { ErrorBlock } from "~/shell/states";
import { Banner, Button, ButtonLink, Checkbox, Code, GlassPanel, IntegerField, KeyValue, Select, Skeleton, TextField } from "~/ui";

/**
 * "Export for Tally": the issued invoices of one month as Tally sales vouchers, one row per line,
 * as a plain CSV download. The column layout waits on the accounts team's confirmation.
 */
export function TallyExportPanel({ index }: { index: number }) {
  const { zone } = useSession();
  const months = useMemo(() => monthOptions(isoToday(zone.timeZone)), [zone.timeZone]);
  const [month, setMonth] = useState<string>(months[0]?.value ?? "");
  const [registered, setRegistered] = useState(false);
  const chosen = months.find((m) => m.value === month) ?? months[0];

  return (
    <PageSection
      title="Export for Tally"
      description="Every invoice issued in the month as Tally sales vouchers: one row per invoice line with GSTIN, state, HSN and the CGST, SGST and IGST split. Credit notes are not included."
      index={index}
    >
      <GlassPanel padding="lg" className="flex min-w-0 flex-col gap-4">
        <div className="flex min-w-0 flex-wrap items-end gap-4">
          <Select className="min-w-0 flex-1 basis-56" label="Month" options={months.map((m) => ({ value: m.value, label: m.label }))} value={month} onChange={setMonth} />
          <Checkbox label="Registered customers only" description="Customers with a GSTIN on the invoice (B2B)" isSelected={registered} onChange={setRegistered} />
          {chosen ? (
            <ButtonLink external download href={tallyHref(chosen.from, chosen.to, registered)} iconLeft="download">
              Download CSV
            </ButtonLink>
          ) : null}
        </div>
        <p className="t-caption text-ink-3">
          The column layout is to be confirmed by the accounts team before the first month is imported into Tally. Amounts are in each invoice&apos;s currency.
        </p>
      </GlassPanel>
    </PageSection>
  );
}

const RESET_OPTIONS = [
  { value: "financial_year", label: "Every financial year (April)" },
  { value: "never", label: "Never" },
];
const MISSING_OPTIONS = [
  { value: "intra_state", label: "Within the state (CGST + SGST)", description: "The default" },
  { value: "inter_state", label: "Another state (IGST)" },
];

/** The invoice number series and the GST rule for a missing state (the `finance_invoicing` setting). */
export function InvoiceSeriesPanel({ index }: { index: number }) {
  const query = useInvoiceSeries();
  return (
    <PageSection
      title="Invoice numbers and GST"
      description="The pattern issued invoices are numbered with, so they can follow your Tally series, and what an invoice assumes when a state is not recorded."
      index={index}
    >
      {query.isError ? (
        <ErrorBlock error={query.error} what="The invoice series" onRetry={() => void query.refetch()} />
      ) : query.data ? (
        query.data.capabilities.manage?.allowed ? (
          <SeriesForm key={query.data.version} series={query.data} />
        ) : (
          <SeriesFacts series={query.data} />
        )
      ) : (
        <GlassPanel padding="lg">
          <Skeleton width="60%" height={20} />
        </GlassPanel>
      )}
    </PageSection>
  );
}

function SeriesFacts({ series }: { series: InvoiceSeries }) {
  return (
    <GlassPanel padding="lg">
      <KeyValue
        rows
        items={[
          { label: "Pattern", value: <Code>{series.invoice_number_pattern}</Code> },
          { label: "Restarts", value: RESET_OPTIONS.find((o) => o.value === series.invoice_number_reset)?.label ?? series.invoice_number_reset },
          { label: "Next invoice", value: <Code>{series.next_document_number}</Code> },
          { label: "State not recorded", value: MISSING_OPTIONS.find((o) => o.value === series.missing_state_treatment)?.label ?? series.missing_state_treatment },
        ]}
      />
    </GlassPanel>
  );
}

function SeriesForm({ series }: { series: InvoiceSeries }) {
  const { run, pending, offline } = useFinanceCommand<InvoiceSeries>(invoiceSeriesKey());
  const stepUp = useStepUp();
  const [pattern, setPattern] = useState(series.invoice_number_pattern);
  const [reset, setReset] = useState<InvoiceSeries["invoice_number_reset"]>(series.invoice_number_reset);
  const [missing, setMissing] = useState<InvoiceSeries["missing_state_treatment"]>(series.missing_state_treatment);
  const [next, setNext] = useState<number | null>(null);
  const problems = patternProblems(pattern.trim(), reset);
  const changed = pattern.trim() !== series.invoice_number_pattern || reset !== series.invoice_number_reset || missing !== series.missing_state_treatment || next !== null;
  const preview = problems.length ? null : samplePattern(pattern.trim(), next ?? series.next_number, series.period);

  const save = () =>
    void run(
      "series",
      (k) =>
        stepUp.run(() =>
          updateInvoiceSeries(
            { expected_version: series.version, invoice_number_pattern: pattern.trim(), invoice_number_reset: reset, missing_state_treatment: missing, next_number: next },
            k,
          ),
        ),
      { done: "Invoice numbering saved", failed: "That did not go through", write: (result) => result },
    );

  return (
    <GlassPanel padding="lg" className="flex min-w-0 flex-col gap-5">
      <div className="grid min-w-0 gap-4 md:grid-cols-2">
        <TextField
          label="Number pattern"
          value={pattern}
          onChange={setPattern}
          maxLength={60}
          error={problems.length ? problems.join(" ") : undefined}
          help={
            <>
              Tokens: <Code>{"{fy}"}</Code> 2026-27, <Code>{"{fy_short}"}</Code> 26-27, <Code>{"{yyyy}"}</Code>, <Code>{"{yy}"}</Code>, <Code>{"{seq:04}"}</Code> the running number.
            </>
          }
        />
        <Select label="Restart the running number" options={RESET_OPTIONS} value={reset} onChange={(v) => setReset(v as InvoiceSeries["invoice_number_reset"])} />
        <IntegerField
          label="Continue from"
          optional
          minValue={1}
          value={next}
          onChange={setNext}
          help={`The next invoice of ${series.period === "all" ? "the series" : series.period} gets at least this number (now ${series.next_number}). It never goes back.`}
        />
        <Select
          label="When a state is not recorded"
          options={MISSING_OPTIONS}
          value={missing}
          onChange={(v) => setMissing(v as InvoiceSeries["missing_state_treatment"])}
          help="Such invoices are flagged so the place of supply can be checked."
        />
      </div>
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-3">
        <span className="t-body-sm text-ink-2">
          Next invoice: <Code>{preview ?? series.next_document_number}</Code>
        </span>
        <Button loading={pending === "series"} isDisabled={Boolean(offline) || !changed || problems.length > 0} onPress={save}>
          Save numbering
        </Button>
      </div>
      {offline ? <Banner tone="amber" title="You are offline.">Saving works again once the connection is back.</Banner> : null}
      {stepUp.dialog}
    </GlassPanel>
  );
}
