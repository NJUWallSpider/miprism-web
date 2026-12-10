"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Empty, Fields, JsonBlock, Panel, Tiles } from "@/components/common";
import { Button } from "@/components/ui/button";
import { decimal, human, number } from "@/lib/format";
import {
  coverageName, finite, profilePath, readEvidence, SECOND, valueText,
  type EvidenceSeries, type EventPage, type Point, type ProfileDetail, type SeriesResult, type Stream,
} from "@/lib/observability";
import { LinePlot } from "./charts";

const convergence = ["bound.primal", "bound.dual"];
const work = ["work.nodes_processed", "work.nodes_open", "work.lp_iterations"];
const solverWork: Record<string, string[]> = {
  highs: ["highs.work.active_cuts", "highs.work.conflicts"],
  scip: ["scip.work.total_nodes", "scip.work.best_solutions_found"],
};
const memory = ["resource.memory_current_bytes", "resource.memory_peak_bytes"];
const cpu = ["resource.cpu_allocation_fraction"];
const cpuCores = ["resource.cpu_utilization"];
const io = ["resource.io_read_bytes", "resource.io_write_bytes"];
const oom = ["resource.oom_events", "resource.oom_kills"];
const resourceMetrics = [...memory, ...cpu, ...cpuCores, ...io, ...oom];
const tabs = ["Overview", "Timeline", "Events", "Data"] as const;
type Tab = typeof tabs[number];

function seconds(ns: number | null) { return ns == null ? "—" : decimal(ns / SECOND) + " s"; }

