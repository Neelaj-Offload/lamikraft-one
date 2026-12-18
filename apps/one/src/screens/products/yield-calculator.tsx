"use client";

import type { Route } from "next";
import { useState, type FormEvent } from "react";
import { formatCount } from "@/lib/format/money";
import { useSession, useZone } from "@/lib/session/context";
import { settingsFrom, useCutListCalculator, useCuttingDefaults, type CutListCalculator, type CuttingDefaults } from "~/data/yield";
import { Page, PageHeader } from "~/shell/page";
import { ErrorBlock, LoadingBlock, NotPermitted } from "~/shell/states";
import { Results } from "~/screens/cutting/layout-view";
import { mm } from "~/screens/cutting/parts";
import { PiecesSection } from "~/screens/cutting/plan-form";
import { useCanOpen } from "~/screens/production/parts";
import { Banner, Button, ButtonLink, Code, DataTable, DecimalField, EmptyState, FormActions, FormSection, GlassPanel, Money, Switch, type Column } from "~/ui";
import { cutListCost, type CutListCost } from "./yield-math";

/**
 * The yield calculator, in the legacy sheet optimiser's format the team asked to keep (meeting of 2026-12-08: "yield
 * calculator jo dusra CRM hai, wahan se exact … same format mein"): a cut list of pieces (SKU, decor, thickness,
 * length, width, quantity; filled from the catalogue or typed), packed by the cutting engine per decor and thickness on
 * as many sheets as needed. The answer gives sheets needed, pieces placed against required, use and scrap, pieces that
 * did not fit, and every sheet drawn with its placements and leftover offcuts. Side gap (trimmed off each edge) and
 * middle gap (between pieces) start from the company's cutting settings and can be changed for one calculation: the
 * factory changes them with its machines (the new CNC leaves less gap). With a sheet cost, the sheets are priced and
 * each piece gets its share by area. Nothing is saved.
 */

const RUN = "cutting.calculation.run";
const GRAIN_LOCKS = "/operations/cutting/grain-locks";
const CURRENCY = "INR";

export function YieldCalculator() {
  const { permissionKeys } = useSession();
  const allowed = permissionKeys.has(RUN);
  const settings = useCuttingDefaults(allowed);
  const canOpen = useCanOpen();

  return (
    <Page>
      <PageHeader
        breadcrumb={[{ label: "Products", href: "/products" as Route }, { label: "Yield calculator" }]}
        title="Yield calculator"
        lead="List the pieces to cut. The calculator lays them out per decor and thickness, says how many sheets they need and how much is wasted, and draws every sheet. Nothing is saved."
        actions={
          allowed && canOpen(GRAIN_LOCKS) ? (
            <ButtonLink href={GRAIN_LOCKS as Route} variant="secondary" iconLeft="lock">
              Grain-locked decors
            </ButtonLink>
          ) : undefined
        }
      />
      {!allowed ? (
        <NotPermitted what="The yield calculator" icon="calculator" />
      ) : settings.isPending ? (
        <LoadingBlock label="Loading the cutting settings" lines={6} />
      ) : (
        <Calculator defaults={settings.data} />
      )}
    </Page>
  );
}

function Calculator({ defaults }: { defaults: CuttingDefaults | undefined }) {
  const calc = useCutListCalculator(settingsFrom(defaults, mm));
  const [sheetCost, setSheetCost] = useState("");
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    calc.calculate();
  };

  return (
    <div className="stack">
      <form className="stack" noValidate onSubmit={submit}>
        {!defaults ? (
          <Banner tone="amber" title="The cutting settings could not be read.">
            The sheet size and gaps below are the built-in defaults. Check them before you calculate.
          </Banner>
        ) : null}
        <SheetSection calc={calc} defaults={defaults} sheetCost={sheetCost} onSheetCost={setSheetCost} />
        <PiecesSection editor={calc} />
        <FormActions note={calc.pieceRows === 1 ? "1 row listed" : `${calc.pieceRows} rows listed`}>
          {calc.settingsChanged ? (
            <Button variant="ghost" onPress={calc.resetSettings}>
              Back to the usual sheet and gaps
            </Button>
          ) : null}
          <Button type="submit" iconLeft="calculator" loading={calc.pending}>
            Calculate
          </Button>
        </FormActions>
      </form>

      <Answer calc={calc} sheetCost={sheetCost} />
    </div>
  );
}

