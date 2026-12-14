import type { Metadata } from "next";
import { Warehouses } from "~/screens/stock/warehouses";

export const metadata: Metadata = { title: "Warehouses" };

/** The company's warehouses; those who may manage them add and edit them here. */
export default function WarehousesPage() {
  return <Warehouses />;
}
