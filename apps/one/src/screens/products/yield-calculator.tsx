"use client";

import type { Route } from "next";
import { useState, type FormEvent } from "react";
import type { Calculation } from "@/features/cutting/types";
import { useSession } from "@/lib/session/context";
import { useCuttingDefaults, useYieldCalculation, type CuttingDefaults } from "~/data/yield";
import { Page, PageHeader } from "~/shell/page";
import { ErrorBlock, LoadingBlock, NotPermitted } from "~/shell/states";
import { BoardDrawing } from "~/screens/cutting/board-drawing";
import { Figure, mm, Pct } from "~/screens/cutting/parts";
import { Banner, Button, DecimalField, EmptyState, FormActions, FormSection, GlassPanel, Money, Switch } from "~/ui";
import { costPerPiece, pieceLabel, requestQuantity, sheetYield, yieldProblem, type YieldInput, type YieldProblem } from "./yield-math";

/**
 * The yield calculator (December 2026 scope, L7): how many pieces of one size a sheet gives, laid out by the
 * cutting engine, how much of the sheet they use and, with a sheet cost, what each piece costs. Side gap is the
 * edge trimmed off each side of the sheet (the engine's margin); middle gap is the saw gap between pieces. Both
 * start from the company's cutting settings and can be changed for one calculation. Nothing is saved.
 */

const RUN = "cutting.calculation.run";
/** The engine's built-in defaults, used when the company settings cannot be read. */
const FALLBACK = { sheetLength: "2440", sheetWidth: "1220", sideGap: "5", middleGap: "6", syncLimit: 300 };
const CURRENCY = "INR";

const PROBLEM_TEXT: Record<YieldProblem, string> = {
  sheet_missing: "Enter the sheet's length and width.",
  piece_missing: "Enter the piece's length and width.",
  gap_missing: "Enter the side gap and the middle gap (0 when there is none).",
  gaps_too_wide: "The side gaps take up the whole sheet. Make them smaller.",
  piece_too_large: "The piece is larger than what is left of the sheet after the side gaps.",
};

type Defaults = typeof FALLBACK;

function defaultsOf(settings: CuttingDefaults | undefined): Defaults {
  if (!settings) return FALLBACK;
  return {
    sheetLength: mm(settings.board_length_mm),
    sheetWidth: mm(settings.board_width_mm),
    sideGap: mm(settings.margin_mm),
    middleGap: mm(settings.gap_mm),
    syncLimit: settings.sync_piece_limit,
  };
}

export function YieldCalculator() {
  const { permissionKeys } = useSession();
  const allowed = permissionKeys.has(RUN);
  const settings = useCuttingDefaults(allowed);

  return (
    <Page>
      <PageHeader
        breadcrumb={[{ label: "Products", href: "/products" as Route }, { label: "Yield calculator" }]}
        title="Yield calculator"
        lead="How many pieces one sheet gives, how much of the sheet they use, and what each piece costs. Nothing is saved."
      />
      {!allowed ? (
        <NotPermitted what="The yield calculator" icon="calculator" />
      ) : settings.isPending ? (
        <LoadingBlock label="Loading the cutting settings" lines={6} />
      ) : (
        <YieldForm defaults={defaultsOf(settings.data)} fromSettings={Boolean(settings.data)} />
      )}
    </Page>
  );
}

