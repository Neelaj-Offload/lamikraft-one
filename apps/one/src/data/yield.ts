"use client";

/**
 * Data for the yield calculator (`/products/yield-calculator`): the company's cutting defaults (`GET /cutting/settings`:
 * sheet size, side gap as the edge margin, middle gap as the saw gap) and the stateless calculation of a cut list
 * (`POST /cutting/calculate`, nothing stored). The cut list is the legacy sheet optimiser's format, which the team asked
 * for again (meeting of 2026-12-08): several pieces with decor, thickness, size and quantity, grouped by decor and
 * thickness and packed on as many sheets as needed. Values stay decimal strings.
 */

import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { CUTTING_API } from "@/features/cutting/api";
import {
  applyProduct,
  blankRow,
  BLANK_ROWS,
  isBlankRow,
  rowsToRequest,
  serverErrors,
  settingsChanges,
  validateForm,
  type EditorForm,
  type EditorRow,
  type EditorSettings,
  type FormErrors,
} from "@/features/cutting/editor-model";
import { parseCalculation } from "@/features/cutting/parse";
import type { Calculation, Mode } from "@/features/cutting/types";
import type { components } from "@/lib/api/schema";
import { api, requestUntyped, type ApiClient } from "@/lib/api/client";
import { ProblemError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query-keys";
import type { CutListEditor } from "~/data/cutting";

export type CuttingDefaults = components["schemas"]["SettingsRead"];

/** The calculation has no name; the shared checks want one, so the form carries this and never shows it. */
const UNNAMED = "Yield calculation";
const NO_ERRORS: FormErrors = { rows: {}, settings: {}, general: [] };

export function fetchCuttingDefaults(signal?: AbortSignal, client: ApiClient = api): Promise<CuttingDefaults> {
  return requestUntyped<CuttingDefaults>(client, "get", `${CUTTING_API}/settings`, { signal });
}

/** The body of `POST /cutting/calculate`: the filled rows and every board setting (nothing comes from a plan). */
export function calculateBody(form: EditorForm) {
  return { items: rowsToRequest(form.rows), settings: settingsChanges(null, form.settings) };
}

export async function calculateCutList(form: EditorForm, client: ApiClient = api): Promise<Calculation> {
  const raw = await requestUntyped<unknown>(client, "post", `${CUTTING_API}/calculate`, { body: calculateBody(form) });
  return parseCalculation(raw);
}

export function useCuttingDefaults(enabled = true) {
  return useQuery({
    queryKey: [...queryKeys.cutting.all(), "settings"] as const,
    queryFn: ({ signal }) => fetchCuttingDefaults(signal),
    enabled,
    staleTime: 5 * 60_000,
  });
}

/** The company's sheet, gaps and layout as the calculator's starting settings (no oversize, no extra pieces). */
export function settingsFrom(defaults: CuttingDefaults | undefined, trim: (value: string) => string): EditorSettings {
  return {
    board_length_mm: defaults ? trim(defaults.board_length_mm) : "2440",
    board_width_mm: defaults ? trim(defaults.board_width_mm) : "1220",
    margin_mm: defaults ? trim(defaults.margin_mm) : "5",
    gap_mm: defaults ? trim(defaults.gap_mm) : "6",
    oversize_enabled: false,
    mode: (defaults?.default_mode as Mode | undefined) ?? "nested",
    overproduction_enabled: false,
    max_extra_qty: "0",
    max_extra_pct: "0",
  };
}

export interface CutListCalculator extends CutListEditor {
  setSetting: <K extends keyof EditorSettings>(key: K, value: EditorSettings[K]) => void;
  /** Puts the sheet and gaps back to the company's settings. */
  resetSettings: () => void;
  /** Whether any board setting differs from the company's. */
  settingsChanged: boolean;
  /** Pieces listed (non-blank rows). */
  pieceRows: number;
  calculate: () => void;
  pending: boolean;
  /** A failure that is not about one row or field (the engine refused, the network failed). */
  failure: unknown;
  /** The last answer, the form it was for, and whether the form has changed since. */
  result: { calculation: Calculation; form: EditorForm } | null;
  stale: boolean;
}

/** The calculator's cut list and board settings, checked like a cut plan's but never saved. */
export function useCutListCalculator(start: EditorSettings): CutListCalculator {
  const [form, setFormState] = useState<EditorForm>(() => ({
    name: UNNAMED,
    rows: Array.from({ length: BLANK_ROWS }, () => blankRow()),
    settings: start,
  }));
  const [errors, setErrors] = useState<FormErrors>(NO_ERRORS);
  const [result, setResult] = useState<{ calculation: Calculation; form: EditorForm } | null>(null);
  const mutation = useMutation({ mutationFn: (asked: EditorForm) => calculateCutList(asked) });
  const setForm = (next: (current: EditorForm) => EditorForm) => setFormState(next);

  const calculate = () => {
    const local = validateForm(form);
    const listed = form.rows.some((row) => !isBlankRow(row));
    if (!listed) local.general.push("List at least one piece to cut.");
    setErrors(local);
    if (local.name || Object.keys(local.rows).length || Object.keys(local.settings).length || local.general.length) return;
    const asked = form;
    mutation.mutate(asked, {
      onSuccess: (calculation) => setResult({ calculation, form: asked }),
      onError: (error) => {
        if (error instanceof ProblemError && error.validationIssues.length) setErrors(serverErrors(error.validationIssues, asked.rows));
      },
    });
  };

  const settingsChanged = (Object.keys(start) as (keyof EditorSettings)[]).some((key) => start[key] !== form.settings[key]);
  const failure = mutation.isError && !(mutation.error instanceof ProblemError && mutation.error.validationIssues.length) ? mutation.error : null;

  return {
    form,
    errors,
    setRow: (key, change) => setForm((current) => ({ ...current, rows: current.rows.map((row) => (row.key === key ? { ...row, ...change } : row)) })),
    setSetting: (key, value) => setForm((current) => ({ ...current, settings: { ...current.settings, [key]: value } })),
    addRow: () => {
      const row = blankRow();
      setForm((current) => ({ ...current, rows: [...current.rows, row] }));
      return row.key;
    },
    removeRow: (key) => setForm((current) => ({ ...current, rows: current.rows.filter((row: EditorRow) => row.key !== key) })),
    pickProduct: (product) =>
      setForm((current) => {
        const blank = current.rows.find(isBlankRow);
        const rows = blank
          ? current.rows.map((row) => (row.key === blank.key ? applyProduct(row, product) : row))
          : [...current.rows, applyProduct(blankRow(), product)];
        return { ...current, rows };
      }),
    resetSettings: () => setForm((current) => ({ ...current, settings: start })),
    settingsChanged,
    pieceRows: form.rows.filter((row) => !isBlankRow(row)).length,
    calculate,
    pending: mutation.isPending,
    failure,
    result,
    stale: result !== null && JSON.stringify(calculateBody(result.form)) !== JSON.stringify(calculateBody(form)),
  };
}
