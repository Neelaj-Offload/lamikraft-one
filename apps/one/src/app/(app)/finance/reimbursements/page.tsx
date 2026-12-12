import type { Metadata } from "next";
import { Reimbursements } from "~/screens/finance/reimbursements";

export const metadata: Metadata = { title: "Reimbursements · Finance" };

/** Expense claims: the reader's own (`?view` absent), those to approve (`?view=approve`) or to pay (`?view=pay`). */
export default async function ReimbursementsPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const params = await searchParams;
  const view = typeof params.view === "string" ? params.view : null;
  const page = typeof params.page === "string" && /^[1-9]\d{0,3}$/.test(params.page) ? Number(params.page) : 1;
  return <Reimbursements view={view} page={page} />;
}
