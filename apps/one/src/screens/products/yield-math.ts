/**
 * Yield calculator maths: what the sheets of a cut list cost and what each piece's share is. The packing itself is the
 * cutting engine's (`POST /cutting/calculate`, the legacy sheet optimiser's format: a cut list grouped by decor and
 * thickness, meeting of 2026-12-08); this module only prices the answer.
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
// What the sheets cost

/** The parts of a calculated piece row this module reads. */
export interface CostedItem {
  line_no: number;
  sku: string;
  length_mm: string;
  width_mm: string;
  /** Pieces cut: the required ones placed plus any extras. */
  produced: number;
}

export interface CutListCost {
  /** Sheets bought: the standard boards of the layout (offcuts cost nothing new). */
  sheets: number;
  /** sheets × sheet cost, two places. */
  total: string;
  /** Each row's cost per piece, two places: its share of the total by area (a large tray costs more than a coaster). */
  perPiece: { line_no: number; sku: string; each: string }[];
}

/**
 * Prices a cut list: the sheet cost times the standard sheets used, shared over the pieces by area. A piece's cost is
 * total × (its length × width) ÷ (the area of every piece produced), so pieces of different sizes from one sheet carry
 * their fair share and the shares add up to the total (up to rounding). Null without a sheet cost or any piece.
 */
export function cutListCost(sheetCost: string, sheets: number, items: readonly CostedItem[]): CutListCost | null {
  if (!positive(sheetCost) || sheets <= 0) return null;
  const made = items.filter((item) => item.produced > 0 && positive(item.length_mm) && positive(item.width_mm));
  if (made.length === 0) return null;
  const total = mulDec(sheetCost, String(sheets));
  const area = made.reduce((sum, item) => addDec(sum, mulDec(mulDec(item.length_mm, item.width_mm), String(item.produced))), "0");
  return {
    sheets,
    total: divDec(total, "1", 2),
    perPiece: made.map((item) => ({ line_no: item.line_no, sku: item.sku, each: divDec(mulDec(total, mulDec(item.length_mm, item.width_mm)), area, 2) })),
  };
}
