import type { Metadata } from "next";
import { payablesStateFrom } from "~/screens/purchasing/list-state";
import { Payables } from "~/screens/purchasing/payables";

export const metadata: Metadata = { title: "Payables · Operations" };

/** Payables: the step, the billing entity, the vendor and the page offset live in the URL. */
export default async function PayablesPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const state = payablesStateFrom(await searchParams);
  return <Payables state={state} />;
}
