"use client";

import { useMemo, useState } from "react";
import { uploadFile } from "@/features/collab/api";
import { useCommand } from "@/features/inventory/use-command";
import { moveExpectedDate, type PoDetail, type PoLine } from "@/features/procurement/api";
import { queryKeys } from "@/lib/api/query-keys";
import { isPositiveDecimalStr } from "@/lib/format/decimal";
import { updatePoLine, type LineDetailsChange } from "~/data/purchasing";
import { UnitPrice } from "~/screens/sales/quotations/parts";
import { Badge, Banner, Button, DataTable, DatePicker, DateText, Drawer, EmptyState, FileField, GlassPanel, KeyValue, Modal, Money, Qty, Textarea, type Column } from "~/ui";
import { FAILED } from "./labels";
import { LineName } from "./parts";

/** The first line of a line's description, short enough for a table cell. */
export function descriptionNote(description: string | null | undefined): string | null {
  const first = description?.split(/\r?\n/, 1)[0]?.trim();
  if (!first) return null;
  return first.length > 80 ? `${first.slice(0, 79)}…` : first;
}

/** The line's photo, or the product's own picture standing in for it, framed for the drawer and the print. */
export function LinePhotoFrame({ line, className }: { line: PoLine; className?: string }) {
  if (!line.photo) return null;
  return (
    <figure className={`flex min-w-0 flex-col gap-1.5 ${className ?? ""}`}>
      <div className="flex aspect-[4/3] w-full items-center justify-center overflow-hidden rounded-md border border-line bg-surface">
        {/* eslint-disable-next-line @next/next/no-img-element -- the signed-in original from the API; there are no resized variants */}
        <img src={line.photo.url} alt={`${line.product.name}, line ${line.line_no}`} loading="lazy" decoding="async" className="h-full w-full object-contain" />
      </div>
      <figcaption className="t-caption text-ink-3">{line.photo.source === "line" ? "Photo for this order" : "The product's own photo"}</figcaption>
    </figure>
  );
}

/** The lines of a purchase order. Six columns say what is due; a line opens for its full count. */
export function PoLinesView({ po }: { po: PoDetail }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const [movingId, setMovingId] = useState<string | null>(null);
  const open = po.lines.find((line) => line.id === openId) ?? null;
  const moving = po.lines.find((line) => line.id === movingId) ?? null;
  const canMove = Boolean(po.capabilities.change_expected_date?.allowed);
  const canEdit = Boolean(po.capabilities.edit_lines?.allowed);
  const [editingId, setEditingId] = useState<string | null>(null);
  const editing = po.lines.find((line) => line.id === editingId) ?? null;
  const qty = (value: string, unit: string) => <Qty value={{ value, uom: unit }} />;

  const columns: Column<PoLine>[] = [
    {
      key: "item",
      header: "Line",
      primary: true,
      cell: (line) => <LineName lineNo={line.line_no} name={line.product.name} productKey={line.product.product_key} note={descriptionNote(line.description)} />,
    },
    {
      key: "expected",
      header: "Expected",
      cell: (line) => (
        <span className="flex flex-wrap items-center gap-1.5">
          <DateText value={line.expected_date} style="business" />
          {line.is_overdue ? (
            <Badge tone="ember" size="sm" icon="clock">
              Late
            </Badge>
          ) : null}
        </span>
      ),
    },
    { key: "ordered", header: "Ordered", numeric: true, cell: (line) => qty(line.quantity, line.unit) },
    { key: "received", header: "Received", numeric: true, cell: (line) => qty(line.qty_received, line.unit) },
    {
      key: "outstanding",
      header: "Still to come",
      numeric: true,
      cell: (line) => <span className={isPositiveDecimalStr(line.qty_outstanding) ? "t-label text-ink" : "text-ink-3"}>{qty(line.qty_outstanding, line.unit)}</span>,
    },
    { key: "amount", header: "Amount", numeric: true, hideOnMobile: true, cell: (line) => <Money value={{ amount: line.line_amount, currency: po.currency }} /> },
  ];

  return (
    <div className="stack">
      <div className="flex min-w-0 flex-col gap-1">
        <h2 className="t-h3">Lines</h2>
        <p className="t-body-sm text-ink-3">
          Open a line for its photo, description and full count: accepted, rejected, in QC and billed{canMove ? ", and to move its expected date" : ""}
          {canEdit ? ". While the order is a draft you can describe each line and add a photo for the vendor" : ""}.
        </p>
      </div>
      <GlassPanel padding="none" className="rise min-w-0">
        <DataTable
          label={`Lines of ${po.po_number}`}
          columns={columns}
          rows={po.lines}
          rowKey={(line) => line.id}
          onRowAction={(line) => setOpenId(line.id)}
          selectedKey={openId ?? undefined}
          empty={<EmptyState compact icon="list" title="This purchase order has no lines" text="It was created without any products." />}
        />
      </GlassPanel>

      <LineDrawer
        po={po}
        line={open}
        canMove={canMove}
        canEdit={canEdit}
        onClose={() => setOpenId(null)}
        onMove={(line) => {
          setOpenId(null);
          setMovingId(line.id);
        }}
        onEdit={(line) => {
          setOpenId(null);
          setEditingId(line.id);
        }}
      />
      {moving ? <MoveDateDialog key={moving.id} po={po} line={moving} onClose={() => setMovingId(null)} /> : null}
      {editing ? <LineDetailsDialog key={editing.id} po={po} line={editing} onClose={() => setEditingId(null)} /> : null}
    </div>
  );
}

