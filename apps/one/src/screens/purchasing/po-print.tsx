"use client";

import { useQuery } from "@tanstack/react-query";
import { fetchPurchaseOrder, type PoDetail } from "@/features/procurement/api";
import { fetchSetting } from "@/features/settings/api";
import { queryKeys } from "@/lib/api/query-keys";
import { UnitPrice } from "~/screens/sales/quotations/parts";
import { ErrorBlock, LoadingBlock } from "~/shell/states";
import { Banner, Button, ButtonLink, DateText, Money, Qty } from "~/ui";
import { asRoute } from "./views";

/**
 * Print rules for this document only: A4 with print margins; on screen the sheet sits on the ground like paper with
 * the toolbar above it. Colours are tokens and the sheet prints exactly as shown.
 */
const PRINT_CSS = `
.pp-desk { min-height: 100dvh; padding: var(--space-6) var(--space-4) var(--space-16); }
.pp-column { margin: 0 auto; width: 100%; max-width: 210mm; display: flex; flex-direction: column; gap: var(--space-5); }
.pp-sheet {
  position: relative; overflow: hidden; background: var(--surface); color: var(--ink);
  border: 1px solid var(--line); border-radius: var(--radius-md); box-shadow: var(--shadow-raised);
  padding: 14mm 12mm; display: flex; flex-direction: column; gap: 7mm; min-height: 297mm;
}
.pp-watermark {
  position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; pointer-events: none;
  font-family: var(--font-serif); font-size: 120px; line-height: 1; letter-spacing: 0.12em; text-transform: uppercase;
  color: var(--ink); opacity: 0.06; transform: rotate(-24deg); user-select: none;
}
.pp-rule { border-top: 1px solid var(--line-strong); }
.pp-block { border: 1px solid var(--line-strong); border-radius: var(--radius-sm); padding: 4mm; display: flex; flex-direction: column; gap: 1mm; break-inside: avoid; }
.pp-table { width: 100%; border-collapse: collapse; }
.pp-table th, .pp-table td { padding: 2.2mm 2mm; text-align: left; vertical-align: top; }
.pp-table thead th { border-top: 1px solid var(--line-strong); border-bottom: 1px solid var(--line-strong); }
.pp-table tbody td { border-bottom: 1px solid var(--line); }
.pp-table tbody tr { break-inside: avoid; }
.pp-table .pp-num { text-align: right; white-space: nowrap; }
.pp-table tfoot th, .pp-table tfoot td { border-bottom: 1px solid var(--line-strong); }
.pp-photo { width: 24mm; height: 18mm; border: 1px solid var(--line); border-radius: var(--radius-xs); overflow: hidden; display: flex; align-items: center; justify-content: center; }
.pp-photo img { width: 100%; height: 100%; object-fit: contain; }
.pp-wrap { overflow-wrap: anywhere; }
.pp-signs { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8mm; margin-top: auto; padding-top: 12mm; break-inside: avoid; }
.pp-sign { border-top: 1px solid var(--line-control); padding-top: 2mm; margin-top: 14mm; }
@media (max-width: 640px) {
  .pp-sheet { padding: var(--space-6) var(--space-4); min-height: 0; gap: var(--space-5); }
  .pp-watermark { font-size: 64px; }
  .pp-scroll { overflow-x: auto; }
  .pp-scroll .pp-table { min-width: 640px; }
  .pp-signs { grid-template-columns: minmax(0, 1fr); gap: var(--space-6); }
}
@page { size: A4; margin: 12mm; }
@media print {
  .pp-desk { padding: 0; min-height: 0; }
  .pp-column { max-width: none; gap: 0; }
  .pp-screen { display: none !important; }
  .pp-sheet { border: 0; border-radius: 0; box-shadow: none; padding: 0; min-height: calc(297mm - 24mm); print-color-adjust: exact; -webkit-print-color-adjust: exact; }
  .pp-table thead { display: table-header-group; }
}
`;

interface Buyer {
  name: string;
  lines: string[];
}

const WATERMARK: Record<string, string> = { draft: "Draft", pending_approval: "Draft", cancelled: "Cancelled" };

