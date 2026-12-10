import Link from "next/link";
import { ArrowLeft, Download } from "lucide-react";
import { Empty, Heading, JsonBlock, Pager, Panel, Status, Tiles } from "@/components/common";
import { Button } from "@/components/ui/button";
import { detail } from "@/lib/api";
import { day, human, number, pageNumber, solver } from "@/lib/format";
import { coverageName } from "@/lib/observability";
import type { ExperimentDetail, PageResult, SearchParams, Task } from "@/lib/types";

export const metadata = { title: "Experiment detail" };

export default async function Experiment({ params, searchParams }: { params: Promise<{ id: string }>; searchParams: Promise<SearchParams> }) {
  const { id } = await params;
  const page = pageNumber((await searchParams).page);
  const url = "/experiments/" + encodeURIComponent(id);
  const [data, tasks] = await Promise.all([
    detail<ExperimentDetail>(url), detail<PageResult<Task>>(url + "/tasks?page=" + page),
  ]);
  const suite = data.experiment.custom_suite;
  return <>
    <Link href="/experiments" className="back"><ArrowLeft size={13} />Experiments</Link>
    <Heading title={data.experiment.label || data.experiment.experiment_id}>
      {data.experiment.producer.name} {data.experiment.producer.version} · First published {day(data.first_published)} · Last published {day(data.last_published)}
    </Heading>
    {suite && <p>Suite <Link href={"/benchmarks?suite=community-" + suite.manifest_digest.slice(7)}>{suite.name}</Link></p>}
    <Tiles items={[
      ["Planned tasks", number(data.planned)], ["Attempted tasks", number(data.attempted)],
      ["Terminal attempts", number(data.attempts)], ["Not attempted", number(data.pending)],
    ]} />
    <p className="table-note">Attempted coverage {data.attempted}/{data.planned} tasks · Returned {data.returned}/{data.attempts} attempts ·
      Target met {data.target_met}/{data.attempts} attempts · {data.retries} retries</p>
    <Panel title="Observation coverage">
      <p className="table-note">L1 · {data.planned_instances} planned unique instances</p>
      <div className="toolbar">{Object.entries(data.feature_coverage).map(([state, count]) =>
        <span key={state} className="status neutral">{coverageName(state)} · {count}</span>)}
        {!Object.keys(data.feature_coverage).length && <span className="muted">No published feature artifacts or declarations</span>}</div>
      <p className="table-note">L2 · {data.attempts} published attempts</p>
      <div className="toolbar">{Object.entries(data.profile_coverage).map(([state, count]) =>
        <span key={state} className="status neutral">{coverageName(state)} · {count}</span>)}</div>
    </Panel>
    <Panel title="Complete task plan">
      <div className="table-wrap"><table className="table"><thead><tr>
        <th>Task</th><th>Instance</th><th>Solver</th><th>Threads</th><th>Repetition</th><th>Attempts</th>
      </tr></thead><tbody>{tasks.items.map((row) => <tr key={row.task.task_id}>
        <td>{row.task.task_id}</td><td><Link href={"/instances/" + encodeURIComponent(row.task.instance_id)}>{row.name}</Link></td>
        <td>{solver(row.configuration.solver.name)}</td><td>{String(row.configuration.request.threads)}</td>
        <td>{row.task.repetition}</td><td>{row.attempts.length ? row.attempts.map((attempt) =>
          <div key={attempt.public_id}><Link href={"/runs/" + attempt.public_id}>#{attempt.attempt_no}</Link> <Status value={attempt.status} /></div>)
          : <span className="status neutral">Not attempted</span>}</td>
      </tr>)}</tbody></table></div>
      <Pager previous={page > 1 ? url + "?page=" + (page - 1) : undefined}
        next={tasks.has_more ? url + "?page=" + (page + 1) : undefined}>Page {page}</Pager>
    </Panel>
    <Panel title="Outcomes"><div className="toolbar">{Object.entries(data.outcomes).map(([status, count]) =>
      <span key={status} className="status neutral">{human(status)} · {count}</span>)}</div></Panel>
    <Panel title="Published snapshots">
      {data.snapshots.length ? <div className="table-wrap"><table className="table"><thead><tr>
        <th>Bundle ID</th><th>Contributor</th><th>Attempts</th><th>Published</th><th>Download</th>
      </tr></thead><tbody>{data.snapshots.map((item) => <tr key={item.bundle_id}>
        <td className="mono" title={item.bundle_id}>{item.bundle_id.slice(0, 25)}…</td><td>{item.attribution}</td><td>{item.runs}</td>
        <td>{day(item.published_at)}</td><td><Button asChild>
          <a href={"/api/v1/bundles/" + encodeURIComponent(item.bundle_id) + "/download"}><Download size={13} />{item.protocol_version === "1.2" ? "MBP 1.2 package" : "MBP ZIP"}</a>
        </Button></td>
      </tr>)}</tbody></table></div> : <Empty>No public snapshots.</Empty>}
    </Panel>
    <Panel title="Public configurations and environments">
      <details><summary>View recorded objects</summary><JsonBlock value={{configurations: data.configurations, environments: data.environments}} /></details>
    </Panel>
  </>;
}
