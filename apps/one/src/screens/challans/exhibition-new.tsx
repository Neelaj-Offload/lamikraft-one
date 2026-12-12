"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { fieldErrorsFrom } from "@/features/challans/form-model";
import { challanOrNull } from "@/features/challans/parse";
import { problemDescription } from "@/features/sales/use-quote-command";
import { api, idempotencyHeaders, requestUntyped } from "@/lib/api/client";
import { commandSignature, createCommandKeys } from "@/lib/api/command-keys";
import { queryKeys } from "@/lib/api/query-keys";
import { useOnline } from "@/lib/hooks";
import { useSession } from "@/lib/session/context";
import { asRoute, CHALLANS_HOME, EMPTY_EXHIBITION, exhibitionBody, exhibitionProblems, type ExhibitionForm } from "~/data/challans";
import { useWarehouses } from "~/data/stock";
import { Page, PageHeader } from "~/shell/page";
import { NotPermitted } from "~/shell/states";
import { Banner, Button, ButtonLink, DatePicker, FormActions, FormSection, Select, Textarea, TextField, toast } from "~/ui";
import { viewHref } from "./views";

const CRUMBS = [{ label: "Operations", href: "/operations" }, { label: "Challans", href: CHALLANS_HOME }, { label: "Exhibition" }] as const;

/**
 * Send stock to an exhibition: a returnable transfer into a warehouse's exhibition stock, named after the show and
 * due back when it ends. The draft opens on its lines; issuing it moves the goods, a return brings them back.
 */
export function ExhibitionNew() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const online = useOnline();
  const { permissionKeys } = useSession();
  const warehouses = useWarehouses();
  const [form, setForm] = useState<ExhibitionForm>(EMPTY_EXHIBITION);
  const [submitted, setSubmitted] = useState(false);
  const [pending, setPending] = useState(false);
  const [serverErrors, setServerErrors] = useState<Record<string, string>>({});
  const [failure, setFailure] = useState<string | null>(null);
  const [commandKeys] = useState(() => createCommandKeys());

  if (!permissionKeys.has("challans.challan.create")) {
    return (
      <Page width="narrow">
        <PageHeader breadcrumb={CRUMBS} title="Send stock to an exhibition" />
        <NotPermitted what="Creating challans" />
      </Page>
    );
  }

  const options = (warehouses.data ?? []).map((w) => ({ value: w.id, label: w.name, description: w.code }));
  const target = form.warehouse_id ?? (options.length === 1 ? options[0]!.value : null);
  const current: ExhibitionForm = { ...form, warehouse_id: target };
  const problems = exhibitionProblems(current);
  const errors: Record<string, string> = { ...serverErrors, ...(submitted ? (problems as Record<string, string>) : {}) };
  const set = <K extends keyof ExhibitionForm>(key: K, value: ExhibitionForm[K]) => {
    setForm((f) => ({ ...f, [key]: value }));
    if (Object.keys(serverErrors).length > 0) setServerErrors({});
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitted(true);
    if (Object.keys(problems).length > 0 || pending || !online) return;
    const body = exhibitionBody(current);
    const signature = commandSignature("create_exhibition_challan", JSON.stringify(body));
    const attempt = commandKeys.attempt(signature, () => body);
    setPending(true);
    setServerErrors({});
    setFailure(null);
    try {
      const raw = await requestUntyped<unknown>(api, "post", "/api/v1/challans/challans", { body: attempt.payload, headers: idempotencyHeaders(attempt.key) });
      commandKeys.settle(signature);
      const challan = challanOrNull(raw);
      await queryClient.invalidateQueries({ queryKey: ["challans", "list"] });
      await queryClient.invalidateQueries({ queryKey: ["challans", "summary"] });
      if (challan) {
        queryClient.setQueryData(queryKeys.challans.challan(challan.id), challan);
        toast.success(`Draft ${challan.challan_number} created`, { description: "Add the pieces going to the exhibition next." });
        router.push(asRoute(viewHref(challan.path, "lines")));
      } else {
        router.push(asRoute(CHALLANS_HOME));
      }
    } catch (error) {
      commandKeys.settle(signature, error);
      const fields = fieldErrorsFrom(error);
      setServerErrors(fields);
      setFailure(Object.keys(fields).length > 0 ? null : (problemDescription(error) ?? "The connection dropped before the server answered. Check your network and try again."));
    } finally {
      setPending(false);
    }
  };

  return (
    <Page width="narrow">
      <PageHeader
        breadcrumb={CRUMBS}
        title="Send stock to an exhibition"
        lead="The pieces move into the warehouse's exhibition stock, so they are never sold by mistake, and come back on a return when the show ends."
      />
      {!online ? (
        <Banner tone="amber" title="You are offline.">
          The draft can be created once the connection is back.
        </Banner>
      ) : null}
      {failure ? (
        <Banner tone="ember" title="The draft was not created.">
          {failure}
        </Banner>
      ) : null}
      {submitted && Object.keys(errors).length > 0 && !failure ? (
        <Banner tone="ember" title="The draft was not created.">
          Check the fields marked below, then create it again.
        </Banner>
      ) : null}

      <form onSubmit={(event) => void submit(event)} className="stack" noValidate>
        <FormSection title="The exhibition" description="Its name is printed on the challan. The goods are due back the day it ends.">
          <TextField
            className="col-span-full"
            label="Exhibition"
            isRequired
            value={form.exhibition_name}
            onChange={(value) => set("exhibition_name", value)}
            maxLength={200}
            placeholder="India Design Week, Mumbai"
            error={errors.exhibition_name || undefined}
          />
          <DatePicker label="Opens" optional value={form.starts_on} onChange={(value) => set("starts_on", value)} error={errors.exhibition_starts_on || errors.starts_on || undefined} />
          <DatePicker
            label="Closes"
            optional
            value={form.ends_on}
            onChange={(value) => set("ends_on", value)}
            help="The goods are expected back by then."
            error={errors.exhibition_ends_on || errors.ends_on || undefined}
          />
        </FormSection>
        <FormSection title="Where the stock sits" description="Exhibition stock is kept apart from what you can sell, in the warehouse you choose.">
          <Select
            label="Exhibition stock of"
            isRequired
            placeholder="Choose a warehouse"
            options={options}
            value={target}
            onChange={(value) => set("warehouse_id", value)}
            error={errors.warehouse_id || errors.destination_warehouse_id || undefined}
          />
          {options.length > 1 ? (
            <Select
              label="Taken from"
              optional
              placeholder="The default warehouse"
              options={options}
              value={form.source_warehouse_id}
              onChange={(value) => set("source_warehouse_id", value)}
              error={errors.source_warehouse_id || undefined}
            />
          ) : null}
          <TextField label="Reference number" optional value={form.reference_no} onChange={(value) => set("reference_no", value)} maxLength={120} error={errors.reference_no || undefined} />
          <Textarea className="col-span-full" label="Remarks" optional rows={3} value={form.remarks} onChange={(value) => set("remarks", value)} help="Printed on the challan." error={errors.remarks || undefined} />
        </FormSection>
        <FormActions note="Nothing moves until you issue the challan.">
          <ButtonLink href={CHALLANS_HOME} variant="ghost">
            Cancel
          </ButtonLink>
          <Button type="submit" loading={pending} isDisabled={!online}>
            Create draft
          </Button>
        </FormActions>
      </form>
    </Page>
  );
}
