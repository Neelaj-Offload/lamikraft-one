import type { Metadata, Route } from "next";
import { notFound, redirect } from "next/navigation";
import { loginUrl } from "@/lib/api/client";
import { UUID_PATTERN } from "@/lib/app-links";
import { loadSession, requestedPath } from "@/lib/session/server";
import { PurchaseOrderPrint } from "~/screens/purchasing/po-print";
import { SessionUnavailable } from "~/shell/session-unavailable";

export const metadata: Metadata = { title: "Print purchase order" };

/**
 * The purchase order on paper: the billing entity it is placed as, the vendor, each line with its photo and
 * description. No app shell here, so the browser prints the document alone; the session is checked as in the
 * signed-in frame.
 */
export default async function PurchaseOrderPrintPage({ params }: { params: Promise<{ poId: string }> }) {
  const { poId } = await params;
  if (!UUID_PATTERN.test(poId)) notFound();
  const session = await loadSession();
  if (session.status === "unauthenticated") redirect(loginUrl(await requestedPath()) as Route);
  if (session.status === "error") return <SessionUnavailable problem={session.problem} />;
  return <PurchaseOrderPrint key={poId} poId={poId} />;
}