/** The buyer block: the billing entity the order is placed as, or the company itself when it has none. */
function buyerOf(po: PoDetail, identity: Record<string, unknown> | undefined): Buyer | null {
  const entity = po.billing_entity_detail;
  if (entity) {
    return {
      name: entity.legal_name ?? entity.name,
      lines: [...entity.address_lines, ...(entity.gstin ? [`GSTIN ${entity.gstin}`] : [])],
    };
  }
  if (!identity) return null;
  const text = (value: unknown) => (typeof value === "string" && value.trim() ? value.trim() : null);
  const address = Array.isArray(identity.address_lines) ? identity.address_lines.filter((line): line is string => typeof line === "string") : [];
  const gstin = text(identity.gstin);
  return {
    name: text(identity.legal_name) ?? text(identity.display_name) ?? "",
    lines: [...address, ...(gstin ? [`GSTIN ${gstin}`] : [])],
  };
}

/** The purchase order on paper, laid out for A4: who buys (the billing entity), from whom, each line with its photo. */
export function PurchaseOrderPrint({ poId }: { poId: string }) {
  const order = useQuery({ queryKey: queryKeys.procurement.order(poId), queryFn: ({ signal }) => fetchPurchaseOrder(poId, signal) });
  const needsIdentity = order.data !== undefined && order.data.billing_entity_detail == null;
  const identity = useQuery({
    queryKey: queryKeys.org.setting("company_identity"),
    queryFn: ({ signal }) => fetchSetting("company_identity", signal),
    enabled: needsIdentity,
  });
  const back = asRoute(`/operations/purchasing/orders/${encodeURIComponent(poId)}`);
  return (
    <main id="main" className="pp-desk">
      <style>{PRINT_CSS}</style>
      <div className="pp-column">
        {order.isPending || (needsIdentity && identity.isPending) ? (
          <>
            <div className="pp-screen">
              <ButtonLink href={back} variant="ghost" iconLeft="arrowLeft">
                Back to the purchase order
              </ButtonLink>
            </div>
            <LoadingBlock lines={10} label="Loading the purchase order for print" />
          </>
        ) : order.isError ? (
          <>
            <ErrorBlock error={order.error} what="This purchase order" onRetry={() => void order.refetch()} />
            <div>
              <ButtonLink href={back} variant="secondary" iconLeft="arrowLeft">
                Back to the purchase order
              </ButtonLink>
            </div>
          </>
        ) : (
          <Sheet po={order.data} buyer={buyerOf(order.data, identity.data?.value as Record<string, unknown> | undefined)} back={back} />
        )}
      </div>
    </main>
  );
}

function PartyBlock({ title, name, lines }: { title: string; name: string; lines: readonly string[] }) {
  return (
    <section className="pp-block">
      <h2 className="t-overline text-ink-3">{title}</h2>
      <p className="t-h4 pp-wrap text-ink">{name}</p>
      {lines.map((line, index) => (
        <p key={`${index}-${line}`} className="t-body-sm pp-wrap text-ink-2">
          {line}
        </p>
      ))}
    </section>
  );
}