function LineDrawer({
  po,
  line,
  canMove,
  canEdit,
  onClose,
  onMove,
  onEdit,
}: {
  po: PoDetail;
  line: PoLine | null;
  canMove: boolean;
  canEdit: boolean;
  onClose: () => void;
  onMove: (line: PoLine) => void;
  onEdit: (line: PoLine) => void;
}) {
  const movable = line !== null && canMove && isPositiveDecimalStr(line.qty_outstanding);
  const qty = (value: string) => (line ? <Qty value={{ value, uom: line.unit }} /> : null);
  return (
    <Drawer
      isOpen={line !== null}
      onOpenChange={(open) => (open ? undefined : onClose())}
      title={line ? `Line ${line.line_no}` : ""}
      description={line ? `${line.product.name} · ${line.product.product_key}` : undefined}
      footer={
        <>
          {movable && line ? (
            <Button variant="secondary" iconLeft="calendar" className="mr-auto" onPress={() => onMove(line)}>
              Move expected date
            </Button>
          ) : null}
          {canEdit && line ? (
            <Button variant="secondary" iconLeft="edit" className={movable ? undefined : "mr-auto"} onPress={() => onEdit(line)}>
              Describe line
            </Button>
          ) : null}
          <Button variant="ghost" onPress={onClose}>
            Close
          </Button>
        </>
      }
    >
      {line ? (
        <div className="flex flex-col gap-5">
          <LinePhotoFrame line={line} />
          {line.description ? (
            <div className="flex flex-col gap-1">
              <span className="t-overline text-ink-3">For the vendor</span>
              <p className="t-body-sm whitespace-pre-line text-ink [overflow-wrap:anywhere]">{line.description}</p>
            </div>
          ) : null}
          <div className="flex items-end justify-between gap-4 rounded-md border border-line bg-surface p-4">
            <div className="flex flex-col gap-0.5">
              <span className="t-overline text-ink-3">Still to come</span>
              <span className="t-stat text-ink">{qty(line.qty_outstanding)}</span>
            </div>
            <span className="flex flex-col items-end gap-1">
              <span className="t-caption text-ink-3">
                Expected <DateText value={line.expected_date} style="business" />
              </span>
              {line.is_overdue ? (
                <Badge tone="ember" size="sm" icon="clock">
                  Late
                </Badge>
              ) : null}
            </span>
          </div>
          <KeyValue
            rows
            items={[
              { label: "Ordered", value: qty(line.quantity) },
              { label: "Received", value: qty(line.qty_received) },
              { label: "Accepted", value: qty(line.qty_accepted) },
              { label: "Rejected", value: qty(line.qty_rejected) },
              { label: "In QC", value: qty(line.qty_pending_qc) },
              { label: "Billed", value: qty(line.qty_billed) },
              { label: "Cancelled", value: qty(line.qty_cancelled) },
              { label: "Unit price", value: <UnitPrice amount={line.unit_price} currency={po.currency} /> },
              { label: "Amount", value: <Money value={{ amount: line.line_amount, currency: po.currency }} />, total: true },
            ]}
          />
          {line.price_override_reason ? <p className="t-body-sm text-ink-3">Price changed from the vendor list price: {line.price_override_reason}</p> : null}
          <p className="t-caption text-ink-3">
            Purchase order {po.po_number}. Accepted and rejected quantities come from quality inspections.
          </p>
        </div>
      ) : null}
    </Drawer>
  );
}

