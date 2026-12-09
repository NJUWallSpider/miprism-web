"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Button } from "@/components/ui/button";

const navigation = [
  ["Benchmarks", "/benchmarks"], ["Experiments", "/experiments"], ["Instances", "/instances"],
  ["Datasets", "/datasets"], ["Docs", "/docs"],
];

export function Nav() {
  const path = usePathname();
  return <header className="site-header">
    <div className="shell nav-shell">
      <Link href="/benchmarks" className="brand" aria-label="miprism home">
        <svg viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <path d="M3 34 20 3l17 31ZM0 15h15l10 8" stroke="currentColor" strokeWidth="1.6" />
          <path d="m25 23 14-9" stroke="#7461d7" strokeWidth="1.7" />
          <path d="m25 23 14-1" stroke="#5d80d3" strokeWidth="1.7" />
          <path d="m25 23 14 7" stroke="#2b9caa" strokeWidth="1.7" />
          <path d="m25 23 14 14" stroke="#429b83" strokeWidth="1.7" />
        </svg>
        <span>miprism</span>
      </Link>
      <nav aria-label="Main navigation" className="nav-links">
        {navigation.map(([label, href]) => {
          const active = path === href || path.startsWith(href + "/")
            || (href === "/benchmarks" && (path.startsWith("/runs/") || path === "/compare"));
          return <Link aria-current={active ? "page" : undefined} key={href} href={href}>{label}</Link>;
        })}
      </nav>
      <Button asChild variant="primary" className="nav-contribute">
        <Link href="/contribute">Contribute</Link>
      </Button>
    </div>
  </header>;
}
