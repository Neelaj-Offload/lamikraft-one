"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { fetchSetting } from "@/features/settings/api";
import { queryKeys } from "@/lib/api/query-keys";
import { useSession } from "@/lib/session/context";
import { fetchPayables, PAYABLES_PAGE_SIZE, purchasingKeys, type PayableRow, type PayableStep, type PayablesPage } from "~/data/purchasing";
import { Page, PageHeader } from "~/shell/page";
import { ErrorBlock, NotPermitted } from "~/shell/states";
import { Badge, Button, ChipGroup, ChipLink, Code, DataTable, DateText, EmptyState, GlassPanel, Money, Tabs, TextLink, type Column } from "~/ui";
import { BILL_STATUS, paymentStatus } from "./labels";
import { payablesHref, type PayablesState } from "./list-state";
import { ListFooter, PurchasingSwitch, stagger, StatusBadge } from "./parts";
import { RecordPaymentDialog, type PaymentTarget } from "./payment-dialog";
import { asRoute } from "./views";

const STEP_LABEL: Record<PayableStep, string> = {
  to_approve: "To approve",
  to_pay: "To pay",
  part_paid: "Part paid",
  paid: "Paid",
  advances: "Advances",
};

const STEP_LEAD: Record<PayableStep, string> = {
  to_approve: "Bills recorded but not yet handed to finance. Match them on their purchase order first.",
  to_pay: "Bills handed to finance with nothing paid yet, oldest first.",
  part_paid: "Bills with a payment against them and something still owed.",
  paid: "Bills paid in full, newest first.",
  advances: "Money paid against a purchase order before its bill.",
};

/** What the step's figure means, next to its totals. */
const STEP_FIGURE: Record<PayableStep, string> = {
  to_approve: "Billed",
  to_pay: "Owed",
  part_paid: "Still owed",
  paid: "Paid",
  advances: "Paid in advance",
};

interface EntityOption {
  code: string;
  name: string;
}

function entitiesFrom(value: unknown): EntityOption[] {
  const list = value && typeof value === "object" && "entities" in value ? (value as { entities: unknown }).entities : null;
  if (!Array.isArray(list)) return [];
  return list.flatMap((item) =>
    item && typeof item === "object" && typeof (item as EntityOption).code === "string" && typeof (item as EntityOption).name === "string"
      ? [{ code: (item as EntityOption).code, name: (item as EntityOption).name }]
      : [],
  );
}

function billColumns(step: PayableStep, state: PayablesState, onPay: (row: PayableRow) => void): Column<PayableRow>[] {
  const owing = step === "to_pay" || step === "part_paid";
  return [
    {
      key: "bill",
      header: "Bill",
      primary: true,
      cell: (row) => (
        <span className="flex min-w-0 flex-col gap-0.5">
          <TextLink href={asRoute(row.path)}>
            <Code>{row.bill_number ?? row.purchase_order.number}</Code>
          </TextLink>
          <span className="t-caption text-ink-3">
            {row.bill_date ? (
              <>
                Dated <DateText value={row.bill_date} style="business" /> ·{" "}
              </>
            ) : null}
            {row.purchase_order.number}
          </span>
        </span>
      ),
    },
    {
      key: "vendor",
      header: "Vendor",
      cell: (row) => (
        <span className="flex min-w-0 flex-col gap-0.5">
          {state.vendor ? (
            <span className="truncate text-ink">{row.vendor.display_name}</span>
          ) : (
            <TextLink href={asRoute(payablesHref({ ...state, vendor: row.vendor.id, offset: 0 }))} className="truncate">
              {row.vendor.display_name}
            </TextLink>
          )}
          {row.billing_entity ? <span className="t-caption text-ink-3">Billed as {row.billing_entity.name}</span> : null}
        </span>
      ),
    },
    owing
      ? {
          key: "age",
          header: "Age",
          numeric: true,
          cell: (row) =>
            row.age_days === null ? null : (
              <span className="flex flex-col items-end gap-0.5">
                <span className="t-label lk-tnum text-ink">{row.age_days === 1 ? "1 day" : `${row.age_days} days`}</span>
                {row.age_days > 30 ? (
                  <Badge tone="ember" size="sm" icon="clock">
                    Over 30 days
                  </Badge>
                ) : null}
              </span>
            ),
        }
      : step === "to_approve"
        ? { key: "state", header: "Where it is", cell: (row) => <span className="text-ink-2">{BILL_STATUS[row.bill_status ?? ""] ?? row.bill_status}</span> }
        : {
            key: "paid-on",
            header: "Last paid",
            cell: (row) =>
              row.last_payment_date ? (
                <span className="flex flex-col gap-0.5">
                  <DateText value={row.last_payment_date} style="business" />
                  <span className="t-caption lk-mono text-ink-3">{row.last_payment_number}</span>
                </span>
              ) : null,
          },
    {
      key: "amount",
      header: owing ? "Still owed" : step === "paid" ? "Paid" : "Billed",
      numeric: true,
      cell: (row) => (
        <span className="flex flex-col items-end gap-0.5">
          <Money value={{ amount: owing ? row.outstanding_amount : step === "paid" ? row.paid_amount : row.total_amount, currency: row.currency }} className="t-label text-ink" />
          {step === "part_paid" ? (
            <span className="t-caption text-ink-3">
              of <Money value={{ amount: row.total_amount, currency: row.currency }} />
            </span>
          ) : null}
        </span>
      ),
    },
    {
      key: "action",
      header: "Payment",
      hideOnMobile: false,
      cell: (row) =>
        row.capabilities.record_payment?.allowed ? (
          <Button variant="secondary" size="sm" iconLeft="banknote" onPress={() => onPay(row)}>
            Record payment
          </Button>
        ) : row.payment_status ? (
          <StatusBadge look={paymentStatus(row.payment_status)} size="sm" />
        ) : null,
    },
  ];
}