function phaseTitle(name: string) {
  const text = human(name);
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function Timeline({ profile }: { profile: ProfileDetail }) {
  const data = profile.observation;
  const coverageEnds = data.streams.flatMap(stream => stream.coverage_end_elapsed_ns == null ? [] : [stream.coverage_end_elapsed_ns]);
  const endNs = coverageEnds.length ? Math.max(...coverageEnds) : null;
  const duration = Math.max(1, (endNs ?? 0) / SECOND, profile.run.wall_time_s ?? 0);
  const [window, setWindow] = useState(duration);
  const [start, setStart] = useState(0);
  const [cursor, setCursor] = useState(0);
  const [scope, setScope] = useState("");
  const [source, setSource] = useState("");
  const [precision, setPrecision] = useState("");
  const [progress, setProgress] = useState<SeriesResult | null>(null);
  const [resources, setResources] = useState<SeriesResult | null>(null);
  const [cursorResult, setCursorResult] = useState<{query: string; series: EvidenceSeries[]} | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const path = profilePath(profile.public_id, profile.profile_id) + "/series?";
  const progressStream = data.streams.find(stream => stream.kind === "progress");
  const resourceStream = data.streams.find(stream => stream.kind === "resources");
  const progressEnd = progressStream?.coverage_end_elapsed_ns;
  const solver = profile.run.solver.name;
  useEffect(() => {
    const abort = new AbortController();
    const params = new URLSearchParams({from_ns: String(Math.floor(start * SECOND)), to_ns: String(Math.ceil(window * SECOND))});
    function series(stream: Stream, metrics: string[]) {
      const query = new URLSearchParams(params);
      query.set("stream", stream);
      metrics.forEach(metric => query.append("metric", metric));
      if (stream === "progress") {
        if (scope) query.set("scope", scope);
        if (source) query.set("source", source);
        if (precision) query.set("precision", precision);
      }
      return readEvidence<SeriesResult>(path + query, abort.signal);
    }
    setLoading(true);
    setError("");
    setProgress(null);
    setResources(null);
    Promise.all([
      progressStream ? series("progress", [...convergence, ...work, "gap.native", ...(solverWork[solver] ?? [])]) : Promise.resolve(null),
      resourceStream ? series("resources", resourceMetrics) : Promise.resolve(null),
    ]).then(([p, r]) => { if (!abort.signal.aborted) { setProgress(p); setResources(r); } })
      .catch(error => { if (!abort.signal.aborted) setError(error.message); })
      .finally(() => { if (!abort.signal.aborted) setLoading(false); });
    return () => abort.abort();
  }, [path, start, window, scope, source, precision, progressStream, resourceStream, solver]);
  const progressLines = progress?.series ?? [];
  const bounds = progressLines.filter(row => convergence.includes(row.metric));
  const nativeGap = progressLines.filter(line => line.metric === "gap.native");
  const workMetrics = [...work, ...(solverWork[solver] ?? [])];
  const cursorNs = Math.round(cursor * SECOND);
  const covered = progress?.coverage_end_elapsed_ns != null && cursorNs <= progress.coverage_end_elapsed_ns;
  // The server retains the last point of every series in a window ending at the cursor.
  const cursorParams = new URLSearchParams({from_ns: String(Math.floor(start * SECOND)), to_ns: String(cursorNs), max_points: "200"});
  convergence.forEach(metric => cursorParams.append("metric", metric));
  if (scope) cursorParams.set("scope", scope);
  if (source) cursorParams.set("source", source);
  if (precision) cursorParams.set("precision", precision);
  const cursorQuery = covered && bounds.some(line => line.downsampled) ? path + cursorParams : "";
  useEffect(() => {
    if (!cursorQuery) return;
    const abort = new AbortController();
    const pending = setTimeout(() => {
      readEvidence<SeriesResult>(cursorQuery, abort.signal)
        .then(result => { if (!abort.signal.aborted) setCursorResult({query: cursorQuery, series: result.series}); })
        .catch(() => { if (!abort.signal.aborted) setCursorResult({query: cursorQuery, series: []}); });
    }, 180);
    return () => { clearTimeout(pending); abort.abort(); };
  }, [cursorQuery]);
  const cursorBounds = !cursorQuery ? bounds : cursorResult?.query === cursorQuery ? cursorResult.series : [];
  const latest = (row: EvidenceSeries): Point | undefined =>
    covered ? row.points.findLast(point => point[0] <= cursorNs) : undefined;
  const globalBounds = cursorBounds.filter(line => line.scope === "global" && latest(line))
    .sort((a, b) => (latest(b)?.[0] ?? -1) - (latest(a)?.[0] ?? -1));
  const p = globalBounds.find(line => line.metric === "bound.primal");
  const matches = (line: EvidenceSeries) => p && line.scope === p.scope &&
    line.precision === p.precision && line.source === p.source && line.epoch === p.epoch && line.clock === p.clock;
  const dualBounds = globalBounds.filter(line => line.metric === "bound.dual");
  const d = dualBounds.find(matches) ?? dualBounds[0];
  const primal = p && latest(p);
  const dual = d && latest(d);
  const pv = primal ? finite(primal[2]) : null;
  const dv = dual ? finite(dual[2]) : null;
  const sense = profile.run.run.model_observation?.objective_sense;
  const commonObjective = d && matches(d) && p?.objective_space === "original" && d.objective_space === "original";
  const crossing = commonObjective && pv != null && dv != null &&
    ((sense === "minimize" && dv > pv) || (sense === "maximize" && pv > dv));
  const gap = !commonObjective || pv == null || dv == null || !["minimize", "maximize"].includes(String(sense)) || crossing
    ? null : pv === 0 ? dv === 0 ? 0 : Infinity : Math.abs(pv - dv) / Math.abs(pv);
  const coverage = profile.observation.streams.map(stream => stream.kind + " " + seconds(stream.coverage_end_elapsed_ns)).join(" · ");
  const plot = { minimum: start, maximum: window, cursor };
  function quick(end: number) {
    setStart(0);
    setWindow(Math.max(0.001, Math.min(duration, end)));
    setCursor(current => Math.min(current, end));
  }
  return <>
    <div className="toolbar">
      {progressStream && <>
        <select aria-label="Trace scope" value={scope} onChange={event => setScope(event.target.value)}>
          <option value="">All scopes</option>{["global", "solver_local"].map(key => <option key={key}>{key}</option>)}
        </select>
        <select aria-label="Trace source" value={source} onChange={event => setSource(event.target.value)}>
          <option value="">All sources</option>{progressStream.sources.map(key => <option key={key}>{key}</option>)}
        </select>
        <select aria-label="Trace precision" value={precision} onChange={event => setPrecision(event.target.value)}>
          <option value="">All precision</option><option value="native">Native</option><option value="display_rounded">Display rounded</option>
        </select>
      </>}
      <Button onClick={() => quick(10)}>10 s</Button><Button onClick={() => quick(60)}>60 s</Button>
      <Button onClick={() => quick(duration)}>Full run</Button>
      {progressEnd != null && <Button onClick={() => {
        const end = progressEnd / SECOND;
        if (end < start) setStart(0);
        if (end > window) setWindow(duration);
        setCursor(end);
      }}>Progress end</Button>}
      <label className="toolbar">From (s)<input aria-label="Window start" type="number" value={start} min={0}
        max={Math.max(0, window - 0.01)} step="any" onChange={event => {
          const next = Number(event.target.value);
          if (Number.isFinite(next) && next >= 0 && next < window) { setStart(next); setCursor(current => Math.max(next, current)); }
        }} /></label>
    </div>
    <p className="notice">Clock · {data.clock} · coverage through {coverage || "unavailable"}</p>
    <Panel title="Lifecycle">
      {data.phase_summaries.length ? <div className="phase-list">{data.phase_summaries.map((row, index) => {
        const dimension = window - start;
        const left = row.start_elapsed_ns == null ? null : Math.max(0, (row.start_elapsed_ns / SECOND - start) / dimension * 100);
        const right = row.end_elapsed_ns == null ? null : Math.min(100, (row.end_elapsed_ns / SECOND - start) / dimension * 100);
        return <div key={index} className="phase-row">
          <span>{phaseTitle(row.phase)} <small>· {row.scope} · epoch {row.epoch}{row.span_id != null && " · span " + row.span_id}</small></span>
          {left != null && right != null && right >= left ?
            <div className="phase-track" aria-label={seconds(row.start_elapsed_ns) + " to " + seconds(row.end_elapsed_ns)}>
              <i style={{left: left + "%", width: (right - left) + "%"}} />
            </div> : <small>{left == null || right == null ? "Unknown boundary" : "Outside selected window"}</small>}
          <small>{row.source} · {human(row.boundary_quality)}</small>
        </div>;
      })}</div> : <Empty>No phase boundaries were recorded.</Empty>}
    </Panel>
    <label className="time-cursor">Time cursor <strong>{decimal(cursor)} s</strong>
      <input type="range" aria-label="Time cursor" min={start} max={window} step={Math.min(0.05, window / 1000)}
        value={cursor} onChange={event => setCursor(Number(event.target.value))} />
    </label>
    <Tiles items={[["Primal (last observed)", primal ? valueText(primal[2]) : "—"],
      ["Dual (last observed)", dual ? valueText(dual[2]) : "—"],
      ["Display gap", crossing ? "Crossed bounds" : gap === Infinity ? "∞" : gap == null ? "—" : decimal(100 * gap) + "%"],
      ["Coverage end", seconds(endNs)]]} />
    {(primal || dual) && <p className="table-note">
      {primal && p && <>Primal at {seconds(primal[0])} · age {seconds(cursorNs - primal[0])} · {p.source} · {human(p.precision)}</>}
      {primal && dual && <br />}
      {dual && d && <>Dual at {seconds(dual[0])} · age {seconds(cursorNs - dual[0])} · {d.source} · {human(d.precision)}</>}
    </p>}
    {error && <p className="notice error" role="alert">{error}</p>}
    {loading && <p role="status" className="table-note">Loading observed events…</p>}
    {!loading && !error && <>
      {progressStream && <>
        <Panel title="Primal / dual convergence"><LinePlot label="Primal and dual bounds" series={bounds} {...plot} /></Panel>
        <Panel title="Search work"><LinePlot label="Observed search work"
          series={progressLines.filter(line => workMetrics.includes(line.metric))} {...plot} /></Panel>
      </>}
      {resourceStream && <div className="detail-grid">
        <Panel title="Memory · GiB"><LinePlot label="Cgroup memory" series={(resources?.series ?? []).filter(line => memory.includes(line.metric))}
          {...plot} scale={1 / 2 ** 30} compact step={false} /></Panel>
        <Panel title="CPU allocation · %"><LinePlot label="Fraction of allocated cores" series={(resources?.series ?? []).filter(line => cpu.includes(line.metric))}
          {...plot} scale={100} compact step={false} /></Panel>
      </div>}
      {nativeGap.length > 0 && <Panel title="Native solver gap · %">
        <LinePlot label="Native reported gap" series={nativeGap} {...plot} scale={100} compact />
      </Panel>}
      {resources && <details className="panel"><summary>Cgroup CPU, I/O and memory events</summary>
        <div className="detail-grid">
          <Panel title="CPU in use · cores"><LinePlot label="CPU cores in use" series={resources.series.filter(line => cpuCores.includes(line.metric))}
            {...plot} compact step={false} /></Panel>
          <Panel title="I/O · MiB"><LinePlot label="Cumulative cgroup I/O" series={resources.series.filter(line => io.includes(line.metric))}
            {...plot} scale={1 / 2 ** 20} compact /></Panel>
          <Panel title="Out-of-memory events"><LinePlot label="Cumulative cgroup out-of-memory events" series={resources.series.filter(line => oom.includes(line.metric))}
            {...plot} compact /></Panel>
        </div>
      </details>}
      {((progress?.warnings.length ?? 0) + (resources?.warnings.length ?? 0) > 0) &&
        <p className="table-note">{[...new Set([...(progress?.warnings ?? []), ...(resources?.warnings ?? [])])].map(human).join(", ")}</p>}
    </>}
  </>;
}

function Events({ profile }: {profile: ProfileDetail}) {
  const [stream, setStream] = useState<Stream>(profile.observation.streams[0]?.kind ?? "progress");
  const [cursor, setCursor] = useState<number[]>([0]);
  const [eventKind, setEventKind] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [selector, setSelector] = useState("");
  const [error, setError] = useState("");
  const [page, setPage] = useState<EventPage | null>(null);
  const path = profilePath(profile.public_id, profile.profile_id) + "/events?";
  const after = cursor.at(-1) ?? 0;
  useEffect(() => {
    const abort = new AbortController();
    const query = new URLSearchParams(selector);
    query.set("stream", stream);
    query.set("after_seq", String(after));
    query.set("limit", "50");
    setPage(null);
    setError("");
    readEvidence<EventPage>(path + query, abort.signal).then(setPage)
      .catch(error => { if (!abort.signal.aborted) setError(error.message); });
    return () => abort.abort();
  }, [path, stream, after, selector]);
  return <>
    <form className="toolbar" onSubmit={event => {
      event.preventDefault();
      const query = new URLSearchParams();
      if (eventKind) query.set("event", eventKind);
      if (from) query.set("from_ns", String(Math.round(Number(from) * SECOND)));
      if (to) query.set("to_ns", String(Math.round(Number(to) * SECOND)));
      setCursor([0]); setSelector(query.toString());
    }}>
      <select aria-label="Event stream" value={stream} onChange={event => { setStream(event.target.value as Stream); setCursor([0]); }}>
        {profile.observation.streams.map(item => <option key={item.kind}>{item.kind}</option>)}
      </select>
      <input aria-label="Event kind" placeholder="Event kind" value={eventKind} onChange={event => setEventKind(event.target.value)} />
      <input aria-label="Events from seconds" placeholder="From (s)" type="number" min="0" step="any" value={from} onChange={event => setFrom(event.target.value)} />
      <input aria-label="Events to seconds" placeholder="To (s)" type="number" min="0" step="any" value={to} onChange={event => setTo(event.target.value)} />
      <Button>Apply</Button>
    </form>
    {error ? <p className="notice error" role="alert">{error}</p> : !page ? <p role="status">Loading events…</p> :
      page.items.length ? <div className="table-wrap"><table className="table">
        <thead><tr><th>Seq</th><th>Time</th><th>Event</th><th>Phase / epoch</th><th>Source</th><th>Scope / precision</th><th>Recorded metrics</th></tr></thead>
        <tbody>{page.items.map(event => <tr key={event.seq}>
          <td>{event.seq}</td><td>{seconds(event.elapsed_ns)}</td><td>{human(event.event)}</td>
          <td>{event.phase} / {event.epoch}</td><td>{event.source}</td>
          <td>{event.scope}<small>{human(event.precision)}</small></td>
          <td><details><summary>{Object.keys(event.metrics).length} metrics</summary><JsonBlock value={event} /></details></td>
        </tr>)}</tbody>
      </table></div> : <Empty>No matching events.</Empty>}
    <div className="toolbar">
      <Button disabled={cursor.length < 2} onClick={() => setCursor(cursor.slice(0, -1))}>Previous events</Button>
      <Button disabled={!page?.next_seq} onClick={() => page?.next_seq && setCursor([...cursor, page.next_seq])}>Next events</Button>
    </div>
  </>;
}

function Overview({ profile }: {profile: ProfileDetail}) {
  return <>
    <Panel title="Observation and measurement">
      <Fields values={[
        ["Profile", profile.profile], ["Coverage", coverageName(profile.coverage)], ["Coverage reason", profile.coverage_reason],
        ["Clock", profile.observation.clock], ["Solve start", seconds(profile.observation.solve_start_elapsed_ns)],
        ["Adapter", profile.capability?.adapter], ["Execution mode", profile.capability?.mode],
        ["Solver build", profile.capability?.build_id],
        ["Binding", profile.capability && profile.capability.binding + " " + profile.capability.binding_version],
        ["Registry", profile.registry_digest], ["Profile ID", profile.profile_id],
        ["Source", profile.provenance.attribution], ["Approved sources", profile.source_count],
      ]} />
      <Link href={"/experiments/" + profile.provenance.experiment_id}>Source experiment</Link>
    </Panel>
    <Panel title="Phase statistics">
      {profile.observation.phase_summaries.length ? <div className="detail-grid">{profile.observation.phase_summaries.map((row, index) =>
        <details key={index}><summary>{phaseTitle(row.phase)} · {row.source} · {human(row.boundary_quality)}</summary>
          <Fields values={[["Scope", row.scope], ["Epoch", row.epoch], ["Span", row.span_id],
            ["Start", seconds(row.start_elapsed_ns)], ["End", seconds(row.end_elapsed_ns)], ["Native summary duration (s)", row.duration_s],
            ...Object.entries(row.metrics), ...Object.entries(row.missing_reasons)]} /></details>)}</div> :
        <Empty>No phase statistics were supplied.</Empty>}
    </Panel>
    {profile.observation.final_statistics.length > 0 && <Panel title="Final solver statistics">
      {profile.observation.final_statistics.map((entry, index) => <details key={index}>
        <summary>{entry.source} · {entry.scope}</summary><Fields values={Object.entries(entry.metrics)} /></details>)}
    </Panel>}
  </>;
}

export function RunProfile({ profile, overview }: {profile: ProfileDetail; overview: React.ReactNode}) {
  const available = profile.observation.streams.length > 0;
  const [tab, setTab] = useState<Tab>(available ? "Timeline" : "Overview");
  const path = "/api/v1" + profilePath(profile.public_id, profile.profile_id);
  return <section>
    <nav aria-label="Run profile sections" className="toolbar profile-tabs">{tabs.filter(name => available || !["Timeline", "Events"].includes(name)).map(name =>
      <Button key={name} variant={tab === name ? "active" : "outline"} aria-pressed={tab === name} onClick={() => setTab(name)}>{name}</Button>)}</nav>
    {tab === "Overview" && <><Overview profile={profile} />{overview}</>}
    {tab === "Timeline" && <Timeline profile={profile} />}
    {tab === "Events" && <Events profile={profile} />}
    {tab === "Data" && <Panel title="Coverage and downloads">
      <div className="toolbar">
        <Button asChild><a href={"/api/v1/bundles/" + profile.provenance.bundle_id + "/download"}>Download MBP package</a></Button>
        <Button asChild><a href={"/api/v1/registries/metric/" + profile.registry_digest + "?download=true"}>Metric registry</a></Button>
      </div>
      {profile.observation.streams.map(stream => <details key={stream.kind} open>
        <summary>{stream.kind}</summary><Fields values={[
          ["Clock", stream.clock], ["Coverage end", seconds(stream.coverage_end_elapsed_ns)], ["Records", number(stream.records)],
          ["Observed", number(stream.observed_count)], ["Coalesced", number(stream.coalesced_count)],
          ["Dropped", number(stream.dropped_count)], ["Skipped", number(stream.skipped_count)], ["Truncated", stream.truncated],
        ]} /><Button asChild><a href={path + "/download?stream=" + stream.kind}>Download {stream.kind} JSONL</a></Button>
      </details>)}
      <details><summary>Recorded profile and missing reasons</summary><JsonBlock value={profile.observation} /></details>
    </Panel>}
  </section>;
}
