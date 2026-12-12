import type { Metadata } from "next";
import { StockByStage } from "~/screens/stock/stages";
import { stageHref, stageStateFrom } from "~/screens/stock/stage-state";

export const metadata: Metadata = { title: "Stock by stage" };

/** Boards, work in progress and finished goods; stage, holder, warehouse, search, vendor and page live in the URL. */
export default async function StockStagesPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const state = stageStateFrom(await searchParams);
  return <StockByStage key={stageHref({ ...state, vendor: null })} state={state} />;
}