function advanceColumns(state: PayablesState): Column<PayableRow>[] {
  return [
    {
      key: "order",
      header: "Purchase order",
      primary: true,
      cell: (row) => (
        <TextLink href={asRoute(row.path)}>
          <Code>{row.purchase_order.number}</Code>
        </TextLink>
      ),
    },
    {
      key: "vendor",
      header: "Vendor",
      cell: (row) =>
        state.vendor ? (
          <span className="truncate text-ink">{row.vendor.display_name}</span>
        ) : (
          <TextLink href={asRoute(payablesHref({ ...state, vendor: row.vendor.id, offset: 0 }))} className="truncate">
            {row.vendor.display_name}
          </TextLink>
        ),
    },
    { key: "entity", header: "Billed as", hideOnMobile: true, cell: (row) => row.billing_entity?.name ?? null },
    {
      key: "paid-on",
      header: "Paid on",
      cell: (row) =>
        row.last_payment_date ? (
          <span className="flex flex-col gap-0.5">
            <DateText value={row.last_payment_date} style="business" />
            <span className="t-caption lk-mono text-ink-3">{row.last_payment_number}</span>
          </span>
        ) : null,
    },
    { key: "amount", header: "Advance", numeric: true, cell: (row) => <Money value={{ amount: row.paid_amount, currency: row.currency }} className="t-label text-ink" /> },
  ];
}

function StepTotals({ page, step }: { page: PayablesPage; step: PayableStep }) {
  const summary = page.steps.find((candidate) => candidate.step === step);
  if (!summary || summary.totals.length === 0) return null;
  return (
    <p className="t-body-sm flex flex-wrap items-baseline gap-x-3 gap-y-1 text-ink-2">
      <span className="t-overline text-ink-3">{STEP_FIGURE[step]}</span>
      {summary.totals.map((total) => (
        <Money key={total.currency} value={total} className="t-stat-sm text-ink" />
      ))}
    </p>
  );
}

/**
 * Payables: what vendors are owed and what was paid, one step at a time. The billing entity and the vendor narrow
 * every step; the tabs count each step under those filters. Finance and management record payments from here.
 */
