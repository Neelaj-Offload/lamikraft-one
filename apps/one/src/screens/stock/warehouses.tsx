"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState, type FormEvent } from "react";
import type { Warehouse } from "@/features/inventory/api";
import { createIdempotencyKey } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { useSession } from "@/lib/session/context";
import { marketplaceKeys } from "~/data/marketplaces";
import { createWarehouse, updateWarehouse, useWarehouses, WAREHOUSE_MANAGE } from "~/data/stock";
import { Page, PageHeader } from "~/shell/page";
import { ErrorBlock } from "~/shell/states";
import { Badge, Banner, Button, Code, DataTable, EmptyState, GlassPanel, Modal, RadioGroup, Select, Switch, Textarea, TextField, toast, type Column } from "~/ui";
import { StockViews } from "./parts";
import {
  ADDRESS_MAX,
  CODE_MAX,
  countryName,
  createBody,
  emptyForm,
  formOf,
  MARKET_LABEL,
  NAME_MAX,
  normaliseCode,
  normaliseCountry,
  serverErrors,
  updateBody,
  validate,
  withMarket,
  type Market,
  type WarehouseErrors,
  type WarehouseForm,
} from "./warehouse-form";

/** Said on the page and in the Add dialog: what a new warehouse comes with. */
export const LOCATIONS_TEXT =
  "Each warehouse gets its own stock, sample, exhibition and online locations automatically, with a QC hold and a rejected area.";

const MARKET_OPTIONS = (Object.keys(MARKET_LABEL) as Market[]).map((m) => ({ value: m, label: MARKET_LABEL[m] }));

function useRefreshWarehouses() {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.inventory.warehouses() }),
      // the marketplace channels are created once the company has an active warehouse to ship from
      queryClient.invalidateQueries({ queryKey: marketplaceKeys.setup() }),
      queryClient.invalidateQueries({ queryKey: marketplaceKeys.channels() }),
    ]);
}

function CountryText({ code }: { code: string | null | undefined }) {
  if (!code) return <span className="text-ink-3">Not set</span>;
  const name = countryName(code);
  return (
    <span className="flex min-w-0 flex-col gap-0.5">
      <span className="lk-mono text-ink">{code}</span>
      {name ? <span className="t-caption truncate text-ink-3">{name}</span> : null}
    </span>
  );
}