function YieldForm({ defaults, fromSettings }: { defaults: Defaults; fromSettings: boolean }) {
  const [input, setInput] = useState<YieldInput>({
    sheetLength: defaults.sheetLength,
    sheetWidth: defaults.sheetWidth,
    pieceLength: "",
    pieceWidth: "",
    sideGap: defaults.sideGap,
    middleGap: defaults.middleGap,
    rotate: true,
  });
  const [sheetCost, setSheetCost] = useState("");
  const [showProblem, setShowProblem] = useState(false);
  const [done, setDone] = useState<{ input: YieldInput; capped: boolean; calculation: Calculation } | null>(null);
  const calculate = useYieldCalculation();

  const set = (patch: Partial<YieldInput>) => setInput((current) => ({ ...current, ...patch }));
  const problem = yieldProblem(input);
  const gapsChanged = input.sideGap !== defaults.sideGap || input.middleGap !== defaults.middleGap;
  const sheetChanged = input.sheetLength !== defaults.sheetLength || input.sheetWidth !== defaults.sheetWidth;

  const run = () => {
    if (problem) {
      setShowProblem(true);
      return;
    }
    setShowProblem(false);
    const { quantity, capped } = requestQuantity(input, defaults.syncLimit);
    const asked = input;
    calculate.mutate({ input: asked, quantity }, { onSuccess: (calculation) => setDone({ input: asked, capped, calculation }) });
  };
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    run();
  };

  const settingsNote = (value: string) => (fromSettings ? `${value} mm in the cutting settings. Change it for this calculation only.` : `${value} mm by default.`);

  return (
    <div className="grid min-w-0 grid-cols-1 items-start gap-6 xl:grid-cols-[minmax(0,420px)_minmax(0,1fr)]">
      <form className="flex min-w-0 flex-col gap-6" noValidate onSubmit={submit}>
        {!fromSettings ? (
          <Banner tone="amber" title="The cutting settings could not be read.">
            The sheet size and gaps below are the built-in defaults. Check them before you calculate.
          </Banner>
        ) : null}
        <FormSection title="Sheet" description="The full sheet, before the side gaps are trimmed.">
          <DecimalField label="Length" suffix="mm" maxFractionDigits={1} isRequired value={input.sheetLength} onChange={(value) => set({ sheetLength: value })} />
          <DecimalField label="Width" suffix="mm" maxFractionDigits={1} isRequired value={input.sheetWidth} onChange={(value) => set({ sheetWidth: value })} />
          <DecimalField
            label="Sheet cost"
            optional
            prefix="₹"
            maxFractionDigits={2}
            value={sheetCost}
            onChange={setSheetCost}
            help="Add it to see the cost of each piece."
            className="col-span-full"
          />
        </FormSection>

        <FormSection title="Piece" description="The finished size of one piece.">
          <DecimalField label="Length" suffix="mm" maxFractionDigits={1} isRequired value={input.pieceLength} onChange={(value) => set({ pieceLength: value })} />
          <DecimalField label="Width" suffix="mm" maxFractionDigits={1} isRequired value={input.pieceWidth} onChange={(value) => set({ pieceWidth: value })} />
          <Switch
            className="col-span-full"
            label="Pieces may be turned"
            description="Turned 90° where that fits more. Switch it off for a decor whose grain must run one way."
            isSelected={input.rotate}
            onChange={(rotate) => set({ rotate })}
          />
        </FormSection>

        <FormSection title="Gaps" description="What the saw and the trimming take.">
          <DecimalField label="Side gap" suffix="mm" maxFractionDigits={1} isRequired value={input.sideGap} onChange={(value) => set({ sideGap: value })} help={`Trimmed off each edge. ${settingsNote(defaults.sideGap)}`} />
          <DecimalField label="Middle gap" suffix="mm" maxFractionDigits={1} isRequired value={input.middleGap} onChange={(value) => set({ middleGap: value })} help={`Between neighbouring pieces. ${settingsNote(defaults.middleGap)}`} />
        </FormSection>

        {showProblem && problem ? (
          <Banner tone="amber" title="Nothing to calculate yet.">
            {PROBLEM_TEXT[problem]}
          </Banner>
        ) : null}

        <FormActions>
          {gapsChanged || sheetChanged ? (
            <Button
              variant="ghost"
              onPress={() => set({ sheetLength: defaults.sheetLength, sheetWidth: defaults.sheetWidth, sideGap: defaults.sideGap, middleGap: defaults.middleGap })}
            >
              Back to the usual sheet and gaps
            </Button>
          ) : null}
          <Button type="submit" iconLeft="calculator" loading={calculate.isPending}>
            Calculate
          </Button>
        </FormActions>
      </form>

      <Result done={done} current={input} sheetCost={sheetCost} pending={calculate.isPending} error={calculate.isError ? calculate.error : null} onRetry={run} />
    </div>
  );
}

