"use client";

import { useEffect, useState } from "react";
import { Empty, Panel } from "@/components/common";
import { coverageName, readEvidence, profilePath, SECOND, type ProfileDetail, type SeriesResult } from "@/lib/observability";
import { LinePlot, type Curve } from "./charts";

export type Alignment = "executor" | "solve" | "normalized";
const metrics = ["bound.primal", "bound.dual", "work.nodes_processed", "work.lp_iterations"];

export function CompareTimeline({ selected, alignment }: { selected: ProfileDetail[]; alignment: Alignment }) {
  const [curves, setCurves] = useState<Curve[]>([]);
  const [error, setError] = useState("");
  const data = selected.filter(item => item.observation.streams.some(stream => stream.kind === "progress" &&
    stream.clock === "executor_monotonic_ns" && stream.coverage_end_elapsed_ns != null) &&
    (alignment !== "solve" || item.observation.solve_start_elapsed_ns != null));
  const signature = data.map(item => item.profile_id).join(",");
  const limits = data.map(profile => {
    const endpoint = profile.observation.streams.find(stream => stream.kind === "progress")?.coverage_end_elapsed_ns ?? 0;
    const offset = alignment === "solve" ? profile.observation.solve_start_elapsed_ns ?? 0 : 0;
    return { endpoint, offset, divisor: alignment === "normalized" ? Math.max(1, endpoint) : SECOND };
  });
  const max = Math.max(alignment === "normalized" ? 1 : 0.000001, ...limits.map(item => (item.endpoint - item.offset) / item.divisor));
  const [cursor, setCursor] = useState(0);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (!data.length) return;
    const abort = new AbortController();
    setLoading(true); setError(""); setCurves([]);
    Promise.all(data.map((profile, index) => {
      const { endpoint, offset, divisor } = limits[index];
      const query = new URLSearchParams({stream: "progress", from_ns: String(offset), to_ns: String(Math.max(offset, endpoint))});
      metrics.forEach(metric => query.append("metric", metric));
      return readEvidence<SeriesResult>(profilePath(profile.public_id, profile.profile_id) + "/series?" + query, abort.signal)
        .then(result => result.series.map(line => ({...line, label: profile.run.solver.name + " " + profile.profile_id.slice(0, 6), offset, divisor})));
    })).then(result => { if (!abort.signal.aborted) setCurves(result.flat()); })
      .catch(error => { if (!abort.signal.aborted) setError(error.message); })
      .finally(() => { if (!abort.signal.aborted) setLoading(false); });
    return () => abort.abort();
    // The identity and alignment bind the immutable inputs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature, alignment]);
  return <Panel title="Synchronized trajectories">
    <p className="table-note">{alignment === "normalized" ? "Exploratory · time divided by the observed coverage end."
      : alignment === "solve" ? "Time from recorded solve start." : "Executor elapsed time."}</p>
    {selected.length > data.length && <p className="table-note">Only profiles with progress on the selected clock can be aligned.</p>}
    {!data.length ? <Empty>No compatible progress observations for these profiles.</Empty> : <>
      <label className="time-cursor">Time cursor <strong>{Math.min(cursor, max).toFixed(2)}</strong>
        <input aria-label="Comparison time cursor" type="range" min="0" max={max} step={max / 1000} value={Math.min(cursor, max)}
          onChange={event => setCursor(Number(event.target.value))} /></label>
      {loading ? <p role="status">Loading trajectories…</p> : error ? <p className="notice error" role="alert">{error}</p> : <>
        <h3>Primal / dual convergence</h3><LinePlot series={curves.filter(line => line.metric.startsWith("bound."))}
          label="Compared primal and dual bounds" maximum={max} cursor={cursor} axisLabel={alignment === "normalized" ? "" : "s"} />
        <h3>Search work</h3><LinePlot series={curves.filter(line => line.metric.startsWith("work."))}
          label="Compared search work" maximum={max} cursor={cursor} axisLabel={alignment === "normalized" ? "" : "s"} />
      </>}
    </>}
  </Panel>;
}

export function PhaseComparison({ selected }: { selected: (ProfileDetail | null)[] }) {
  return <Panel title="Phase and coverage comparison"><div className="table-wrap"><table className="table">
    <thead><tr><th>Evidence</th><th>Profile</th><th>Phase</th><th>Scope / epoch</th><th>Start / end (s)</th><th>Reported duration (s)</th></tr></thead>
    <tbody>{selected.flatMap((profile, index) => profile?.observation.phase_summaries.length ?
      profile.observation.phase_summaries.map((phase, n) => <tr key={index + "-" + n}>
        <td>{phase.source}<small>{phase.boundary_quality}</small></td><td>{profile.profile_id.slice(0, 8)}</td>
        <td>{phase.phase}</td><td>{phase.scope} / {phase.epoch}</td>
        <td>{phase.start_elapsed_ns == null ? "—" : (phase.start_elapsed_ns / SECOND).toFixed(3)} / {phase.end_elapsed_ns == null ? "—" : (phase.end_elapsed_ns / SECOND).toFixed(3)}</td>
        <td>{phase.duration_s ?? "—"}</td></tr>) :
      [<tr key={index}><td>{coverageName(profile?.coverage ?? "legacy")}</td><td>{profile?.profile_id.slice(0, 8) ?? "—"}</td>
        <td colSpan={4}>No phase summary</td></tr>])}</tbody>
  </table></div></Panel>;
}
