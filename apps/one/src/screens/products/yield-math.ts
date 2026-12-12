/**
 * Yield calculator maths (December 2026 scope, L7): how many pieces one sheet gives, how much of it is used, and what
 * each piece costs. The packing itself is the cutting engine's (`POST /cutting/calculate`); this module only builds
 * the request and reads one sheet out of the answer.
 *
 * Every figure stays a decimal string: millimetres, areas, percentages and money are worked with scaled BigInt
 * arithmetic, never with JavaScript floats (docs/architecture/api-conventions.md §4).
 */

import { isDecimalStr, trimDecimalStr } from "@/lib/format/decimal";

// ---------------------------------------------------------------------------------------------
// Decimal arithmetic on DecimalStr values (non-negative results are all this screen needs)

interface Scaled {
  value: bigint;
  scale: number;
}

function scaled(text: string): Scaled {
  if (!isDecimalStr(text)) throw new TypeError(`Not a decimal string: ${text}`);
  const negative = text.startsWith("-");
  const [integer = "0", fraction = ""] = (negative ? text.slice(1) : text).split(".");
  const value = BigInt(integer + fraction);
  return { value: negative ? -value : value, scale: fraction.length };
}

function atScale(x: Scaled, scale: number): bigint {
  return x.value * 10n ** BigInt(scale - x.scale);
}

function render(value: bigint, scale: number): string {
  const negative = value < 0n;
  const digits = (negative ? -value : value).toString().padStart(scale + 1, "0");
  const text = scale ? `${digits.slice(0, -scale)}.${digits.slice(-scale)}` : digits;
  return trimDecimalStr(`${negative ? "-" : ""}${text}`);
}

/** Rounds num / den half away from zero (den > 0). */
function divideRounded(num: bigint, den: bigint): bigint {
  const negative = num < 0n;
  const n = negative ? -num : num;
  const quotient = (n * 2n + den) / (den * 2n);
  return negative ? -quotient : quotient;
}

/** a + b. */
export function addDec(a: string, b: string): string {
  const x = scaled(a);
  const y = scaled(b);
  const scale = Math.max(x.scale, y.scale);
  return render(atScale(x, scale) + atScale(y, scale), scale);
}

/** a − b. */
export function subDec(a: string, b: string): string {
  const x = scaled(a);
  const y = scaled(b);
  const scale = Math.max(x.scale, y.scale);
  return render(atScale(x, scale) - atScale(y, scale), scale);
}

/** a × b, exact. */
export function mulDec(a: string, b: string): string {
  const x = scaled(a);
  const y = scaled(b);
  return render(x.value * y.value, x.scale + y.scale);
}

/** a ÷ b rounded half away from zero to `places` decimals. Throws on a zero divisor. */
export function divDec(a: string, b: string, places: number): string {
  const x = scaled(a);
  const y = scaled(b);
  if (y.value === 0n) throw new RangeError("Division by zero");
  const scale = Math.max(x.scale, y.scale);
  // a/b = (x·10^(scale−sx)) / (y·10^(scale−sy)); multiply the numerator by 10^places for the decimals.
  let num = atScale(x, scale) * 10n ** BigInt(places);
  let den = atScale(y, scale);
  if (den < 0n) {
    num = -num;
    den = -den;
  }
  return render(divideRounded(num, den), places);
}

/** floor(a ÷ b) for non-negative a and positive b, as a whole number. */
export function floorDiv(a: string, b: string): number {
  const x = scaled(a);
  const y = scaled(b);
  if (y.value <= 0n) throw new RangeError("Divisor must be positive");
  const scale = Math.max(x.scale, y.scale);
  const quotient = atScale(x, scale) / atScale(y, scale);
  return quotient < 0n ? 0 : Number(quotient);
}

/** Whether a DecimalStr is greater than zero. */
const positive = (value: string) => isDecimalStr(value) && scaled(value).value > 0n;

// ---------------------------------------------------------------------------------------------
// The calculation

export interface YieldInput {
  /** Sheet length and width in millimetres (the length runs with the grain). */
  sheetLength: string;
  sheetWidth: string;
  pieceLength: string;
  pieceWidth: string;
  /** Edge trimmed off each side of the sheet: the engine's margin. */
  sideGap: string;
  /** Saw gap between neighbouring pieces: the engine's gap (kerf). */
  middleGap: string;
  /** Pieces may be turned 90° to fit more (off for a decor with a grain direction). */
  rotate: boolean;
}

export type YieldProblem = "sheet_missing" | "piece_missing" | "gap_missing" | "gaps_too_wide" | "piece_too_large";

