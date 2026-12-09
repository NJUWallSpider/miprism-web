import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { Empty, Heading, Status } from "@/components/common";
import { api, ApiError } from "@/lib/api";
import { decimal, display, gap, gib, solver } from "@/lib/format";
import type { RunDetail, SearchParams } from "@/lib/types";

export const metadata = { title: "Compare" };
const axes = ["solver", "threads", "hardware", "parameters"] as const;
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
  if (ids.length < 2) return <><Heading title="Compare runs" /><Empty>Select two to four runs in <Link href="/benchmarks">Benchmarks</Link>.</Empty></>;
  let runs: RunDetail[];
  try {
    runs = await Promise.all(ids.map((id) => api<RunDetail>("/runs/" + id)));
  } catch (error) {
    if (!(error instanceof ApiError && [404, 422].includes(error.status))) throw error;
    return <><Heading title="Compare runs" /><Empty>A selected record is unavailable. Choose published runs in <Link href="/benchmarks">Benchmarks</Link>.</Empty></>;
  }
  const matrix = conditions.map((condition) => {
    const values = runs.map(condition.read);
    return {...condition, values, differs: new Set(values.map(canonical)).size > 1,
      incomplete: values.some((value) => value == null || value === "unknown")};
  });
  const issues = matrix.filter((condition) => condition.axis !== axis && (condition.differs || condition.incomplete));
  const comparable = !issues.length && runs.every((run) => run.reported_target_met && run.wall_time_s && run.wall_time_s > 0);
  return <>
    <Link href="/benchmarks" className="back"><ArrowLeft size={13} />Benchmarks</Link>
    <Heading title={"Compare " + runs.length + " runs"}>Differences in recorded conditions are highlighted.</Heading>
    <div className="toolbar"><small>Comparison axis</small>{axes.map((value) => <Link className={"button " + (value === axis ? "button-active" : "button-outline")}
      href={"/compare?" + new URLSearchParams({ ids: ids.join(","), axis: value })} key={value}>{value}</Link>)}</div>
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
      {comparable && <tr><td>Wall time / first run</td>{runs.map((run) => <td key={run.public_id}>
        {decimal(run.wall_time_s! / runs[0].wall_time_s!)}×</td>)}</tr>}
      </tbody></table></div>
  </>;
}