/** The company's warehouses; those who may manage them add and edit them here. */
export function Warehouses() {
  const query = useWarehouses();
  const { permissionKeys, bootstrap } = useSession();
  const canManage = permissionKeys.has(WAREHOUSE_MANAGE);
  const branchName = new Map(bootstrap.branches.map((b) => [b.id, b.name]));
  const [adding, setAdding] = useState(0);
  const [editing, setEditing] = useState<Warehouse | null>(null);
  const rows = query.data ?? [];

  const columns: Column<Warehouse>[] = [
    {
      key: "warehouse",
      header: "Warehouse",
      primary: true,
      cell: (w) => {
        const branch = w.branch_id ? branchName.get(w.branch_id) : undefined;
        return (
          <span className="flex min-w-0 flex-col gap-0.5">
            <Code>{w.code}</Code>
            <span className="t-caption truncate text-ink-3">{branch ? `${w.name} · ${branch}` : w.name}</span>
          </span>
        );
      },
    },
    {
      key: "market",
      header: "Market",
      cell: (w) =>
        w.market ? (
          <Badge size="sm" tone={w.market === "export" ? "gold" : "neutral"} icon={w.market === "export" ? "globe" : undefined}>
            {MARKET_LABEL[w.market]}
          </Badge>
        ) : (
          <span className="text-ink-3">Not set</span>
        ),
    },
    { key: "country", header: "Country", cell: (w) => <CountryText code={w.country_code} /> },
    {
      key: "address",
      header: "Address",
      hideOnMobile: true,
      cell: (w) =>
        w.address ? (
          <span className="t-body-sm line-clamp-2 text-ink-2" title={w.address}>
            {w.address}
          </span>
        ) : (
          <span className="text-ink-3">No address</span>
        ),
    },
    {
      key: "active",
      header: "Status",
      cell: (w) =>
        w.is_active ? (
          <Badge size="sm" tone="leaf" dot>
            Active
          </Badge>
        ) : (
          <Badge size="sm">Inactive</Badge>
        ),
    },
    ...(canManage
      ? [
          {
            key: "edit",
            header: "Edit",
            mobileLabel: "Edit",
            cell: (w: Warehouse) =>
              w.capabilities.manage?.allowed === false ? null : (
                <Button variant="ghost" size="sm" iconLeft="edit" onPress={() => setEditing(w)}>
                  {`Edit ${w.code}`}
                </Button>
              ),
          } satisfies Column<Warehouse>,
        ]
      : []),
  ];

  return (
    <Page>
      <PageHeader
        eyebrow="Operations"
        title="Warehouses"
        lead={`Where stock is kept, in India and abroad. ${LOCATIONS_TEXT}`}
        actions={
          canManage ? (
            <Button iconLeft="plus" onPress={() => setAdding((n) => n + 1)}>
              Add warehouse
            </Button>
          ) : undefined
        }
      />
      <StockViews current="warehouses" />

      {query.isError ? (
        <ErrorBlock error={query.error} what="Warehouses" onRetry={() => void query.refetch()} />
      ) : (
        <GlassPanel padding="none" className="rise">
          <DataTable
            label="Warehouses"
            columns={columns}
            rows={rows}
            rowKey={(w) => w.id}
            loading={query.isPending}
            skeletonRows={4}
            empty={
              <EmptyState
                icon="warehouse"
                title="No warehouses yet"
                text={
                  canManage
                    ? `Add the first one. ${LOCATIONS_TEXT}`
                    : "Someone in management or operations adds warehouses; ask them to add the one you need."
                }
                actions={
                  canManage ? (
                    <Button variant="secondary" iconLeft="plus" onPress={() => setAdding((n) => n + 1)}>
                      Add warehouse
                    </Button>
                  ) : undefined
                }
              />
            }
          />
        </GlassPanel>
      )}

      {adding > 0 ? <AddWarehouseDialog key={adding} onClose={() => setAdding(0)} /> : null}
      {editing ? <EditWarehouseDialog key={editing.id} warehouse={editing} onClose={() => setEditing(null)} /> : null}
    </Page>
  );
}

/** Market, country and address: the part of the form both dialogs share. */
function PlaceFields({ form, errors, onChange }: { form: WarehouseForm; errors: WarehouseErrors; onChange: (next: WarehouseForm) => void }) {
  const name = countryName(form.country);
  return (
    <>
      <RadioGroup
        label="Market"
        orientation="horizontal"
        options={MARKET_OPTIONS}
        value={form.market}
        onChange={(value) => onChange(withMarket(form, value as Market))}
        help="Domestic stock is sold in India; export stock is held for buyers abroad."
        error={errors.market}
      />
      <TextField
        label="Country"
        optional
        value={form.country}
        onChange={(value) => onChange({ ...form, country: normaliseCountry(value) })}
        maxLength={2}
        autoComplete="off"
        help={name ?? "Two letters, for example IN, NL or US."}
        error={errors.country_code}
        className="sm:max-w-48"
      />
      <Textarea
        label="Address"
        optional
        value={form.address}
        onChange={(value) => onChange({ ...form, address: value })}
        maxLength={ADDRESS_MAX}
        error={errors.address}
      />
    </>
  );
}

