"use client";

/**
 * Data for the yield calculator (`/products/yield-calculator`): the company's cutting defaults
 * (`GET /cutting/settings`: sheet size, side gap as margin, middle gap as saw gap) and the stateless
 * calculation (`POST /cutting/calculate`, nothing stored). Values stay decimal strings.
 */

import { useMutation, useQuery } from "@tanstack/react-query";
import { CUTTING_API } from "@/features/cutting/api";
import { parseCalculation } from "@/features/cutting/parse";
import type { Calculation } from "@/features/cutting/types";
import type { components } from "@/lib/api/schema";
import { api, requestUntyped, type ApiClient } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { calculateBody, type YieldInput } from "~/screens/products/yield-math";

export type CuttingDefaults = components["schemas"]["SettingsRead"];

export function fetchCuttingDefaults(signal?: AbortSignal, client: ApiClient = api): Promise<CuttingDefaults> {
  return requestUntyped<CuttingDefaults>(client, "get", `${CUTTING_API}/settings`, { signal });
}

export async function calculateYield(input: YieldInput, quantity: number, client: ApiClient = api): Promise<Calculation> {
  const raw = await requestUntyped<unknown>(client, "post", `${CUTTING_API}/calculate`, { body: calculateBody(input, quantity) });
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

export function useYieldCalculation() {
  return useMutation({ mutationFn: ({ input, quantity }: { input: YieldInput; quantity: number }) => calculateYield(input, quantity) });
}
