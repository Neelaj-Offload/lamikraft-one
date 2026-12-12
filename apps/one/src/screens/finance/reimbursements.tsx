"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { Route } from "next";
import { useState } from "react";
import { ProblemError } from "@/lib/api/errors";
import { useNow, useSession, useZone } from "@/lib/session/context";
import {
  CLAIM_PAGE_SIZE,
  claimStatus,
  createClaim,
  expenseKeys,
  storeReceipt,
  transitionClaim,
  useClaimOptions,
  useClaims,
  type Claim,
  type ClaimAction,
  type ClaimStatus,
} from "~/data/expenses";
import { Page, PageHeader } from "~/shell/page";
import { ErrorBlock } from "~/shell/states";
import {
  Badge,
  Banner,
  Button,
  ConfirmDialog,
  DataTable,
  DateText,
  DatePicker,
  DecimalField,
  EmptyState,
  ExternalLink,
  FileField,
  GlassPanel,
  Modal,
  Money,
  PageSummary,
  Pagination,
  ReasonDialog,
  Select,
  TableFooter,
  Tabs,
  Textarea,
  TextField,
  toast,
  type Column,
} from "~/ui";

export type ReimbursementView = "mine" | "approve" | "pay";

const APPROVE = "expenses.claim.approve";
const PAY = "expenses.claim.execute";
const CREATE = "expenses.claim.create";

const VIEWS: Record<ReimbursementView, { label: string; mine: boolean; status: ClaimStatus | null }> = {
  mine: { label: "My claims", mine: true, status: null },
  approve: { label: "To approve", mine: false, status: "submitted" },
  pay: { label: "To pay", mine: false, status: "approved" },
};

const crumbs = [{ label: "Finance", href: "/finance" as Route }];

/** What the server's 422 codes mean to the person filling in the form. */
const FIELD_WORDS: Record<string, string> = {
  unknown_category: "Choose one of the categories.",
  in_future: "The date cannot be later than today.",
  must_be_positive: "Enter an amount above zero.",
  at_most_2_decimals: "Use at most two decimal places.",
  file_not_found: "The receipt did not upload. Choose it again.",
  receipt_must_be_image_or_pdf: "Attach a photo or a PDF of the receipt.",
  required: "This is required.",
};

function problemText(error: unknown): string {
  if (error instanceof ProblemError) {
    if (error.code === "version_conflict") return "Someone changed this claim a moment ago. The list has been refreshed: try again.";
    if (error.code === "invalid_transition") return "This claim has already moved on. The list has been refreshed.";
    return error.detail ?? error.title;
  }
  return "The connection dropped. Try again.";
}

function fieldErrors(error: unknown): Record<string, string> {
  if (!(error instanceof ProblemError) || error.status !== 422) return {};
  const raw = (error.problem as { errors?: { loc?: (string | number)[]; code?: string }[] }).errors ?? [];
  const out: Record<string, string> = {};
  for (const item of raw) {
    const field = String(item.loc?.[item.loc.length - 1] ?? "");
    if (field && item.code) out[field] = FIELD_WORDS[item.code] ?? "Check this value.";
  }
  return out;
}

/** Today as `YYYY-MM-DD` in the reader's time zone. */
function todayIn(timeZone: string, now: Date): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).format(now);
}

export function Reimbursements({ view, page }: { view: string | null; page: number }) {
  const { permissionKeys } = useSession();
  const canApprove = permissionKeys.has(APPROVE);
  const canPay = permissionKeys.has(PAY);
  const canCreate = permissionKeys.has(CREATE);
  const allowed: ReimbursementView[] = ["mine", ...(canApprove ? (["approve"] as const) : []), ...(canPay ? (["pay"] as const) : [])];
  const current: ReimbursementView = allowed.includes(view as ReimbursementView) ? (view as ReimbursementView) : "mine";
  const [creating, setCreating] = useState(0);

  return (
    <Page>
      <PageHeader
        breadcrumb={crumbs}
        title="Reimbursements"
        lead={
          current === "mine"
            ? "Money you spent for the company: file it with the receipt and follow it to payment."
            : current === "approve"
              ? "Claims waiting for a decision. You never approve your own."
              : "Approved claims waiting to be paid back."
        }
        actions={
          canCreate ? (
            <Button iconLeft="plus" onPress={() => setCreating((n) => n + 1)}>
              New claim
            </Button>
          ) : null
        }
      />
      {allowed.length > 1 ? (
        <Tabs
          label="Reimbursement lists"
          selectedKey={current}
          tabs={allowed.map((id) => ({ id, label: VIEWS[id].label, href: (id === "mine" ? "/finance/reimbursements" : `/finance/reimbursements?view=${id}`) as Route }))}
        />
      ) : null}
      <ClaimList key={`${current}:${page}`} view={current} page={page} onCreate={canCreate ? () => setCreating((n) => n + 1) : undefined} />
      {creating > 0 ? <NewClaimDialog key={creating} onClose={() => setCreating(0)} /> : null}
    </Page>
  );
}

