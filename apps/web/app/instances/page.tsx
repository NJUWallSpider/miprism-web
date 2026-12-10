import Link from "next/link";
import { Empty, Heading, Pager } from "@/components/common";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { human, number, pageNumber } from "@/lib/format";
import { coverageName } from "@/lib/observability";
import type { Instance, PageResult, SearchParams } from "@/lib/types";

export const metadata = { title: "Instances" };

export default async function Instances({ searchParams }: { searchParams: Promise<SearchParams> }) {
  const query = await searchParams;
  const page = pageNumber(query.page);
  const q = typeof query.q === "string" ? query.q.trim().slice(0, 150) : "";
  const status = typeof query.feature_status === "string" ? query.feature_status.slice(0, 32) : "";
  const url = (number: number) => "/instances?" + new URLSearchParams({page: String(number), q,
    ...(status ? {feature_status: status} : {})});
  const list = await api<PageResult<Instance>>(url(page));
  return <>
    <Heading title="Instances">Catalog and community suite models with their published measurements.</Heading>
    <form className="toolbar"><input name="q" className="search" type="search" aria-label="Search catalog" placeholder="Search names or SHA-256…" defaultValue={q} />
      <select name="feature_status" aria-label="L1 feature coverage" defaultValue={status}>
        <option value="">All feature coverage</option>{["complete", "partial", "failed", "unsupported", "withheld"].map(value =>
          <option key={value} value={value}>{coverageName(value)}</option>)}
      </select>
      <Button>Search</Button></form>
    {list.items.length ? <div className="table-wrap"><table className="table"><thead><tr>
      <th>Instance</th><th>Suites</th><th>MPS bytes</th><th>Runs</th><th>L1 coverage</th><th>SHA-256</th>
    </tr></thead><tbody>{list.items.map((item) => <tr key={item.id}>
      <td><Link href={"/instances/" + encodeURIComponent(item.id)}>{item.name}</Link>{item.evidence && <small>{human(item.evidence)}</small>}</td>
      <td>{item.suites.join(", ")}</td><td>{number(item.uncompressed_bytes)}</td><td>{number(item.runs)}</td>
      <td>{item.feature_statuses?.map(coverageName).join(", ") || "—"}</td>
      <td className="mono" title={item.id}>{item.id.slice(7, 23)}…</td>
    </tr>)}</tbody></table></div> : <Empty>No matching catalog instances.</Empty>}
    <Pager previous={page > 1 ? url(page - 1) : undefined} next={list.has_more ? url(page + 1) : undefined}>Page {page}</Pager>
  </>;
}
