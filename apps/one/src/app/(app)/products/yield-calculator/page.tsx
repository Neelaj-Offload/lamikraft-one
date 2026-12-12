import type { Metadata } from "next";
import { YieldCalculator } from "~/screens/products/yield-calculator";

export const metadata: Metadata = { title: "Yield calculator · Products" };

export default function YieldCalculatorPage() {
  return <YieldCalculator />;
}
