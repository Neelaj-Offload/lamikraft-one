import type { Metadata } from "next";
import { challanListKey, challanListStateFrom } from "@/features/challans/list-state";
import { purposeFrom, withPurpose } from "~/data/challans";
import { ChallanList } from "~/screens/challans/challan-list";

export const metadata: Metadata = { title: "Challans · Operations" };

/** Delivery challans: search, status, type, destination, period, still-out, purpose, scope and the page offset live in
 * the URL. */
export default async function ChallansPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const search = await searchParams;
  const state = challanListStateFrom(search);
  const purpose = purposeFrom(search.purpose);
  return <ChallanList key={withPurpose(challanListKey(state), purpose)} state={state} purpose={purpose} />;
}