function SheetSection({
  calc,
  defaults,
  sheetCost,
  onSheetCost,
}: {
  calc: CutListCalculator;
  defaults: CuttingDefaults | undefined;
  sheetCost: string;
  onSheetCost: (value: string) => void;
}) {
  const s = calc.form.settings;
  const errors = calc.errors.settings;
  const usual = (value: string | undefined, fallback: string) =>
    defaults ? `${mm(value ?? fallback)} mm in the cutting settings; change it for this calculation only.` : `${fallback} mm by default.`;
  const oversize = defaults ? mm(defaults.oversize_mm) : "10";
  return (
    <FormSection title="Sheet and gaps" description="The full sheet, what is trimmed off its edges and what the saw or tool leaves between pieces. Ask the factory what its machine leaves today.">
      <DecimalField label="Sheet length" suffix="mm" maxFractionDigits={1} isRequired value={s.board_length_mm ?? ""} onChange={(value) => calc.setSetting("board_length_mm", value || null)} error={errors.board_length_mm} />
      <DecimalField label="Sheet width" suffix="mm" maxFractionDigits={1} isRequired value={s.board_width_mm ?? ""} onChange={(value) => calc.setSetting("board_width_mm", value || null)} error={errors.board_width_mm} />
      <DecimalField
        label="Side gap"
        suffix="mm"
        maxFractionDigits={1}
        isRequired
        value={s.margin_mm ?? ""}
        onChange={(value) => calc.setSetting("margin_mm", value || null)}
        error={errors.margin_mm}
        help={`Trimmed off each edge. ${usual(defaults?.margin_mm, "5")}`}
      />
      <DecimalField
        label="Middle gap"
        suffix="mm"
        maxFractionDigits={1}
        isRequired
        value={s.gap_mm ?? ""}
        onChange={(value) => calc.setSetting("gap_mm", value || null)}
        error={errors.gap_mm}
        help={`Between neighbouring pieces. ${usual(defaults?.gap_mm, "6")}`}
      />
      <DecimalField
        label="Sheet cost"
        optional
        prefix="₹"
        maxFractionDigits={2}
        value={sheetCost}
        onChange={onSheetCost}
        help="Add it to price the sheets and each piece."
      />
      <Switch
        className="col-span-full"
        label={`Sheets are ${oversize} mm oversize on each side`}
        description="Count on the extra the supplier leaves round a sheet. Leave it off unless the sheets are measured."
        isSelected={s.oversize_enabled}
        onChange={(value) => calc.setSetting("oversize_enabled", value)}
      />
    </FormSection>
  );
}

function Answer({ calc, sheetCost }: { calc: CutListCalculator; sheetCost: string }) {
  if (calc.failure) return <ErrorBlock error={calc.failure} what="The calculation" onRetry={calc.calculate} />;
  if (calc.pending && !calc.result) return <LoadingBlock label="Laying out the sheets" lines={8} />;
  if (!calc.result) {
    return (
      <GlassPanel padding="lg">
        <EmptyState
          icon="calculator"
          title="List the pieces, then calculate"
          text="Pick products from the catalogue or type each piece. Every sheet is drawn here, to scale, with the pieces placed on it."
          compact
        />
      </GlassPanel>
    );
  }
  const { calculation } = calc.result;
  const sheets = calculation.totals.boards - calculation.totals.offcut_boards;
  const cost = cutListCost(sheetCost, sheets, calculation.groups.flatMap((group) => group.items));
  return (
    <div className="stack" aria-busy={calc.pending || undefined}>
      {cost ? <CostPanel cost={cost} sheetCost={sheetCost} /> : null}
      <Results calc={calculation} stale={calc.stale} />
    </div>
  );
}

function CostPanel({ cost, sheetCost }: { cost: CutListCost; sheetCost: string }) {
  const { locale } = useZone();
  const columns: Column<CutListCost["perPiece"][number]>[] = [
    { key: "sku", header: "Piece", primary: true, cell: (row) => <Code>{row.sku}</Code> },
    { key: "each", header: "Sheet cost per piece", numeric: true, cell: (row) => <Money value={{ amount: row.each, currency: CURRENCY }} /> },
  ];
  return (
    <GlassPanel padding="lg" title="What the sheets cost" titleAs="h2" className="rise">
      <p className="t-body text-ink-2">
        {formatCount(cost.sheets, locale)} {cost.sheets === 1 ? "sheet" : "sheets"} at <Money value={{ amount: sheetCost, currency: CURRENCY }} /> ={" "}
        <span className="t-label text-ink">
          <Money value={{ amount: cost.total, currency: CURRENCY }} />
        </span>
        . Each piece carries its share by area, so a large piece costs more than a small one from the same sheet.
      </p>
      <div className="mt-4 min-w-0 overflow-hidden rounded-md border border-line">
        <DataTable label="Sheet cost per piece" columns={columns} rows={cost.perPiece} rowKey={(row) => String(row.line_no)} dense />
      </div>
    </GlassPanel>
  );
}
