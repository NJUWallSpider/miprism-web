import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { notFound } from "next/navigation";
import { Empty, Heading, Panel, Status } from "@/components/common";
import { InstanceProfile } from "@/components/observability/instance-profile";
import { Button } from "@/components/ui/button";
import { api, detail } from "@/lib/api";
import { decimal, gap, number, solver } from "@/lib/format";
import { coverageName, featurePath, type FeatureDetail, type FeatureItem, type FeatureRegistry } from "@/lib/observability";
import type { InstanceDetail, RunPage, SearchParams } from "@/lib/types";

export const metadata = { title: "Instance detail" };

export default async function InstancePage({ params, searchParams }: {
  params: Promise<{ id: string }>; searchParams: Promise<SearchParams>;
}) {
  const id = (await params).id.replace(/^sha256%3a/i, "sha256:");
  if (!/^sha256:[a-f0-9]{64}$/.test(id)) notFound();
  const item = await detail<InstanceDetail>("/instances/" + encodeURIComponent(id));
  const filters = new URLSearchParams({ instance: id, view: "all", limit: "10" });
  const base = "/instances/" + encodeURIComponent(id);
  const selected = (await searchParams).feature;
  const [runs, available] = await Promise.all([
    api<RunPage>("/runs?" + filters),
    api<{items: FeatureItem[]; statuses: string[]}>(base + "/features"),
  ]);
  const chosen = typeof selected === "string" ? selected.replace(/^sha256%3a/i, "sha256:") : available.items[0]?.feature_id;
  const feature = chosen ? await detail<FeatureDetail>(featurePath(id, chosen)) : null;
  const registry = feature ? await api<FeatureRegistry>("/registries/feature/" + feature.registry_digest) : null;
  return <>
    <Link href="/instances" className="back"><ArrowLeft size={13} />Instances</Link>
    <Heading title={feature ? "Instance Profile" : item.name} action={<Button asChild><Link href={"/benchmarks?" + filters}>Filter Benchmarks</Link></Button>}>
      {item.name} · {number(item.uncompressed_bytes)} uncompressed MPS bytes
    </Heading>
    <p className="mono">{item.id}</p>
    {feature && registry ? <>
      <form className="toolbar" action={base}>
        <select name="feature" aria-label="Feature profile" defaultValue={chosen}>
          {(!available.items.some(item => item.feature_id === chosen) ? [feature, ...available.items] : available.items).map(item =>
            <option key={item.feature_id} value={item.feature_id}>{coverageName(item.status)} · {item.reader.version} · {item.feature_id.slice(7, 17)}</option>)}
        </select><Button>View feature profile</Button>
        <Link href={"/experiments/" + feature.provenance.experiment_id}>Source experiment</Link>
      </form>
      <InstanceProfile feature={feature} registry={registry} />
    </> : <p className="notice">{available.statuses.length
      ? "Feature coverage · " + available.statuses.map(coverageName).join(", ")
      : "No public feature artifacts for this instance."}</p>}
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
