import type { Metadata } from "next";
import { SampleList } from "~/screens/sales/samples/list";
import { samplesKey, samplesStateFrom } from "~/screens/sales/samples/list-state";
import { SampleOverviewScreen } from "~/screens/sales/samples/overview";

export const metadata: Metadata = { title: "Customer samples" };

/** Samples as a journey; `?status=` picks a stage, `?q=` searches; `?view=overview` is the samples desk overview. */
export default async function SamplesPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const state = samplesStateFrom(await searchParams);
  if (state.view === "overview") return <SampleOverviewScreen />;
  return <SampleList key={samplesKey(state)} state={state} />;
}
