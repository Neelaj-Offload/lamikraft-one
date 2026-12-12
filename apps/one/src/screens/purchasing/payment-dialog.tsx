"use client";

import type { QueryKey } from "@tanstack/react-query";
import { useState } from "react";
import { useCommand } from "@/features/inventory/use-command";
import { isPositiveDecimalStr } from "@/lib/format/decimal";
import { PAYMENT_MODES, recordPayment, type PaymentMode } from "~/data/purchasing";
import { Banner, Button, DatePicker, DecimalField, Modal, Money, Select, Textarea, TextField } from "~/ui";
import { FAILED } from "./labels";

export const PAYMENT_MODE_LABEL: Record<PaymentMode, string> = {
  bank_transfer: "Bank transfer",
  cheque: "Cheque",
  upi: "UPI",
  cash: "Cash",
  other: "Other",
};

/** What a payment is for: a vendor bill handed to finance, or a purchase order paid in advance. */
export interface PaymentTarget {
  kind: "bill" | "order";
  id: string;
  /** the bill number or the PO number */
  number: string;
  vendorId: string;
  vendorName: string;
  currency: string;
  /** still owed on the bill (bills only); the amount starts there */
  outstanding?: string;
}

/**
 * Records one payment against one bill or one order. The server checks the rest: the bill is handed off, the amount
 * is not more than is owed (or than the order's total for an advance), the date is not in the future.
 */
export function RecordPaymentDialog({ target, refreshKey, onClose }: { target: PaymentTarget; refreshKey: QueryKey; onClose: () => void }) {
  const { run, pending, offline } = useCommand<null>(refreshKey);
  const [amount, setAmount] = useState(target.outstanding ?? "");
  const [mode, setMode] = useState<PaymentMode>("bank_transfer");
  const [date, setDate] = useState<string | null>(null);
  const [reference, setReference] = useState("");
  const [note, setNote] = useState("");
  const [checked, setChecked] = useState(false);
  const busy = pending === "pay";
  const advance = target.kind === "order";
  const close = () => {
    if (!busy) onClose();
  };
  const submit = async () => {
    setChecked(true);
    if (!isPositiveDecimalStr(amount)) return;
    const paid = await run(
      "pay",
      (key) =>
        recordPayment(
          {
            vendorPartyId: target.vendorId,
            amount,
            mode,
            paymentDate: date,
            reference,
            note,
            target: advance ? { kind: "order", id: target.id } : { kind: "bill", id: target.id },
          },
          key,
        ),
      { done: advance ? "Advance recorded" : "Payment recorded", failed: FAILED },
    );
    if (paid) onClose();
  };

  return (
    <Modal
      isOpen
      onOpenChange={(open) => (open ? undefined : close())}
      title={advance ? `Record an advance on ${target.number}` : `Record a payment on bill ${target.number}`}
      description={
        advance
          ? `Money paid to ${target.vendorName} before the bill arrives. It is kept against this order.`
          : `Money paid to ${target.vendorName} against this bill. Part payments are fine; the rest stays owed.`
      }
      actions={
        <>
          <Button variant="ghost" onPress={close} isDisabled={busy}>
            Cancel
          </Button>
          <Button loading={busy} isDisabled={Boolean(offline)} onPress={() => void submit()}>
            {advance ? "Record advance" : "Record payment"}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-5">
        {offline ? (
          <Banner tone="amber" title="You are offline.">
            The payment can be recorded once the connection is back.
          </Banner>
        ) : null}
        {target.outstanding ? (
          <p className="t-body-sm text-ink-2">
            Still owed on this bill: <Money value={{ amount: target.outstanding, currency: target.currency }} className="t-label text-ink" />
          </p>
        ) : null}
        <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
          <DecimalField
            label="Amount paid"
            prefix={target.currency}
            value={amount}
            onChange={setAmount}
            maxFractionDigits={2}
            isRequired
            error={checked && !isPositiveDecimalStr(amount) ? "Enter the amount that was paid." : undefined}
          />
          <Select label="Paid by" options={PAYMENT_MODES.map((value) => ({ value, label: PAYMENT_MODE_LABEL[value] }))} value={mode} onChange={(value) => setMode(value as PaymentMode)} isRequired />
          <DatePicker label="Paid on" optional value={date} onChange={setDate} help="Leave empty for today. It cannot be a future day." />
          <TextField label="Reference" optional value={reference} onChange={setReference} maxLength={120} help="UTR, cheque number or transaction id." />
        </div>
        <Textarea label="Note" optional value={note} onChange={setNote} rows={2} maxLength={1000} />
      </div>
    </Modal>
  );
}