function AddWarehouseDialog({ onClose }: { onClose: () => void }) {
  const formId = useId();
  const refresh = useRefreshWarehouses();
  const { bootstrap } = useSession();
  const branches = bootstrap.branches;
  const [form, setForm] = useState<WarehouseForm>(() => emptyForm(branches[0]?.id ?? null));
  const [errors, setErrors] = useState<WarehouseErrors>({});
  const [message, setMessage] = useState<string | null>(null);
  // one key per attempt: a retry after a failure is a new request
  const key = useRef(createIdempotencyKey());
  const save = useMutation({
    mutationFn: () => createWarehouse(createBody(form), key.current),
    onSuccess: async (warehouse) => {
      await refresh();
      toast.success(`${warehouse.code} added`, { description: "Its stock, sample, exhibition and online locations are ready." });
      onClose();
    },
    onError: (error) => {
      key.current = createIdempotencyKey();
      const outcome = serverErrors(error);
      setErrors(outcome.fields);
      setMessage(outcome.message);
    },
  });
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const found = validate(form, "create");
    setErrors(found);
    setMessage(null);
    if (Object.keys(found).length === 0) save.mutate();
  };
  return (
    <Modal
      isOpen
      onOpenChange={(open) => (open ? undefined : onClose())}
      title="Add a warehouse"
      description={LOCATIONS_TEXT}
      actions={
        <>
          <Button variant="ghost" onPress={onClose}>
            Cancel
          </Button>
          <Button type="submit" form={formId} loading={save.isPending}>
            Add warehouse
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={submit} noValidate className="flex flex-col gap-4">
        {message ? (
          <Banner tone="ember" title="Not added.">
            {message}
          </Banner>
        ) : null}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-[minmax(0,10rem)_minmax(0,1fr)]">
          <TextField
            label="Code"
            isRequired
            value={form.code}
            onChange={(value) => setForm({ ...form, code: normaliseCode(value) })}
            maxLength={CODE_MAX}
            autoComplete="off"
            autoFocus
            help="For example WH-NL. It cannot be changed later."
            error={errors.code}
          />
          <TextField
            label="Name"
            isRequired
            value={form.name}
            onChange={(value) => setForm({ ...form, name: value })}
            maxLength={NAME_MAX}
            help="As the team calls it, for example Rotterdam drop-ship."
            error={errors.name}
          />
        </div>
        {branches.length > 1 ? (
          <Select
            label="Branch"
            options={branches.map((b) => ({ value: b.id, label: b.name, description: b.code }))}
            value={form.branchId}
            onChange={(value) => setForm({ ...form, branchId: value })}
            help="People who see stock for one branch see the warehouses of that branch."
            error={errors.branch_id}
          />
        ) : null}
        <PlaceFields form={form} errors={errors} onChange={setForm} />
      </form>
    </Modal>
  );
}

function EditWarehouseDialog({ warehouse, onClose }: { warehouse: Warehouse; onClose: () => void }) {
  const formId = useId();
  const refresh = useRefreshWarehouses();
  const [form, setForm] = useState<WarehouseForm>(() => formOf(warehouse));
  const [errors, setErrors] = useState<WarehouseErrors>({});
  const [message, setMessage] = useState<string | null>(null);
  const body = updateBody(form, warehouse);
  const changed = Object.keys(body).length > 0;
  const save = useMutation({
    mutationFn: () => updateWarehouse(warehouse.id, body),
    onSuccess: async (saved) => {
      await refresh();
      toast.success(`${saved.code} saved`);
      onClose();
    },
    onError: (error) => {
      const outcome = serverErrors(error);
      setErrors(outcome.fields);
      setMessage(outcome.message);
    },
  });
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const found = validate(form, "edit");
    setErrors(found);
    setMessage(null);
    if (Object.keys(found).length === 0 && changed) save.mutate();
  };
  return (
    <Modal
      isOpen
      onOpenChange={(open) => (open ? undefined : onClose())}
      title={`Edit ${warehouse.code}`}
      description="The code stays as it is; everything else can change."
      actions={
        <>
          <Button variant="ghost" onPress={onClose}>
            Cancel
          </Button>
          <Button type="submit" form={formId} loading={save.isPending} isDisabled={!changed}>
            Save
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={submit} noValidate className="flex flex-col gap-4">
        {message ? (
          <Banner tone="ember" title="Not saved.">
            {message}
          </Banner>
        ) : null}
        <TextField
          label="Name"
          isRequired
          value={form.name}
          onChange={(value) => setForm({ ...form, name: value })}
          maxLength={NAME_MAX}
          error={errors.name}
        />
        <PlaceFields form={form} errors={errors} onChange={setForm} />
        <Switch
          label="Active"
          description={
            form.isActive
              ? "Offered for new stock documents, orders and marketplace shipping."
              : "Keeps its stock and history, but cannot be picked for new documents."
          }
          isSelected={form.isActive}
          onChange={(isActive) => setForm({ ...form, isActive })}
        />
        {errors.is_active ? (
          <p className="t-body-sm text-ember-text" role="alert">
            {errors.is_active}
          </p>
        ) : null}
      </form>
    </Modal>
  );
}
