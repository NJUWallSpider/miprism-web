import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { Empty, Heading, Panel, Status } from "@/components/common";
import { Button } from "@/components/ui/button";
import { api, detail } from "@/lib/api";
import { decimal, gap, number, solver } from "@/lib/format";
import type { InstanceDetail, RunPage } from "@/lib/types";

export const metadata = { title: "Instance detail" };

export default async function InstancePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const item = await detail<InstanceDetail>("/instances/" + encodeURIComponent(id));
  const filters = new URLSearchParams({ instance: id, view: "all", limit: "10" });
  const runs = await api<RunPage>("/runs?" + filters);
  return <>
    <Link href="/instances" className="back"><ArrowLeft size={13} />Instances</Link>
    <Heading title={item.name} action={<Button asChild><Link href={"/benchmarks?" + filters}>Filter Benchmarks</Link></Button>}>
      {number(item.uncompressed_bytes)} uncompressed MPS bytes
    </Heading>
    <p className="mono">{item.id}</p>
    <Panel title="Catalog registrations"><div className="table-wrap"><table className="table"><thead><tr>
      <th>Suite</th><th>Version</th><th>Entry</th><th>Source</th>
    </tr></thead><tbody>{item.catalog.map((row) => <tr key={row.manifest_digest + row.name}>
      <td><Link href={"/benchmarks?suite=" + encodeURIComponent(row.suite)}>{row.label}</Link></td>
      <td>{row.version}</td><td>{row.name}</td>
      <td><a href={row.source}>{row.suite.startsWith("community-") ? "Published experiment" : "Catalog source"}</a></td>
    </tr>)}</tbody></table></div></Panel>
    <Panel title="Model observations by solver">
      {item.model_observations.length ? <div className="table-wrap"><table className="table"><thead><tr>
        <th>Source</th><th>Rows</th><th>Columns</th><th>Nonzeros</th><th>Runs</th>
      </tr></thead><tbody>{item.model_observations.map((row, index) => <tr key={index}><td>{String(row.observation.source)}</td>
        <td>{number(row.observation.rows as number | null)}</td><td>{number(row.observation.columns as number | null)}</td>
        <td>{number(row.observation.nonzeros as number | null)}</td><td>{row.runs}</td></tr>)}</tbody></table></div>
        : <Empty>No published model observations.</Empty>}
    </Panel>
    <Panel title="Recent published runs">
      {runs.items.length ? <div className="table-wrap"><table className="table"><thead><tr>
        <th>Run</th><th>Solver</th><th>CPU</th><th>Wall (s)</th><th>Gap</th><th>Status</th>
      </tr></thead><tbody>{runs.items.map((run) => <tr key={run.public_id}>
        <td><Link href={"/runs/" + run.public_id}>{run.public_id.slice(0, 8)}</Link></td><td>{solver(run.solver.name)}</td>
        <td>{run.cpu ?? "—"}</td><td>{decimal(run.wall_time_s)}</td><td>{gap(run.gap)}</td><td><Status value={run.status} /></td>
      </tr>)}</tbody></table></div> : <Empty>No published runs for this instance.</Empty>}
    </Panel>
  </>;
}