type Pending = { claim: Claim; action: ClaimAction } | null;

function ClaimList({ view, page, onCreate }: { view: ReimbursementView; page: number; onCreate?: () => void }) {
  const config = VIEWS[view];
  const offset = (Math.max(1, page) - 1) * CLAIM_PAGE_SIZE;
  const query = useClaims({ mine: config.mine, status: config.status, offset });
  const queryClient = useQueryClient();
  const [pending, setPending] = useState<Pending>(null);
  const [payReference, setPayReference] = useState("");

  const act = useMutation({
    mutationFn: ({ claim, action, extra }: { claim: Claim; action: ClaimAction; extra?: { reason?: string; payment_reference?: string } }) =>
      transitionClaim(claim, action, extra),
    onSuccess: async (claim, { action }) => {
      await queryClient.invalidateQueries({ queryKey: expenseKeys.all() });
      const words: Record<ClaimAction, string> = { submit: "Claim submitted", approve: "Claim approved", reject: "Claim rejected", pay: "Marked as paid" };
      toast.success(words[action], { description: `${claim.claim_number} · ${claim.claimant.display_name ?? ""}`.trim() });
    },
    onError: async (error) => {
      await queryClient.invalidateQueries({ queryKey: expenseKeys.all() });
      toast.error("Nothing changed", { description: problemText(error) });
    },
  });
  const run = (claim: Claim, action: ClaimAction, extra?: { reason?: string; payment_reference?: string }) =>
    act.mutateAsync({ claim, action, extra }).then(() => undefined);
  const can = (claim: Claim, action: ClaimAction) => claim.allowed_transitions.some((t) => t.action === action);

  const claimCell: Column<Claim> = {
    key: "claim",
    header: "Claim",
    primary: true,
    cell: (c) => (
      <span className="flex min-w-0 flex-col gap-0.5">
        <span className="t-label truncate text-ink" title={c.description}>
          {c.description}
        </span>
        <span className="t-caption text-ink-3">
          <span className="lk-mono">{c.claim_number}</span> · {c.category_label} · <DateText value={c.expense_date} style="business" />
        </span>
      </span>
    ),
  };
  const claimantCell: Column<Claim> = {
    key: "claimant",
    header: "Claimant",
    cell: (c) => <span className="text-ink">{c.claimant.display_name ?? "A colleague"}</span>,
  };
  const amountCell: Column<Claim> = { key: "amount", header: "Amount", numeric: true, cell: (c) => <Money value={c.amount} /> };
  const receiptCell: Column<Claim> = {
    key: "receipt",
    header: "Receipt",
    hideOnMobile: true,
    cell: (c) =>
      c.receipt ? (
        <ExternalLink href={c.receipt.url}>{c.receipt.content_type === "application/pdf" ? "Open PDF" : "View photo"}</ExternalLink>
      ) : (
        <span className="text-ink-3">None attached</span>
      ),
  };
  const statusCell: Column<Claim> = {
    key: "status",
    header: "Status",
    cell: (c) => {
      const s = claimStatus(c.status);
      return (
        <span className="flex flex-col items-start gap-1">
          <Badge tone={s.tone} dot>
            {s.label}
          </Badge>
          {c.status === "rejected" && c.rejection_reason ? <span className="t-caption text-ink-3">{c.rejection_reason}</span> : null}
          {c.status === "paid" && c.paid_on ? (
            <span className="t-caption text-ink-3">
              Paid <DateText value={c.paid_on} style="business" />
              {c.payment_reference ? ` · ${c.payment_reference}` : ""}
            </span>
          ) : null}
        </span>
      );
    },
  };
  const actionsCell: Column<Claim> = {
    key: "actions",
    header: "Action",
    mobileLabel: "Action",
    cell: (c) => {
      if (view === "mine") {
        return can(c, "submit") ? (
          <Button size="sm" variant="secondary" onPress={() => setPending({ claim: c, action: "submit" })}>
            Submit
          </Button>
        ) : null;
      }
      if (view === "approve") {
        if (!can(c, "approve")) return <span className="t-caption text-ink-3">Your own claim: someone else decides</span>;
        return (
          <span className="flex flex-wrap gap-2">
            <Button size="sm" onPress={() => setPending({ claim: c, action: "approve" })}>
              Approve
            </Button>
            <Button size="sm" variant="secondary" onPress={() => setPending({ claim: c, action: "reject" })}>
              Reject
            </Button>
          </span>
        );
      }
      return can(c, "pay") ? (
        <Button
          size="sm"
          onPress={() => {
            setPayReference("");
            setPending({ claim: c, action: "pay" });
          }}
        >
          Mark paid
        </Button>
      ) : null;
    },
  };

  const columns: Column<Claim>[] =
    view === "mine"
      ? [claimCell, amountCell, statusCell, receiptCell, actionsCell]
      : view === "approve"
        ? [claimCell, claimantCell, amountCell, receiptCell, actionsCell]
        : [
            claimCell,
            claimantCell,
            amountCell,
            { key: "approved", header: "Approved by", hideOnMobile: true, cell: (c) => <span className="text-ink-2">{c.approved_by?.display_name ?? "—"}</span> },
            actionsCell,
          ];

  if (query.isError) return <ErrorBlock error={query.error} what="The claims" onRetry={() => void query.refetch()} />;
  const data = query.data;
  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / CLAIM_PAGE_SIZE));
  const base = view === "mine" ? "/finance/reimbursements?" : `/finance/reimbursements?view=${view}&`;
  const p = pending;

  return (
    <>
      <GlassPanel padding="none">
        <DataTable
          label={VIEWS[view].label}
          columns={columns}
          rows={data?.items ?? []}
          rowKey={(c) => c.id}
          loading={query.isPending}
          empty={
            view === "mine" ? (
              <EmptyState
                icon="receipt"
                title="No claims yet"
                text="Paid for a taxi, a courier or a meal for work? Claim it back with a photo of the receipt."
                actions={onCreate ? <Button iconLeft="plus" onPress={onCreate}>New claim</Button> : undefined}
                compact
              />
            ) : (
              <EmptyState
                icon="checkCircle"
                title={view === "approve" ? "Nothing waiting for approval" : "Nothing waiting to be paid"}
                text={view === "approve" ? "Submitted claims land here, and in your Inbox." : "Approved claims land here until someone marks them paid."}
                compact
              />
            )
          }
          footer={
            total > 0 ? (
              <TableFooter
                left={<PageSummary from={offset + 1} to={Math.min(offset + CLAIM_PAGE_SIZE, total)} total={total} noun="claims" />}
                right={pages > 1 ? <Pagination page={Math.max(1, page)} pages={pages} hrefFor={(n) => `${base}page=${n}` as Route} label="Claim pages" /> : null}
              />
            ) : undefined
          }
        />
      </GlassPanel>

      <ConfirmDialog
        isOpen={p?.action === "submit" || p?.action === "approve"}
        onOpenChange={(open) => (open ? undefined : setPending(null))}
        title={p?.action === "approve" ? `Approve ${p.claim.claim_number}?` : `Submit ${p?.claim.claim_number ?? "this claim"}?`}
        description={
          p ? (
            <>
              <Money value={p.claim.amount} /> for {p.claim.category_label.toLowerCase()}
              {p.action === "approve" ? ` to ${p.claim.claimant.display_name ?? "a colleague"}` : ""}.{" "}
              {p.action === "approve" ? "It then waits to be paid." : "An approver sees it in their Inbox; you can no longer change it."}
            </>
          ) : undefined
        }
        confirmLabel={p?.action === "approve" ? "Approve claim" : "Submit claim"}
        onConfirm={() => (p ? run(p.claim, p.action) : undefined)}
      />
      <ReasonDialog
        isOpen={p?.action === "reject"}
        onOpenChange={(open) => (open ? undefined : setPending(null))}
        title={`Reject ${p?.claim.claim_number ?? "this claim"}?`}
        description="The claimant sees your reason. A rejected claim cannot be resubmitted; they can file a new one."
        reasonLabel="Reason"
        reasonHelp="Say what was wrong, for example a missing receipt or a personal expense."
        confirmLabel="Reject claim"
        tone="danger"
        onConfirm={(reason) => (p ? run(p.claim, "reject", { reason }) : undefined)}
      />
      <Modal
        isOpen={p?.action === "pay"}
        onOpenChange={(open) => (open ? undefined : setPending(null))}
        title={`Mark ${p?.claim.claim_number ?? "this claim"} paid?`}
        description={
          p ? (
            <>
              Record that <Money value={p.claim.amount} /> went back to {p.claim.claimant.display_name ?? "the claimant"}. This cannot be undone.
            </>
          ) : undefined
        }
        size="sm"
        actions={
          <>
            <Button variant="ghost" onPress={() => setPending(null)}>
              Cancel
            </Button>
            <Button
              loading={act.isPending}
              onPress={() => {
                if (!p) return;
                const reference = payReference.trim();
                void run(p.claim, "pay", reference ? { payment_reference: reference } : {})
                  .then(() => setPending(null))
                  .catch(() => undefined);
              }}
            >
              Mark paid
            </Button>
          </>
        }
      >
        <TextField label="Payment reference" optional value={payReference} onChange={setPayReference} maxLength={120} help="A UPI, bank or cash voucher reference." />
      </Modal>
    </>
  );
}