function MoveDateDialog({ po, line, onClose }: { po: PoDetail; line: PoLine; onClose: () => void }) {
  const key = useMemo(() => queryKeys.procurement.order(po.id), [po.id]);
  const { run, pending, offline } = useCommand<PoDetail>(key);
  const [date, setDate] = useState<string | null>(line.expected_date);
  const [checked, setChecked] = useState(false);
  const busy = pending === "move";
  const close = () => {
    if (!busy) onClose();
  };
  const confirm = async () => {
    setChecked(true);
    if (!date) return;
    const moved = await run("move", (k) => moveExpectedDate(po.id, line, date, k), { done: "Expected date moved", failed: FAILED, write: (next) => next });
    if (moved) onClose();
  };
  return (
    <Modal
      isOpen
      onOpenChange={(open) => (open ? undefined : close())}
      size="sm"
      title={`Move the expected date of line ${line.line_no}`}
      description={`${line.product.name}. Use the date the vendor now promises, so late lines stay honest.`}
      actions={
        <>
          <Button variant="ghost" onPress={close} isDisabled={busy}>
            Keep the date
          </Button>
          <Button variant="inverse" loading={busy} isDisabled={Boolean(offline)} onPress={() => void confirm()}>
            Move date
          </Button>
        </>
      }
    >
      <DatePicker label="New expected date" value={date} onChange={setDate} isRequired error={checked && !date ? "Choose the new date." : offline ? offline : undefined} />
    </Modal>
  );
}

const PHOTO_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];
const PHOTO_LIMIT = 15 * 1024 * 1024;

/**
 * A draft line's description and photo, as the vendor will read them on the printed order. The photo goes up through
 * the platform files endpoint first; removing it lets the product's own photo stand in again.
 */
function LineDetailsDialog({ po, line, onClose }: { po: PoDetail; line: PoLine; onClose: () => void }) {
  const key = useMemo(() => queryKeys.procurement.order(po.id), [po.id]);
  const { run, pending, offline } = useCommand<PoDetail>(key);
  const [description, setDescription] = useState(line.description ?? "");
  const [file, setFile] = useState<File | null>(null);
  const [removePhoto, setRemovePhoto] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const busy = uploading || pending === "line";
  const ownPhoto = line.photo?.source === "line";
  const close = () => {
    if (!busy) onClose();
  };
  const save = async () => {
    const change: LineDetailsChange = {};
    const text = description.trim();
    if (text !== (line.description ?? "")) change.description = text || null;
    if (file) {
      setUploading(true);
      setUploadError(null);
      try {
        change.photo_file_id = await uploadFile(file, "image");
      } catch {
        setUploadError("The photo could not be uploaded. Check it is a JPEG, PNG, GIF or WebP image under 15 MB and try again.");
        return;
      } finally {
        setUploading(false);
      }
    } else if (removePhoto && ownPhoto) {
      change.photo_file_id = null;
    }
    if (Object.keys(change).length === 0) {
      onClose();
      return;
    }
    const saved = await run("line", (k) => updatePoLine(po.id, line, change, k), { done: "Line updated", failed: FAILED, write: (next) => next });
    if (saved) onClose();
  };
  return (
    <Modal
      isOpen
      onOpenChange={(open) => (open ? undefined : close())}
      title={`Describe line ${line.line_no}`}
      description={`${line.product.name}. What you write here and the photo are printed on the purchase order for ${po.vendor.display_name}.`}
      actions={
        <>
          <Button variant="ghost" onPress={close} isDisabled={busy}>
            Cancel
          </Button>
          <Button loading={busy} isDisabled={Boolean(offline)} onPress={() => void save()}>
            Save line
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-5">
        {offline ? (
          <Banner tone="amber" title="You are offline.">
            The line can be saved once the connection is back.
          </Banner>
        ) : null}
        {uploadError ? (
          <Banner tone="ember" title="The photo was not saved.">
            {uploadError}
          </Banner>
        ) : null}
        <Textarea
          label="Description"
          optional
          value={description}
          onChange={setDescription}
          rows={5}
          maxLength={4000}
          help="Finish, size, edge detail, packing: whatever the vendor needs to get it right."
        />
        {line.photo && !file && !removePhoto ? <LinePhotoFrame line={line} className="max-w-xs" /> : null}
        <FileField
          label={line.photo?.source === "line" ? "Replace the photo" : "Photo"}
          optional
          accept={PHOTO_TYPES}
          maxBytes={PHOTO_LIMIT}
          onSelect={(files) => setFile(files[0] ?? null)}
          help={line.photo?.source === "product" ? "Until you add one, the product's own photo is printed." : "JPEG, PNG, GIF or WebP, up to 15 MB."}
        />
        {ownPhoto && !file ? (
          <div>
            <Button variant="ghost" size="sm" iconLeft={removePhoto ? "undo" : "trash"} onPress={() => setRemovePhoto((value) => !value)}>
              {removePhoto ? "Keep the photo" : "Remove the photo"}
            </Button>
          </div>
        ) : null}
      </div>
    </Modal>
  );
}
