import Link from "next/link";
import type { ReactNode } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { display, human } from "@/lib/format";

export function Heading({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return <div className="page-heading">
    <div><h1>{title}</h1>{children && <p>{children}</p>}</div>{action}
  </div>;
}

export function Tiles({ items }: { items: [string, ReactNode][] }) {
  return <div className="tiles">{items.map(([label, value]) =>
    <div className="tile" key={label}><span>{label}</span><strong>{value}</strong></div>)}</div>;
}

export function Status({ value }: { value: string }) {
  const tone = ["optimal", "gap_limit", "published"].includes(value) ? "good"
    : ["pending_review", "time_limit", "wall_timeout", "cpu_timeout", "node_limit"].includes(value) ? "warn"
    : ["error", "memory_limit", "rejected"].includes(value) ? "bad" : "neutral";
  return <span className={"status " + tone}>{human(value)}</span>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

export function Panel({ title, children }: { title: string; children: ReactNode }) {
  return <section className="panel"><h2>{title}</h2>{children}</section>;
}

export function Fields({ values }: { values: [string, unknown][] }) {
  return <dl className="fields">{values.map(([name, value]) =>
    <div key={name}><dt>{name}</dt><dd>{display(value)}</dd></div>)}</dl>;
}

export function JsonBlock({ value }: { value: unknown }) {
  return <pre className="json">{JSON.stringify(value, null, 2)}</pre>;
}

export function Pager({ previous, next, children }: { previous?: string; next?: string; children?: ReactNode }) {
  return <div className="pagination">
    <span>{children}</span><div>
      {previous ? <Button asChild><Link href={previous}><ChevronLeft size={14} />Previous</Link></Button>
        : <Button disabled><ChevronLeft size={14} />Previous</Button>}
      {next ? <Button asChild><Link href={next}>Next<ChevronRight size={14} /></Link></Button>
        : <Button disabled>Next<ChevronRight size={14} /></Button>}
    </div>
  </div>;
}
