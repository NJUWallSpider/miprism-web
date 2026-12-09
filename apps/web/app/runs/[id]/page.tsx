import { ArrowLeft, Download } from "lucide-react";
import Link from "next/link";
import { Empty, Fields, Heading, JsonBlock, Panel, Status, Tiles } from "@/components/common";
import { Button } from "@/components/ui/button";
import { detail } from "@/lib/api";
import { day, decimal, gap, gib, human, solver } from "@/lib/format";
import type { RunDetail } from "@/lib/types";

export const metadata = { title: "Run detail" };

export default async function Run({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const item = await detail<RunDetail>("/runs/" + encodeURIComponent(id));
  const { run, task, configuration, environment, assessment } = item;
  return <>
    <Link href="/benchmarks" className="back"><ArrowLeft size={13} />Benchmarks</Link>
    <Heading title={item.instance.name} action={<Button asChild><a href={"/api/v1/runs/" + id + "/download"}>
      <Download size={14} />Run JSON</a></Button>}>
      {solver(item.solver.name)} {item.solver.version ?? "· unknown version"} · {item.cpu ?? "Unknown CPU"} · {item.threads} requested threads · Published {day(item.published_at)}
    </Heading>
    <div className="toolbar"><Status value={item.status} /><span className="status neutral">Solver reported</span>
      <Link href={"/experiments/" + item.experiment_id}>View experiment</Link>
      <Link href={"/instances/" + encodeURIComponent(item.instance.id)}>View instance</Link>
    </div>
    <Tiles items={[
      ["Wall time (s)", decimal(item.wall_time_s)], ["CPU time (s)", decimal(run.measurement.cpu_time_s)],
      ["Peak memory (GiB)", gib(item.peak_memory_bytes)], ["Canonical gap", gap(assessment.gap)],
    ]} />
    <div className="detail-grid">
      <Panel title="Model and planned configuration"><Fields values={[
        ["Model SHA-256", item.instance.id], ["Model format", item.instance_payload.input_format],
        ["Model observation source", run.model_observation?.source], ["Rows", item.rows], ["Columns", item.cols],
        ["Nonzeros", item.nnz], ["Objective sense", run.model_observation?.objective_sense],
        ["Configuration ID", configuration.config_id], ["Planned solver version", configuration.solver.version],
        ["Requested threads", item.threads], ["Seed", configuration.request.seed],
        ["Solver limit (s)", configuration.request.solver_time_limit_s],
        ["Wall limit (s)", configuration.request.wall_limit_s],
        ["Memory limit (GiB)", gib(configuration.request.memory_limit_bytes as number | null)],
        ["Requested relative gap", configuration.request.relative_gap],
        ["Task / repetition / attempt", [task.task_id, task.repetition, item.attempt_no].join(" / ")],
      ]} /></Panel>
      <Panel title="Environment and execution"><Fields values={[
        ["CPU", item.cpu], ["Host RAM (GiB)", gib(item.ram_bytes)], ["OS", environment.os],
        ["Architecture", environment.architecture], ["Kernel", environment.kernel],
        ["BenchExec", environment.execution_engine], ["Allocated CPU IDs", run.actual.cpu_ids],
        ["Concurrent jobs at start", run.actual.active_jobs_at_start], ["Container", run.actual.container],
        ["Model loading", run.actual.model_loading], ["Outcome", run.execution.outcome],
        ["Termination reason", run.execution.termination_reason], ["Phase", run.execution.phase],
        ["Native status", run.result?.native_status], ["Solver runtime (s)", run.result?.solver_runtime_s],
        ["Native relative gap", run.result?.native_relative_gap],
        ["Primal bound", run.result?.primal_bound], ["Dual bound", run.result?.dual_bound],
        ["Started (UTC)", run.started_at], ["Finalized (UTC)", run.finalized_at],
      ]} /></Panel>
    </div>
    <Panel title="Assessment"><Fields values={[
      ["Method", assessment.version], ["Relative target", assessment.target.relative],
      ["Reported target met", assessment.reported_target_met], ["Absolute gap", assessment.absolute_gap],
      ["Assessment notes", assessment.flags.length ? assessment.flags.map(human).join(", ") : null],
      ["Research exclusions", assessment.research_exclusions.length ? assessment.research_exclusions.map(human).join(", ") : null],
    ]} /></Panel>
    <Panel title="Recorded parameters and environment">
      <JsonBlock value={{ configuration, actual: run.actual, environment, missing_reasons: run.missing_reasons }} />
    </Panel>
    <Panel title="Task history">
      {item.history.length ? <div className="table-wrap"><table className="table"><thead><tr>
        <th>Attempt</th><th>Status</th><th>Wall (s)</th><th>Gap</th><th>Published</th>
      </tr></thead><tbody>{item.history.map((entry) => <tr key={entry.public_id}>
        <td><Link href={"/runs/" + entry.public_id}>{entry.attempt_no}</Link></td><td><Status value={entry.status} /></td>
        <td>{decimal(entry.wall_time_s)}</td><td>{gap(entry.gap)}</td><td>{day(entry.published_at)}</td>
      </tr>)}</tbody></table></div> : <Empty>No published attempts.</Empty>}
    </Panel>
  </>;
}
