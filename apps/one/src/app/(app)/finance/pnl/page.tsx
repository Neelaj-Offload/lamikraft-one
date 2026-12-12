import type { Metadata } from "next";
import { ProfitAndLoss } from "~/screens/finance/profit-and-loss";

export const metadata: Metadata = { title: "Profit and loss · Finance" };

/** The profit and loss by month: `?from=YYYY-MM&to=YYYY-MM&currency=INR` (the last six months in the base currency by default). */
export default async function ProfitAndLossPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const params = await searchParams;
  const one = (value: string | string[] | undefined) => (typeof value === "string" ? value : null);
  return <ProfitAndLoss params={{ from: one(params.from), to: one(params.to), currency: one(params.currency) }} />;
}