export function Payables({ state }: { state: PayablesState }) {
  const { permissionKeys } = useSession();
  const allowed = permissionKeys.has("procurement.payment.read");
  const query = useQuery({
    queryKey: purchasingKeys.payables({ ...state }),
    queryFn: ({ signal }) => fetchPayables(state, signal),
    enabled: allowed,
  });
  const entities = useQuery({
    queryKey: queryKeys.org.setting("billing_entities"),
    queryFn: ({ signal }) => fetchSetting("billing_entities", signal),
    enabled: allowed,
  });
  const [paying, setPaying] = useState<PaymentTarget | null>(null);
  const options = entitiesFrom(entities.data?.value);
  const href = (next: Partial<PayablesState>) => asRoute(payablesHref({ ...state, offset: 0, ...next }));
  const counts = new Map((query.data?.steps ?? []).map((summary) => [summary.step, summary.count]));
  const vendorName = state.vendor ? query.data?.items[0]?.vendor.display_name : undefined;
  const onPay = (row: PayableRow) =>
    setPaying({
      kind: "bill",
      id: row.id,
      number: row.bill_number ?? row.purchase_order.number,
      vendorId: row.vendor.id,
      vendorName: row.vendor.display_name,
      currency: row.currency,
      outstanding: row.outstanding_amount,
    });
  const columns = state.step === "advances" ? advanceColumns(state) : billColumns(state.step, state, onPay);

  const header = (
    <PageHeader eyebrow="Purchasing" title="Payables" lead="What vendors are owed and what has been paid, from the bill's approval to its last payment." />
  );
  if (!allowed) {
    return (
      <Page>
        {header}
        <NotPermitted what="Payables" icon="wallet" />
      </Page>
    );
  }

  return (
    <Page>
      {header}
      <div className="rise flex min-w-0 flex-col gap-4" style={stagger(1)}>
        <PurchasingSwitch current="payables" />
        {options.length > 0 || state.vendor ? (
          <ChipGroup label="Filter payables">
            {options.length > 0 ? (
              <>
                <ChipLink href={href({ entity: null })} selected={state.entity === null} scroll={false}>
                  All entities
                </ChipLink>
                {options.map((option) => (
                  <ChipLink key={option.code} href={href({ entity: option.code })} selected={state.entity === option.code} scroll={false}>
                    {option.name}
                  </ChipLink>
                ))}
              </>
            ) : null}
            {state.vendor ? (
              <ChipLink href={href({ vendor: null })} selected icon="x" scroll={false}>
                {vendorName ? `Only ${vendorName}` : "Only one vendor"}
              </ChipLink>
            ) : null}
          </ChipGroup>
        ) : null}
      </div>

      <Tabs
        label="Payment steps"
        selectedKey={state.step}
        tabs={(Object.keys(STEP_LABEL) as PayableStep[]).map((step) => ({ id: step, label: STEP_LABEL[step], count: counts.get(step), href: href({ step }) }))}
      />

      <div className="flex min-w-0 flex-wrap items-end justify-between gap-3">
        <p className="t-body-sm text-ink-3">{STEP_LEAD[state.step]}</p>
        {query.data ? <StepTotals page={query.data} step={state.step} /> : null}
      </div>

      {query.isError ? (
        <ErrorBlock error={query.error} what="Payables" onRetry={() => void query.refetch()} />
      ) : (
        <GlassPanel padding="none" className="rise min-w-0" style={stagger(2)}>
          <DataTable
            label={`Payables: ${STEP_LABEL[state.step].toLowerCase()}`}
            columns={columns}
            rows={query.data?.items ?? []}
            rowKey={(row) => row.id}
            loading={query.isPending}
            skeletonRows={6}
            empty={
              <EmptyState
                compact
                icon={state.step === "paid" || state.step === "advances" ? "banknote" : "receipt"}
                title={state.step === "to_pay" ? "Nothing waiting to be paid" : `Nothing ${STEP_LABEL[state.step].toLowerCase()}`}
                text={
                  state.entity || state.vendor
                    ? "Nothing here under these filters."
                    : state.step === "to_pay"
                      ? "Bills appear here once they are matched and handed to finance on their purchase order."
                      : "Bills move here as they are approved and paid."
                }
              />
            }
          />
        </GlassPanel>
      )}

      <ListFooter page={query.data} noun={state.step === "advances" ? "advances" : "bills"} label="Payables pages" pageSize={PAYABLES_PAGE_SIZE} hrefFor={(offset) => asRoute(payablesHref({ ...state, offset }))} />

      {paying ? <RecordPaymentDialog target={paying} refreshKey={purchasingKeys.payables({ ...state })} onClose={() => setPaying(null)} /> : null}
    </Page>
  );
}
