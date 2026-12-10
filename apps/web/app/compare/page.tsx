import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { Empty, Heading, Status } from "@/components/common";
import { CompareTimeline, PhaseComparison, type Alignment } from "@/components/observability/compare-timeline";
import { Button } from "@/components/ui/button";
import { api, ApiError } from "@/lib/api";
import { decimal, display, gap, gib, solver } from "@/lib/format";
import { coverageName, profilePath, type ProfileDetail, type ProfileItem } from "@/lib/observability";
import type { RunDetail, SearchParams } from "@/lib/types";

export const metadata = { title: "Compare" };
const axes = ["solver", "threads", "hardware", "parameters", "observation"] as const;
type Axis = typeof axes[number];
type Condition = { label: string; read: (run: RunDetail) => unknown; axis?: Axis };

const conditions: Condition[] = [
  {label: "Model SHA-256", read: (run) => run.instance.id},
  {label: "Objective sense", read: (run) => run.run.model_observation?.objective_sense},
  {label: "Common assessment target", read: (run) => run.assessment.target.relative},
  {label: "Solver", axis: "solver", read: (run) => solver(run.solver.name)},
  {label: "Actual solver version", axis: "solver", read: (run) => run.solver.version},
  {label: "Solver build", axis: "solver", read: (run) => run.configuration.solver.build_id},
  {label: "Requested threads", axis: "threads", read: (run) => run.threads},
  {label: "Allocated CPU count", axis: "threads", read: (run) => (run.run.actual.cpu_ids as number[] | undefined)?.length},
  {label: "CPU", axis: "hardware", read: (run) => run.cpu},
  {label: "Host RAM (GiB)", axis: "hardware", read: (run) => run.ram_bytes == null ? null : gib(run.ram_bytes)},
  {label: "Machine architecture", axis: "hardware", read: (run) => run.environment.architecture},
  {label: "Kernel", axis: "hardware", read: (run) => run.environment.kernel},
  {label: "Virtualization", axis: "hardware", read: (run) => run.environment.virtualization},
  {label: "Available physical cores", axis: "hardware", read: (run) => run.environment.available_physical_cores},
  {label: "CPU policy", read: (run) => run.configuration.request.cpu_policy},
  {label: "NUMA policy", read: (run) => run.configuration.request.numa_policy},
  {label: "Seed", read: (run) => run.configuration.request.seed},
  {label: "Solver limit (s)", read: (run) => run.configuration.request.solver_time_limit_s},
  {label: "Actual wall limit (s)", read: (run) => run.run.actual.wall_limit_s},
  {label: "Actual memory limit (GiB)", read: (run) => run.run.actual.memory_limit_bytes == null
    ? null : gib(run.run.actual.memory_limit_bytes as number)},
  {label: "Requested gap", axis: "parameters", read: (run) => run.configuration.request.relative_gap},
  {label: "Native overrides", axis: "parameters", read: (run) => run.configuration.native_overrides},
  {label: "Actual parameters", axis: "parameters", read: (run) => run.run.actual.applied_parameters},
  {label: "Operating system", read: (run) => run.environment.os},
  {label: "Execution engine", read: (run) => run.environment.execution_engine},
  {label: "Container", read: (run) => run.run.actual.container},
  {label: "Model loading", read: (run) => run.run.actual.model_loading},
  {label: "Remote solving", read: (run) => run.run.actual.remote_solving},
  {label: "Concurrent jobs at start", read: (run) => run.run.actual.active_jobs_at_start},
];

function canonical(value: unknown): string {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    return JSON.stringify(Object.entries(value).sort(([a], [b]) => a.localeCompare(b))
      .map(([key, item]) => [key, canonical(item)]));
  }
  return JSON.stringify(value ?? null);
}

