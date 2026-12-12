"use client";

import { useRouter } from "next/navigation";
import { useId, useState, type FormEvent } from "react";
import { challanOrNull } from "@/features/challans/parse";
import type { ChallanDetail } from "@/features/challans/types";
import type { ChallanCommands } from "@/features/challans/use-challan-command";
import { problemDescription } from "@/features/sales/use-quote-command";
import { api, idempotencyHeaders, requestUntyped } from "@/lib/api/client";
import { createCommandKeys, commandSignature } from "@/lib/api/command-keys";
import { useSession } from "@/lib/session/context";
import { asRoute, bringBackBody, conversionLines } from "~/data/challans";
import { recordConversion } from "~/data/stock-stages";
import { Banner, Button, DecimalField, Modal, TextField, Textarea, toast, type MenuItem } from "~/ui";

/**
 * December 2026 scope (L3) on a challan record: bring exhibition stock back (a draft Return of everything still out),
 * and record job-work boards the vendor converted against a receipt. Shown only when the server allows them.
 */
export function useStockStageActions(challan: ChallanDetail, commands: ChallanCommands) {
  const router = useRouter();
  const { permissionKeys } = useSession();
  const [converting, setConverting] = useState(0);
  const [bringing, setBringing] = useState(false);
  const [commandKeys] = useState(() => createCommandKeys());
  const back = challan.purpose === "exhibition" && challan.status === "issued" ? bringBackBody(challan) : null;
  const canBringBack = back !== null && permissionKeys.has("challans.challan.create");
  const canConvert = challan.capabilities.convert?.allowed === true;

  const bringBack = async () => {
    if (!back || bringing) return;
    const signature = commandSignature("bring_back", challan.id, challan.version);
    const attempt = commandKeys.attempt(signature, () => back);
    setBringing(true);
    try {
      const raw = await requestUntyped<unknown>(api, "post", "/api/v1/challans/challans", { body: attempt.payload, headers: idempotencyHeaders(attempt.key) });
      commandKeys.settle(signature);
      const draft = challanOrNull(raw);
      toast.success(draft ? `Return ${draft.challan_number} drafted` : "Return drafted", { description: "Check the quantities, then issue it to move the stock back." });
      if (draft) router.push(asRoute(draft.path));
    } catch (error) {
      commandKeys.settle(signature, error);
      toast.error("The return was not drafted", { description: problemDescription(error) });
    } finally {
      setBringing(false);
    }
  };

  const menu: MenuItem[] = canConvert
    ? [
        {
          id: "convert",
          label: "Record converted boards",
          icon: "hammer",
          description: "What the vendor used for the job, against their receipt",
          onAction: () => setConverting((n) => n + 1),
        },
      ]
    : [];

  return {
    bringBack: canBringBack ? (
      <Button variant="secondary" iconLeft="undo" loading={bringing} isDisabled={Boolean(commands.offline)} onPress={() => void bringBack()}>
        Bring stock back
      </Button>
    ) : null,
    menu,
    dialogs: canConvert && converting > 0 ? <ConversionModal key={converting} challan={challan} commands={commands} onClose={() => setConverting(0)} /> : null,
  };
}

function ConversionModal({ challan, commands, onClose }: { challan: ChallanDetail; commands: ChallanCommands; onClose: () => void }) {
  const formId = useId();
  const out = challan.lines.filter((line) => line.outstanding_quantity !== "0" && /[1-9]/.test(line.outstanding_quantity));
  const [quantities, setQuantities] = useState<Record<string, string>>({});
  const [reference, setReference] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const busy = commands.pending === "convert";

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const lines = conversionLines(quantities);
    if (!reference.trim()) return setError("Give the receipt it is recorded against: the inward challan, GRN or the vendor's delivery note.");
    if (lines.length === 0) return setError("Enter how many the vendor converted on at least one line.");
    setError(null);
    const outcome = await commands.run(
      "convert",
      [JSON.stringify(lines), reference.trim()],
      async (key, current) =>
        challanOrNull(await recordConversion(challan.id, { expected_version: current.version, reference: reference.trim(), note: note.trim() || null, lines }, key)),
      { done: "Converted boards recorded", failed: "The conversion was not recorded", invalidation: "challans.challan_transition" },
    );
    if (outcome.ok) onClose();
    else setError(problemDescription(outcome.error) ?? "Check the quantities: no more than is still with the vendor.");
  };

  return (
    <Modal
      isOpen
      onOpenChange={(open) => (open || busy ? undefined : onClose())}
      title="Record converted boards"
      description={`Boards ${challan.destination_party} used for the job. They leave the vendor's stock as consumed and no longer count as still out.`}
      actions={
        <>
          <Button variant="ghost" onPress={onClose} isDisabled={busy}>
            Cancel
          </Button>
          <Button type="submit" form={formId} loading={busy}>
            Record conversion
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={(event) => void submit(event)} noValidate className="flex flex-col gap-4">
        {error ? (
          <Banner tone="ember" title="Not recorded.">
            {error}
          </Banner>
        ) : null}
        <TextField label="Receipt" isRequired value={reference} onChange={setReference} maxLength={120} placeholder="GRN, inward challan or delivery note number" />
        {out.map((line) => (
          <DecimalField
            key={line.id}
            label={`Line ${line.line_no}: ${line.item_name}`}
            optional
            value={quantities[line.id] ?? ""}
            onChange={(value) => setQuantities((q) => ({ ...q, [line.id]: value }))}
            suffix={line.unit}
            help={`${line.outstanding_quantity} ${line.unit} still with the vendor`}
          />
        ))}
        <Textarea label="Note" optional rows={2} maxLength={500} value={note} onChange={setNote} />
      </form>
    </Modal>
  );
}