function NewClaimDialog({ onClose }: { onClose: () => void }) {
  const { timeZone } = useZone();
  const now = useNow() ?? new Date();
  const today = todayIn(timeZone, now);
  const options = useClaimOptions();
  const queryClient = useQueryClient();
  const [date, setDate] = useState<string | null>(today);
  const [category, setCategory] = useState<string | null>(null);
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState<string | null>(null);
  const [description, setDescription] = useState("");
  const [receipt, setReceipt] = useState<File | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [failure, setFailure] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: async (submit: boolean) => {
      const receiptId = receipt ? await storeReceipt(receipt) : null;
      return createClaim({
        expense_date: date ?? today,
        category: category ?? "",
        amount,
        currency: currency ?? options.data?.default_currency ?? "INR",
        description: description.trim(),
        receipt_file_id: receiptId,
        submit,
      });
    },
    onSuccess: async (claim, submit) => {
      await queryClient.invalidateQueries({ queryKey: expenseKeys.all() });
      toast.success(submit ? "Claim submitted" : "Draft saved", {
        description: submit ? `${claim.claim_number} is with an approver now.` : `${claim.claim_number} waits in your claims until you submit it.`,
      });
      onClose();
    },
    onError: (error) => {
      const byField = fieldErrors(error);
      setErrors(byField);
      setFailure(Object.keys(byField).length ? null : problemText(error));
    },
  });

  const submit = (send: boolean) => {
    const local: Record<string, string> = {};
    if (!date) local.expense_date = "Choose the day you spent the money.";
    if (!category) local.category = "Choose a category.";
    if (!amount || !/[1-9]/.test(amount)) local.amount = "Enter an amount above zero.";
    if (!description.trim()) local.description = "Say what it was for.";
    setErrors(local);
    setFailure(null);
    if (Object.keys(local).length === 0) save.mutate(send);
  };

  const opts = options.data;
  const cur = currency ?? opts?.default_currency ?? "INR";
  return (
    <Modal
      isOpen
      onOpenChange={(open) => (open ? undefined : onClose())}
      title="New claim"
      description="What you spent, when and on what. A photo of the receipt speeds up approval."
      size="md"
      actions={
        <>
          <Button variant="ghost" onPress={onClose}>
            Cancel
          </Button>
          <Button variant="secondary" isDisabled={!opts} loading={save.isPending && save.variables === false} onPress={() => submit(false)}>
            Save draft
          </Button>
          <Button isDisabled={!opts} loading={save.isPending && save.variables === true} onPress={() => submit(true)}>
            Submit claim
          </Button>
        </>
      }
    >
      {options.isError ? <ErrorBlock error={options.error} what="The claim categories" onRetry={() => void options.refetch()} /> : null}
      {failure ? <Banner tone="ember" title="The claim was not saved">{failure}</Banner> : null}
      <div className="grid gap-4 md:grid-cols-2">
        <DatePicker label="Date" value={date} onChange={setDate} maxValue={today} isRequired error={errors.expense_date} />
        <Select
          label="Category"
          options={(opts?.categories ?? []).map((c) => ({ value: c.code, label: c.label }))}
          value={category}
          onChange={setCategory}
          placeholder="Choose"
          isRequired
          error={errors.category}
        />
        <DecimalField label="Amount" value={amount} onChange={setAmount} maxFractionDigits={2} prefix={cur} isRequired error={errors.amount} />
        <Select
          label="Currency"
          options={(opts?.currencies ?? [cur]).map((c) => ({ value: c, label: c }))}
          value={cur}
          onChange={setCurrency}
          error={errors.currency}
        />
        <Textarea
          className="md:col-span-2"
          label="What it was for"
          value={description}
          onChange={setDescription}
          maxLength={500}
          rows={2}
          placeholder="Taxi to the customer's showroom and back"
          isRequired
          error={errors.description}
        />
        <FileField
          className="md:col-span-2"
          label="Receipt"
          optional
          accept={["image/*", "application/pdf"]}
          maxBytes={15 * 1024 * 1024}
          onSelect={(files) => setReceipt(files[0] ?? null)}
          help="A photo or a PDF, up to 15 MB."
          error={errors.receipt_file_id}
        />
      </div>
    </Modal>
  );
}