const sameInput = (a: YieldInput, b: YieldInput) =>
  a.sheetLength === b.sheetLength &&
  a.sheetWidth === b.sheetWidth &&
  a.pieceLength === b.pieceLength &&
  a.pieceWidth === b.pieceWidth &&
  a.sideGap === b.sideGap &&
  a.middleGap === b.middleGap &&
  a.rotate === b.rotate;

function Result({
  done,
  current,
  sheetCost,
  pending,
  error,
  onRetry,
}: {
  done: { input: YieldInput; capped: boolean; calculation: Calculation } | null;
  current: YieldInput;
  sheetCost: string;
  pending: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  if (error) return <ErrorBlock error={error} what="The calculation" onRetry={onRetry} />;
  if (pending && !done) return <LoadingBlock label="Laying out the sheet" lines={8} />;
  if (!done) {
    return (
      <GlassPanel padding="lg">
        <EmptyState icon="calculator" title="Enter a piece size, then calculate" text="The cutting engine lays the pieces out on one sheet and draws it here, to scale." compact />
      </GlassPanel>
    );
  }

  const boards = done.calculation.groups.flatMap((group) => group.boards);
  const sheet = sheetYield(boards);
  const stale = !sameInput(done.input, current);
  const label = pieceLabel(done.input);

  if (!sheet) {
    return (
      <GlassPanel padding="lg">
        <EmptyState icon="ruler" title="No piece fits this sheet" text="Check the piece size against the sheet and the side gaps, then calculate again." compact />
      </GlassPanel>
    );
  }

  // Everything fitted on one sheet even though the engine was asked for its limit: there is room for more.
  const atLeast = done.capped && boards.length === 1;
  const perPiece = costPerPiece(sheetCost, sheet.pieces);

  return (
    <div className="flex min-w-0 flex-col gap-5" aria-busy={pending || undefined}>
      {stale ? (
        <Banner tone="cobalt" title="The inputs have changed.">
          This result is for {label} mm pieces. Calculate again to see the new figures.
        </Banner>
      ) : null}
      <GlassPanel padding="lg" title={`${label} mm pieces`} titleAs="h2" className="rise">
        <dl className="grid grid-cols-2 gap-5 sm:grid-cols-4">
          <Figure label="Pieces per sheet" foot={atLeast ? `More fit; the calculator counts up to ${sheet.pieces}` : undefined}>
            <span className="lk-tnum">
              {atLeast ? "≥ " : ""}
              {sheet.pieces}
            </span>
          </Figure>
          <Figure label="Used" foot="Of the whole sheet">
            <Pct value={sheet.usedPct} />
          </Figure>
          <Figure label="Waste" foot="Edges, saw gaps and leftovers">
            <Pct value={sheet.wastePct} />
          </Figure>
          {perPiece ? (
            <Figure label="Cost per piece" foot={<>of a <Money value={{ amount: sheetCost, currency: CURRENCY }} /> sheet</>}>
              <Money value={{ amount: perPiece, currency: CURRENCY }} />
            </Figure>
          ) : null}
        </dl>
        <p className="t-caption mt-4 text-ink-3">
          Sheet {mm(done.input.sheetLength)} × {mm(done.input.sheetWidth)} mm, side gap {mm(done.input.sideGap)} mm, middle gap {mm(done.input.middleGap)} mm
          {done.input.rotate ? ", pieces may turn" : ", pieces keep their direction"}. {done.calculation.note}.
        </p>
      </GlassPanel>
      <GlassPanel padding="lg" title="Layout" titleAs="h2" className="rise">
        <BoardDrawing board={sheet.board} lines={[1]} skus={new Map([[1, label]])} />
      </GlassPanel>
    </div>
  );
}
