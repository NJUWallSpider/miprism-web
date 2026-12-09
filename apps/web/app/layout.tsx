import type { Metadata } from "next";
import { Nav } from "@/components/nav";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "miprism Community Benchmarks", template: "%s · miprism" },
  description: "Reproducible community benchmarks for mixed-integer optimization.",
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return <html lang="en"><body><Nav /><main className="shell main">{children}</main></body></html>;
}
