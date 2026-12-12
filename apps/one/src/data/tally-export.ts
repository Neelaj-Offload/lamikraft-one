/**
 * Pure helpers for the Tally export and the order margin column (no React, no fetch): the months the
 * export panel offers, the download link, the invoice-number pattern check the server also runs, and the
 * words and tone of a margin.
 */

import type { Tone } from "~/ui";

export interface MonthOption {
  /** `YYYY-MM` */
  value: string;
  label: string;
  from: string;
  to: string;
}

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

/** The current month and the `count - 1` before it, newest first, for a company-local `today` (`YYYY-MM-DD`). */
export function monthOptions(today: string, count = 18): MonthOption[] {
  const [y, m] = today.split("-").map(Number);
  if (!y || !m) return [];
  const out: MonthOption[] = [];
  for (let i = 0; i < count; i += 1) {
    const index = y * 12 + (m - 1) - i;
    const year = Math.floor(index / 12);
    const month = (index % 12) + 1;
    const last = new Date(Date.UTC(year, month, 0)).getUTCDate();
    const mm = String(month).padStart(2, "0");
    out.push({ value: `${year}-${mm}`, label: `${MONTHS[month - 1]} ${year}`, from: `${year}-${mm}-01`, to: `${year}-${mm}-${String(last).padStart(2, "0")}` });
  }
  return out;
}

export function tallyHref(from: string, to: string, registeredOnly: boolean): string {
  const query = new URLSearchParams({ from, to, registered_only: registeredOnly ? "true" : "false" });
  return `/api/v1/finance/tally/sales-vouchers.csv?${query.toString()}`;
}

const PIECE = /\{(fy|fy_short|yyyy|yy|seq(?::0[1-9])?)\}|[A-Za-z0-9/\-_.]+/y;
const SAMPLE: Record<string, string> = { fy: "2026-27", fy_short: "26-27", yyyy: "2026", yy: "26" };

/** Why an invoice-number pattern cannot be used (empty when it can); mirrors `finance/series.py`. */
export function patternProblems(pattern: string, reset: "financial_year" | "never"): string[] {
  const problems: string[] = [];
  let pos = 0;
  let seqs = 0;
  let length = 0;
  while (pos < pattern.length) {
    PIECE.lastIndex = pos;
    const match = PIECE.exec(pattern);
    if (!match) return [`Character ${pos + 1} is not allowed. Use letters, digits, / - _ . and the tokens shown.`];
    const token = match[1];
    if (!token) length += match[0].length;
    else if (token.startsWith("seq")) {
      seqs += 1;
      const width = token.includes(":") ? Number(token.slice(-1)) : 4;
      length += Math.max(width, 6);
    } else length += SAMPLE[token]?.length ?? 0;
    pos = PIECE.lastIndex;
  }
  if (seqs !== 1) problems.push("Use exactly one {seq} or {seq:0N} for the running number.");
  if (reset === "financial_year" && !pattern.includes("{fy}") && !pattern.includes("{fy_short}")) problems.push("A series that restarts every financial year needs {fy} or {fy_short}.");
  if (reset === "never" && (pattern.includes("{fy}") || pattern.includes("{fy_short}"))) problems.push("A series that never restarts cannot show the financial year. Use {yyyy} or {yy}.");
  if (length > 30) problems.push("A number from this pattern can be longer than 30 characters.");
  return problems;
}

/** A sample number for a pattern (what the next invoice would look like with sequence `seq`). */
export function samplePattern(pattern: string, seq: number, period: string): string {
  const fy = /^\d{4}-\d{2}$/.test(period) ? period : SAMPLE.fy!;
  return pattern.replace(/\{(fy|fy_short|yyyy|yy|seq(?::0([1-9]))?)\}/g, (_all, token: string, width?: string) => {
    if (token === "fy") return fy;
    if (token === "fy_short") return fy.slice(2);
    if (token === "yyyy") return fy.slice(0, 4);
    if (token === "yy") return fy.slice(2, 4);
    return String(seq).padStart(width ? Number(width) : 4, "0");
  });
}

/** Tone of a margin percentage (a decimal string): red below zero, amber below the threshold, green otherwise. */
export function marginTone(percent: string | null | undefined, threshold = 15): Tone {
  if (percent === null || percent === undefined) return "neutral";
  const value = Number(percent);
  if (Number.isNaN(value)) return "neutral";
  if (value < 0) return "ember";
  if (value < threshold) return "amber";
  return "leaf";
}