/** What is wrong with the input before asking the engine, or null when it can be calculated. */
export function yieldProblem(input: YieldInput): YieldProblem | null {
  if (!positive(input.sheetLength) || !positive(input.sheetWidth)) return "sheet_missing";
  if (!positive(input.pieceLength) || !positive(input.pieceWidth)) return "piece_missing";
  if (!isDecimalStr(input.sideGap) || !isDecimalStr(input.middleGap)) return "gap_missing";
  const twice = mulDec(input.sideGap, "2");
  if (!positive(subDec(input.sheetLength, twice)) || !positive(subDec(input.sheetWidth, twice))) return "gaps_too_wide";
  if (upperBound(input) === 0) return "piece_too_large";
  return null;
}

/**
 * The most pieces one sheet could hold, by area: each piece with half a saw gap around it fits in the usable sheet
 * grown by half a gap on every edge. No packing can beat it, so asking the engine for this many pieces fills the
 * first sheet as far as it will go.
 */
export function upperBound(input: YieldInput): number {
  const twice = mulDec(input.sideGap, "2");
  const usableLength = addDec(subDec(input.sheetLength, twice), input.middleGap);
  const usableWidth = addDec(subDec(input.sheetWidth, twice), input.middleGap);
  const pieceLength = addDec(input.pieceLength, input.middleGap);
  const pieceWidth = addDec(input.pieceWidth, input.middleGap);
  if (!positive(usableLength) || !positive(usableWidth)) return 0;
  const fitsStraight = scaled(subDec(usableLength, pieceLength)).value >= 0n && scaled(subDec(usableWidth, pieceWidth)).value >= 0n;
  const fitsTurned = input.rotate && scaled(subDec(usableLength, pieceWidth)).value >= 0n && scaled(subDec(usableWidth, pieceLength)).value >= 0n;
  if (!fitsStraight && !fitsTurned) return 0;
  return floorDiv(mulDec(usableLength, usableWidth), mulDec(pieceLength, pieceWidth));
}

/**
 * Pieces to ask for: the area bound, capped at what the engine calculates without saving a plan. When the cap
 * binds, a full first sheet means "at least this many".
 */
export function requestQuantity(input: YieldInput, syncLimit: number): { quantity: number; capped: boolean } {
  const bound = upperBound(input);
  return bound > syncLimit ? { quantity: syncLimit, capped: true } : { quantity: bound, capped: false };
}

/** The `POST /cutting/calculate` body for one sheet's worth of pieces. */
export function calculateBody(input: YieldInput, quantity: number) {
  return {
    items: [
      {
        sku: pieceLabel(input),
        // A blank decor is grain-locked in the engine, so turning needs a decor of its own; it is never stored.
        decor: input.rotate ? "YIELD" : null,
        // Thickness only groups pieces in the engine; one piece size makes one group whatever it is.
        thickness_mm: "1",
        length_mm: input.pieceLength,
        width_mm: input.pieceWidth,
        quantity,
        grain_rule: input.rotate ? ("free" as const) : ("locked" as const),
      },
    ],
    settings: {
      board_length_mm: input.sheetLength,
      board_width_mm: input.sheetWidth,
      margin_mm: input.sideGap,
      gap_mm: input.middleGap,
      // The sheet entered is the sheet cut: no oversize allowance, no extra pieces.
      oversize_enabled: false,
      overproduction_enabled: false,
    },
  };
}

/** "450 × 300", the name a piece carries on the drawing. */
export function pieceLabel(input: Pick<YieldInput, "pieceLength" | "pieceWidth">): string {
  return `${trimDecimalStr(input.pieceLength)} × ${trimDecimalStr(input.pieceWidth)}`;
}

/** The parts of a calculated board this screen reads. */
export interface SheetBoard {
  raw_length_mm: string;
  raw_width_mm: string;
  placed_area_mm2: string;
  placements: readonly unknown[];
}

export interface SheetYield<B extends SheetBoard = SheetBoard> {
  /** The fullest sheet of the calculation: what one sheet yields. */
  board: B;
  pieces: number;
  /** Share of the whole sheet under pieces, and the rest (edges, saw gaps, leftovers); two places. */
  usedPct: string;
  wastePct: string;
}

/** One sheet's yield from the engine's boards, or null when not a single piece fitted. */
export function sheetYield<B extends SheetBoard>(boards: readonly B[]): SheetYield<B> | null {
  let best: B | null = null;
  for (const board of boards) {
    if (!best || board.placements.length > best.placements.length) best = board;
  }
  if (!best || best.placements.length === 0) return null;
  const area = mulDec(best.raw_length_mm, best.raw_width_mm);
  const usedPct = divDec(mulDec(best.placed_area_mm2, "100"), area, 2);
  return { board: best, pieces: best.placements.length, usedPct, wastePct: subDec("100", usedPct) };
}

/** Sheet cost shared over the pieces it yields, to two places; null without a cost or pieces. */
export function costPerPiece(sheetCost: string, pieces: number): string | null {
  if (!positive(sheetCost) || pieces <= 0) return null;
  return divDec(sheetCost, String(pieces), 2);
}
