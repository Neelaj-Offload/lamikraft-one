"use client";

import type { Route } from "next";
import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { fetchProduct, fieldErrors, putSection } from "@/features/catalogue/api";
import { prefixed, sectionBody, SPEC_FIELDS, type FormValues } from "@/features/catalogue/form-model";
import { ProblemError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query-keys";
import { useSession } from "@/lib/session/context";
import { attachImage, storeImage, useCategories } from "~/data/products";
import { buildVariants, type DesignInput, type VariantBuildResult } from "~/data/stock-categories";
import { Page, PageHeader } from "~/shell/page";
import { NotPermitted } from "~/shell/states";
import { Badge, Banner, Button, ButtonLink, DataTable, FileField, FormActions, FormSection, GlassPanel, Select, TextField, toast, type Column } from "~/ui";
import {
  applyDesignExtras,
  emptyExtrasState,
  hasExtras,
  outcomeComplete,
  type DesignExtras,
  type ExtrasApi,
  type ExtrasState,
  type VariantOutcome,
  type VariantTarget,
} from "./design-extras";
import { GroupFields, saveProblemText } from "./product-editor";
import { uploadProblem } from "./product-media";

interface DecorRow {
  decor_no: string;
  decor_name: string;
}
interface SizeRow {
  code: string;
  label: string;
  length_mm: string;
  width_mm: string;
}

const EMPTY_DECOR: DecorRow = { decor_no: "", decor_name: "" };
const EMPTY_SIZE: SizeRow = { code: "", label: "", length_mm: "", width_mm: "" };
const STARTER_SIZES: SizeRow[] = [
  { code: "S", label: "Small", length_mm: "", width_mm: "" },
  { code: "M", label: "Medium", length_mm: "", width_mm: "" },
  { code: "L", label: "Large", length_mm: "", width_mm: "" },
];

/** CB07 + 892 + M → CB07-892-M (the same rule as the server's variant_key). */
export function variantKey(design: string, decor: string, size: string): string {
  return `${design}-${decor}-${size}`.toUpperCase().replace(/-{2,}/g, "-");
}

type Row = VariantBuildResult["rows"][number];

/** Each size has its own length, width and label, so the shared specification leaves them to the size rows. */
const PER_SIZE = new Set(["length_mm", "width_mm", "size_mm", "size_label"]);
const SHARED_SPEC_FIELDS = SPEC_FIELDS.filter((field) => !PER_SIZE.has(field.name));
const SPEC_LABEL = new Map(SPEC_FIELDS.map((field) => [field.name, field.label]));
const PHOTO_MAX_BYTES = 15 * 1024 * 1024;

/** What went wrong for one product, in words: the fields the server refused, or the reason. */
function extrasProblem(error: unknown): string {
  const fields = Object.entries(fieldErrors(error));
  if (fields.length > 0) {
    return fields.map(([path, message]) => `${SPEC_LABEL.get(path.split(".").pop() ?? "") ?? path}: ${message}`).join("; ");
  }
  if (error instanceof ProblemError && (error.status === 413 || error.status === 415 || error.code === "not_an_image")) return uploadProblem(error);
  return saveProblemText(error);
}

const EXTRAS_API: ExtrasApi<File> = {
  readVersion: async (productId) => (await fetchProduct(productId)).version,
  putSpecification: async (productId, version, specification) => {
    await putSection(productId, "specification", version, specification);
  },
  storePhoto: (file) => storeImage(file),
  attachPhoto: (productId, fileId) => attachImage(productId, fileId),
  isDuplicate: (error) => error instanceof ProblemError && error.code === "media_duplicate",
  describe: extrasProblem,
};

function plural(count: number, one: string, many: string): string {
  return count === 1 ? `1 ${one}` : `${count} ${many}`;
}

/** The "Photos and specification" cell: what reached this product, or what did not and why. */
function ExtrasCell({ row, outcome, extras, waiting }: { row: Row; outcome: VariantOutcome | undefined; extras: DesignExtras<File>; waiting: boolean }) {
  if (row.exists || !row.product_id) return null;
  if (!outcome) return waiting ? <span className="t-caption text-ink-3">Waiting</span> : null;
  if (outcomeComplete(outcome, extras)) {
    const parts = [extras.spec !== null ? "Specification" : null, extras.photos.length > 0 ? plural(extras.photos.length, "photo", "photos") : null].filter(Boolean);
    return (
      <Badge tone="leaf" size="sm" dot>
        {parts.join(" and ")} added
      </Badge>
    );
  }
  return (
    <ul className="t-caption m-0 flex list-none flex-col gap-1 p-0 text-ember-text">
      {outcome.spec === "failed" ? <li>Specification not saved: {outcome.specError}</li> : null}
      {outcome.photoErrors.map((message) => (
        <li key={message}>{message}</li>
      ))}
    </ul>
  );
}

function columnsFor(extras: DesignExtras<File> | null, state: ExtrasState, running: boolean): Column<Row>[] {
  const columns: Column<Row>[] = [
    { key: "key", header: "Product key", primary: true, cell: (r) => <span className="lk-mono">{r.product_key}</span> },
    { key: "name", header: "Name", cell: (r) => r.product_name },
    { key: "state", header: "", cell: (r) => (r.exists ? <Badge size="sm">Already exists</Badge> : r.product_id ? <Badge tone="leaf" size="sm" dot>Created</Badge> : <Badge tone="cobalt" size="sm">New</Badge>) },
  ];
  if (extras && hasExtras(extras)) {
    columns.push({
      key: "extras",
      header: "Photos and specification",
      cell: (r) => <ExtrasCell row={r} outcome={r.product_id ? state.outcomes[r.product_id] : undefined} extras={extras} waiting={running} />,
    });
  }
  return columns;
}

/** Add a whole design at once: one product per decor and size, keyed DESIGN-DECOR-SIZE. */
export function DesignBuilder() {
  const { permissionKeys } = useSession();
  const queryClient = useQueryClient();
  const categories = useCategories(false);
  const [designNo, setDesignNo] = useState("");
  const [designName, setDesignName] = useState("");
  const [categoryId, setCategoryId] = useState<string | null>(null);
  const [productType, setProductType] = useState("");
  const [decors, setDecors] = useState<DecorRow[]>([{ ...EMPTY_DECOR }]);
  const [sizes, setSizes] = useState<SizeRow[]>(STARTER_SIZES.map((s) => ({ ...s })));
  const [result, setResult] = useState<VariantBuildResult | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [specValues, setSpecValues] = useState<FormValues>({});
  const [photos, setPhotos] = useState<File[]>([]);
  // What the last creation asked to add, the products it applies to, and how far each one got.
  const [applied, setApplied] = useState<{ extras: DesignExtras<File>; targets: VariantTarget[] } | null>(null);
  const [extrasState, setExtrasState] = useState<ExtrasState>(() => emptyExtrasState(0));
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const canSpec = permissionKeys.has("catalogue.product.update");
  const canPhotos = permissionKeys.has("catalogue.media.manage");

  const body = (dry: boolean): DesignInput => ({
    design_no: designNo.trim(),
    design_name: designName.trim(),
    category_id: categoryId ?? "",
    product_type: productType.trim() || null,
    decors: decors.filter((d) => d.decor_no.trim()).map((d) => ({ decor_no: d.decor_no.trim(), decor_name: d.decor_name.trim() || null })),
    sizes: sizes
      .filter((s) => s.code.trim() && s.label.trim())
      .map((s) => ({ code: s.code.trim(), label: s.label.trim(), length_mm: s.length_mm.trim() || null, width_mm: s.width_mm.trim() || null })),
    dry_run: dry,
  });

  const extrasNow = (): DesignExtras<File> => {
    const spec = canSpec ? sectionBody(SHARED_SPEC_FIELDS, prefixed(specValues, "spec.")) : {};
    return { spec: Object.keys(spec).length > 0 ? spec : null, photos: canPhotos ? photos : [] };
  };

  /** Applies the photos and specification to `targets`, keeping each product's outcome; reports the totals. */
  const addExtras = async (extras: DesignExtras<File>, targets: VariantTarget[], previous: ExtrasState) => {
    setProgress({ done: 0, total: targets.length });
    const next = await applyDesignExtras(targets, extras, EXTRAS_API, previous, (done, total) => setProgress({ done, total }));
    setExtrasState(next);
    setProgress(null);
    void queryClient.invalidateQueries({ queryKey: queryKeys.catalogue.all() });
    const incomplete = targets.filter((target) => !outcomeComplete(next.outcomes[target.productId], extras)).length;
    if (incomplete === 0) toast.success("Photos and specification added", { description: `On ${plural(targets.length, "product", "products")}.` });
    else toast.warning(`${plural(incomplete, "product is", "products are")} missing photos or specification`, { description: "The table says what did not go through on each one." });
  };

  const run = useMutation({
    mutationFn: (dry: boolean) => buildVariants(body(dry)),
    onSuccess: (data, dry) => {
      setResult(data);
      setFailure(null);
      if (!dry) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.catalogue.all() });
        toast.success(`${data.created} products created`, { description: data.skipped ? `${data.skipped} already existed and were left as they are.` : undefined });
        const extras = extrasNow();
        const sizes = new Map(body(false).sizes.map((size) => [size.code.toUpperCase(), size]));
        const targets: VariantTarget[] = data.rows.flatMap((row) => {
          const size = sizes.get(row.size_code.toUpperCase());
          return !row.exists && row.product_id && size
            ? [{ productId: row.product_id, productKey: row.product_key, size: { label: size.label, length_mm: size.length_mm ?? null, width_mm: size.width_mm ?? null } }]
            : [];
        });
        const fresh = emptyExtrasState(extras.photos.length);
        setApplied({ extras, targets });
        setExtrasState(fresh);
        if (hasExtras(extras) && targets.length > 0) void addExtras(extras, targets, fresh);
      }
    },
    onError: (error) => setFailure(error instanceof ProblemError ? (error.detail ?? error.title) : "The connection dropped. Try again."),
  });

  if (!permissionKeys.has("catalogue.product.create")) {
    return (
      <Page width="reading">
        <PageHeader breadcrumb={[{ label: "Products", href: "/products" as Route }, { label: "Add a design" }]} title="Add a design" />
        <NotPermitted what="Adding products" icon="box" />
      </Page>
    );
  }

  const ready = designNo.trim() && designName.trim() && categoryId && body(true).decors.length && body(true).sizes.length;
  const preview = ready
    ? body(true).decors.flatMap((d) => body(true).sizes.map((s) => variantKey(designNo.trim(), d.decor_no, s.code)))
    : [];
  const setDecor = (i: number, patch: Partial<DecorRow>) => setDecors((rows) => rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const setSize = (i: number, patch: Partial<SizeRow>) => setSizes((rows) => rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const extrasRunning = progress !== null;
  const missing = applied ? applied.targets.filter((target) => !outcomeComplete(extrasState.outcomes[target.productId], applied.extras)) : [];
  const columns = columnsFor(applied?.extras ?? null, extrasState, extrasRunning);

  return (
    <Page width="reading">
      <PageHeader
        breadcrumb={[{ label: "Products", href: "/products" as Route }, { label: "Add a design" }]}
        title="Add a design"
        lead="A design in every decor and size it comes in. Each combination becomes its own product, ready for stock and quotations."
      />
      <form
        className="flex flex-col gap-6"
        noValidate
        onSubmit={(event: FormEvent<HTMLFormElement>) => {
          event.preventDefault();
          if (ready) run.mutate(false);
        }}
      >
        {failure ? (
          <Banner tone="ember" title="Nothing was created.">
            {failure}
          </Banner>
        ) : null}
        <FormSection title="The design" description="The design number goes into every product key.">
          <TextField label="Design number" isRequired value={designNo} onChange={(v) => setDesignNo(v.toUpperCase())} maxLength={20} placeholder="CB07" />
          <TextField label="Design name" isRequired value={designName} onChange={setDesignName} maxLength={120} placeholder="Chopping board CB07" />
          <Select
            label="Category"
            isRequired
            options={(categories.data ?? []).map((c: { id: string; name: string }) => ({ value: c.id, label: c.name }))}
            value={categoryId}
            onChange={setCategoryId}
          />
          <TextField label="Product type" optional value={productType} onChange={setProductType} maxLength={120} placeholder="Chopping board" />
        </FormSection>

        <FormSection title="Decors" description="Each decor makes its own SKU, for example 892 and 959.">
          {decors.map((d, i) => (
            <div key={i} className="col-span-full grid grid-cols-[1fr_2fr_auto] items-end gap-3">
              <TextField label="Decor number" value={d.decor_no} onChange={(v) => setDecor(i, { decor_no: v.toUpperCase() })} maxLength={10} placeholder="892" />
              <TextField label="Decor name" optional value={d.decor_name} onChange={(v) => setDecor(i, { decor_name: v })} maxLength={80} placeholder="Walnut" />
              <Button variant="ghost" size="sm" iconLeft="x" isDisabled={decors.length === 1} onPress={() => setDecors((rows) => rows.filter((_, j) => j !== i))} aria-label="Remove decor" />
            </div>
          ))}
          <Button className="col-span-full justify-self-start" variant="secondary" size="sm" iconLeft="plus" onPress={() => setDecors((rows) => [...rows, { ...EMPTY_DECOR }])}>
            Add decor
          </Button>
        </FormSection>

        <FormSection title="Sizes" description="The code goes into the key (S, M, L, XL); the size in millimetres is optional.">
          {sizes.map((s, i) => (
            <div key={i} className="col-span-full grid grid-cols-[1fr_2fr_1fr_1fr_auto] items-end gap-3">
              <TextField label="Code" value={s.code} onChange={(v) => setSize(i, { code: v.toUpperCase() })} maxLength={8} />
              <TextField label="Label" value={s.label} onChange={(v) => setSize(i, { label: v })} maxLength={40} />
              <TextField label="Length (mm)" optional inputMode="decimal" value={s.length_mm} onChange={(v) => setSize(i, { length_mm: v })} maxLength={8} />
              <TextField label="Width (mm)" optional inputMode="decimal" value={s.width_mm} onChange={(v) => setSize(i, { width_mm: v })} maxLength={8} />
              <Button variant="ghost" size="sm" iconLeft="x" isDisabled={sizes.length === 1} onPress={() => setSizes((rows) => rows.filter((_, j) => j !== i))} aria-label="Remove size" />
            </div>
          ))}
          <Button className="col-span-full justify-self-start" variant="secondary" size="sm" iconLeft="plus" onPress={() => setSizes((rows) => [...rows, { ...EMPTY_SIZE }])}>
            Add size
          </Button>
        </FormSection>

        {canPhotos ? (
          <FormSection title="Photos" description="Optional. Every product of the design gets these photos; the first becomes each one's main photo.">
            <FileField
              className="col-span-full"
              label="Photos"
              optional
              multiple
              accept={["image/*"]}
              maxBytes={PHOTO_MAX_BYTES}
              onSelect={setPhotos}
              isDisabled={extrasRunning}
              help="JPEG, PNG, GIF or WebP, up to 15 MB each."
            />
          </FormSection>
        ) : null}

        {canSpec ? (
          <FormSection
            title="Specification"
            description="Optional. Saved on every product of the design, each with its own size from the sizes above. Leave out what you do not know yet."
          >
            <GroupFields fields={SHARED_SPEC_FIELDS} values={specValues} errors={{}} valuePrefix="spec." onChange={(name, value) => setSpecValues((current) => ({ ...current, [name]: value }))} />
          </FormSection>
        ) : null}

        <GlassPanel padding="md" className="flex flex-col gap-3">
          <p className="t-label text-ink">{preview.length ? `${preview.length} products will be made` : "Fill in the design, a decor and a size to see the products"}</p>
          {preview.length ? <p className="t-body-sm lk-mono text-ink-2">{preview.join("  ·  ")}</p> : null}
          {ready ? (
            <Button className="self-start" variant="secondary" size="sm" loading={run.isPending && run.variables === true} onPress={() => run.mutate(true)}>
              Check against the catalogue
            </Button>
          ) : null}
        </GlassPanel>

        {progress ? (
          <Banner tone="cobalt" title="Adding photos and specification">
            {progress.done} of {plural(progress.total, "product", "products")} done. Stay on this page until it finishes.
          </Banner>
        ) : applied && missing.length > 0 ? (
          <Banner
            tone="amber"
            title={`${plural(missing.length, "product was", "products were")} created without everything you added.`}
            action={
              <Button variant="secondary" size="sm" iconLeft="refresh" onPress={() => void addExtras(applied.extras, missing, extrasState)}>
                Try those again
              </Button>
            }
          >
            The products exist. The table shows what did not reach each one; you can also add it on the product itself.
          </Banner>
        ) : null}

        {result ? (
          <GlassPanel padding="none">
            <DataTable label="Products of this design" columns={columns} rows={result.rows} rowKey={(r) => r.product_key} />
          </GlassPanel>
        ) : null}

        <FormActions>
          <ButtonLink variant="ghost" href={"/products" as Route}>
            Back to the catalogue
          </ButtonLink>
          <Button type="submit" isDisabled={!ready || extrasRunning} loading={run.isPending && run.variables === false}>
            Create {preview.length || ""} products
          </Button>
        </FormActions>
      </form>
    </Page>
  );
}