function Sheet({ po, buyer, back }: { po: PoDetail; buyer: Buyer | null; back: ReturnType<typeof asRoute> }) {
  const watermark = WATERMARK[po.status];
  const meta: { label: string; value: React.ReactNode }[] = [
    { label: "Order date", value: <DateText value={po.order_date} style="business" /> },
    { label: "Deliver to", value: `${po.warehouse.code} · ${po.warehouse.name}` },
    ...(po.vendor_reference ? [{ label: "Your reference", value: po.vendor_reference }] : []),
    { label: "Currency", value: po.currency },
  ];
  return (
    <>
      <div className="pp-screen flex min-w-0 flex-wrap items-center justify-between gap-3">
        <ButtonLink href={back} variant="ghost" iconLeft="arrowLeft">
          Back to the purchase order
        </ButtonLink>
        <Button iconLeft="printer" onPress={() => window.print()}>
          Print purchase order
        </Button>
      </div>
      {po.billing_entity_detail && !po.billing_entity_detail.configured ? (
        <Banner tone="amber" className="pp-screen" title="This billing entity is no longer set up.">
          Its name, GSTIN and address are missing from the print. Add it back under Settings, Company, Billing entities.
        </Banner>
      ) : buyer === null || !buyer.name ? (
        <Banner tone="amber" className="pp-screen" title="Your company details are not set up yet.">
          The buyer block is incomplete until they are filled in under Settings, Company.
        </Banner>
      ) : null}

      <article className="pp-sheet" aria-label={`Purchase order ${po.po_number}`}>
        {watermark ? (
          <p aria-hidden="true" className="pp-watermark">
            {watermark}
          </p>
        ) : null}

        <header className="flex flex-wrap items-start justify-between gap-x-8 gap-y-4">
          <div className="flex min-w-0 flex-col gap-1">
            <p className="t-h3 pp-wrap text-ink">{buyer?.name || po.billing_entity?.name || ""}</p>
            {(buyer?.lines ?? []).map((line, index) => (
              <p key={`${index}-${line}`} className="t-body-sm pp-wrap text-ink-2">
                {line}
              </p>
            ))}
          </div>
          <div className="flex min-w-0 flex-col items-start gap-1 sm:items-end sm:text-right">
            <h1 className="t-display-sm text-ink">Purchase order</h1>
            <p className="t-code lk-mono text-ink">{po.po_number}</p>
          </div>
        </header>

        <dl className="pp-rule grid grid-cols-2 gap-x-6 gap-y-3 pt-4 sm:grid-cols-4">
          {meta.map((item) => (
            <div key={item.label} className="flex min-w-0 flex-col gap-0.5">
              <dt className="t-overline text-ink-3">{item.label}</dt>
              <dd className="t-body-sm pp-wrap lk-tnum text-ink">{item.value}</dd>
            </div>
          ))}
        </dl>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <PartyBlock title="Vendor" name={po.vendor.display_name} lines={[po.vendor.party_number]} />
          <PartyBlock title="Bill to" name={buyer?.name || po.billing_entity?.name || ""} lines={buyer?.lines ?? []} />
        </div>

        <div className="pp-scroll">
          <table className="pp-table t-body-sm">
            <caption className="sr-only">Lines of purchase order {po.po_number}</caption>
            <thead>
              <tr className="t-overline text-ink-3">
                <th scope="col" className="pp-num">
                  No.
                </th>
                <th scope="col">Photo</th>
                <th scope="col">Item</th>
                <th scope="col">Expected</th>
                <th scope="col" className="pp-num">
                  Quantity
                </th>
                <th scope="col" className="pp-num">
                  Rate
                </th>
                <th scope="col" className="pp-num">
                  Amount
                </th>
              </tr>
            </thead>
            <tbody>
              {po.lines.map((line) => (
                <tr key={line.id} className="text-ink">
                  <td className="pp-num lk-tnum text-ink-3">{line.line_no}</td>
                  <td>
                    {line.photo ? (
                      <span className="pp-photo">
                        {/* eslint-disable-next-line @next/next/no-img-element -- the signed-in original from the API */}
                        <img src={line.photo.url} alt={line.product.name} />
                      </span>
                    ) : null}
                  </td>
                  <td className="pp-wrap">
                    <span className="flex flex-col gap-0.5">
                      <span className="t-label">{line.product.name}</span>
                      <span className="t-caption lk-mono text-ink-3">{line.product.product_key}</span>
                      {line.description ? <span className="t-body-sm whitespace-pre-line text-ink-2">{line.description}</span> : null}
                    </span>
                  </td>
                  <td className="whitespace-nowrap">
                    <DateText value={line.expected_date} style="business" />
                  </td>
                  <td className="pp-num">
                    <Qty value={{ value: line.quantity, uom: line.unit }} />
                  </td>
                  <td className="pp-num">
                    <UnitPrice amount={line.unit_price} currency={po.currency} />
                  </td>
                  <td className="pp-num">
                    <Money value={{ amount: line.line_amount, currency: po.currency }} />
                  </td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr>
                <th scope="row" colSpan={6} className="pp-num t-label text-ink">
                  Total
                </th>
                <td className="pp-num t-label text-ink">
                  <Money value={{ amount: po.total_amount, currency: po.currency }} />
                </td>
              </tr>
            </tfoot>
          </table>
        </div>

        {po.notes ? (
          <section className="flex flex-col gap-1">
            <h2 className="t-overline text-ink-3">Notes</h2>
            <p className="t-body-sm pp-wrap whitespace-pre-line text-ink">{po.notes}</p>
          </section>
        ) : null}

        <section className="pp-signs" aria-label="Signatures">
          {["Prepared by", "Approved by", "Accepted by the vendor"].map((label) => (
            <div key={label} className="pp-sign t-caption text-ink-3">
              {label}
            </div>
          ))}
        </section>
      </article>
    </>
  );
}