export default async function Compare({ searchParams }: { searchParams: Promise<SearchParams> }) {
  const query = await searchParams;
  const ids = typeof query.ids === "string" ? [...new Set(query.ids.split(","))]
    .filter((id) => /^[\da-f-]{36}$/.test(id)).slice(0, 4) : [];
  const axis = axes.find((candidate) => candidate === query.axis) || "solver";
  const alignment: Alignment = query.alignment === "solve" || query.alignment === "normalized" ? query.alignment : "executor";
  if (ids.length < 2) return <><Heading title="Compare runs" /><Empty>Select two to four runs in <Link href="/benchmarks">Benchmarks</Link>.</Empty></>;
  let runs: RunDetail[];
  let lists: {items: ProfileItem[]}[];
  let selected: (ProfileDetail | null)[];
  try {
    lists = await Promise.all(ids.map(id => api<{items: ProfileItem[]}>("/runs/" + id + "/profiles")));
    selected = await Promise.all(ids.map((id, index) => {
      const key = query["p_" + id];
      if (key === "l0") return Promise.resolve(null);
      const profile = typeof key === "string" && /^[a-f0-9-]{36}$/i.test(key) ? key : lists[index].items[0]?.profile_id;
      return profile ? api<ProfileDetail>(profilePath(id, profile)) : Promise.resolve(null);
    }));
    runs = await Promise.all(ids.map((id, index) => selected[index]?.run ?? api<RunDetail>("/runs/" + id)));
  } catch (error) {
    if (!(error instanceof ApiError && [404, 422].includes(error.status))) throw error;
    return <><Heading title="Compare runs" /><Empty>A selected record is unavailable. Choose published runs in <Link href="/benchmarks">Benchmarks</Link>.</Empty></>;
  }
  const matrix = conditions.map((condition) => {
    const values = runs.map(condition.read);
    return {...condition, values, differs: new Set(values.map(canonical)).size > 1,
      incomplete: values.some((value) => value == null || value === "unknown")};
  });
  const observations = selected.map(profile => profile?.profile ?? "legacy");
  const mixed = new Set(observations).size > 1;
  const issues = matrix.filter(condition => condition.axis !== axis &&
    !(axis === "solver" && ["Native overrides", "Actual parameters"].includes(condition.label)) &&
    (condition.differs || condition.incomplete));
  const comparable = !issues.length && alignment !== "normalized" && (!mixed || axis === "observation") &&
    runs.every(run => run.reported_target_met && run.wall_time_s && run.wall_time_s > 0);
  const choices = Object.fromEntries(ids.map((id, index) => ["p_" + id, selected[index]?.profile_id ?? "l0"]));
  return <>
    <Link href="/benchmarks" className="back"><ArrowLeft size={13} />Benchmarks</Link>
    <Heading title={"Compare " + runs.length + " runs"}>Differences in recorded conditions are highlighted.</Heading>
    <div className="toolbar"><small>Comparison axis</small>{axes.map((value) => <Link className={"button " + (value === axis ? "button-active" : "button-outline")}
      href={"/compare?" + new URLSearchParams({ ids: ids.join(","), axis: value, alignment, ...choices })} key={value}>{value}</Link>)}</div>
    <form className="toolbar" action="/compare">
      <input type="hidden" name="ids" value={ids.join(",")} /><input type="hidden" name="axis" value={axis} />
      {ids.map((id, index) => <label className="form-field" key={id}>{solver(runs[index].solver.name)} · {id.slice(0, 6)}
        <select name={"p_" + id} aria-label={"Profile for " + id.slice(0, 6)} defaultValue={choices["p_" + id]}>
          <option value="l0">L0 measurements</option>
          {(!lists[index].items.some(item => item.profile_id === choices["p_" + id]) && selected[index]
            ? [selected[index], ...lists[index].items] : lists[index].items).map(item =>
            <option key={item.profile_id} value={item.profile_id}>{item.profile} · {coverageName(item.coverage)} · {item.profile_id.slice(0, 8)}</option>)}
        </select>
      </label>)}
      <label className="form-field">Time alignment<select name="alignment" defaultValue={alignment}>
        <option value="executor">Executor seconds</option><option value="solve">Since solve start</option>
        <option value="normalized">Normalized coverage</option>
      </select></label><Button>Apply profiles</Button>
    </form>
    <div className="notice"><strong>{comparable ? "Matched reported conditions" : "Exploratory comparison"}</strong>
      <p>{issues.length
        ? "Differences or unknown values outside the selected axis: " + issues.map((item) => item.label).join(", ") + "."
        : comparable ? "Time ratios use the first selected run as the baseline and describe only these recorded attempts."
          : "The selected runs need measured wall time and a shared reported target met for a time ratio."}</p>
    </div>
    <div className="table-wrap" tabIndex={0}><table className="table"><thead><tr><th>Condition</th>
      {runs.map((run) => <th key={run.public_id}><Link href={"/runs/" + run.public_id}>{run.instance.name} · {solver(run.solver.name)}</Link>
        <small>{run.public_id.slice(0, 8)}</small></th>)}</tr></thead>
      <tbody>{matrix.map((line) => <tr key={line.label} className={line.differs ? "different" : undefined}>
        <td>{line.label}{line.differs && <small>Different</small>}</td>
        {line.values.map((value, index) => <td key={runs[index].public_id}>{display(value)}</td>)}
      </tr>)}
      <tr><td>Status</td>{runs.map((run) => <td key={run.public_id}><Status value={run.status} /></td>)}</tr>
      <tr><td>Wall (s)</td>{runs.map((run) => <td key={run.public_id}>{decimal(run.wall_time_s)}</td>)}</tr>
      <tr><td>Peak (GiB)</td>{runs.map((run) => <td key={run.public_id}>{gib(run.peak_memory_bytes)}</td>)}</tr>
      <tr><td>Gap</td>{runs.map((run) => <td key={run.public_id}>{gap(run.gap)}</td>)}</tr>
      <tr><td>Observability / coverage</td>{selected.map((profile, index) => <td key={ids[index]}>
        {profile ? profile.profile + " · " + coverageName(profile.coverage) : "L0"}
        {profile && <small>{profile.capability?.mode} · {profile.capability?.binding} {profile.capability?.binding_version}</small>}</td>)}</tr>
      <tr><td>Metric registry / clock</td>{selected.map((profile, index) => <td key={ids[index]}>
        {profile?.registry_digest ?? "—"}{profile && <small>{profile.observation.clock}</small>}</td>)}</tr>
      <tr><td>Feature artifact</td>{selected.map((profile, index) => <td key={ids[index]}>
        {profile?.feature_id ? <Link href={"/instances/" + encodeURIComponent(profile.instance_id) + "?feature=" + encodeURIComponent(profile.feature_id)}>
          Model profile</Link> : coverageName(profile?.feature_status ?? "legacy")}</td>)}</tr>
      {comparable && <tr><td>Wall time / first run</td>{runs.map((run) => <td key={run.public_id}>
        {decimal(run.wall_time_s! / runs[0].wall_time_s!)}×</td>)}</tr>}
      </tbody></table></div>
    <PhaseComparison selected={selected} />
    <CompareTimeline selected={selected.filter((item): item is ProfileDetail => item !== null)} alignment={alignment} />
  </>;
}
