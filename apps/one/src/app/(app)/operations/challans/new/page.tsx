import type { Metadata } from "next";
import { purposeFrom } from "~/data/challans";
import { ChallanNew } from "~/screens/challans/challan-new";
import { ExhibitionNew } from "~/screens/challans/exhibition-new";

export const metadata: Metadata = { title: "New challan · Operations" };

/** Start a draft challan. The server gives it its number; the lines go in on the record. `?purpose=exhibition` starts
 * an exhibition challan (December 2026 scope, L3). */
export default async function NewChallanPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  return purposeFrom((await searchParams).purpose) === "exhibition" ? <ExhibitionNew /> : <ChallanNew />;
}
