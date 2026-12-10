"""Versioned research fields derived from published evidence."""

from miprism.protocol.chunks import chunk_name, read_chunk
from miprism.protocol.registries import METRIC_FIELDS

from miprism_web.assessment import TARGET, assess

EXECUTOR = "executor_monotonic_ns"


def phase_duration(observation, name):
    phases = [phase for phase in observation.phase_summaries if phase.phase == name]
    if len(phases) != 1 or observation.clock != EXECUTOR:
        return None
    phase = phases[0]
    if (phase.boundary_quality not in {"observed_event", "log_parsed"}
            or phase.start_elapsed_ns is None or phase.end_elapsed_ns is None):
        return None
    return phase.end_elapsed_ns - phase.start_elapsed_ns


def target_met(primal, dual, sense):
    if primal is None or dual is None or sense not in {"minimize", "maximize"}:
        return False
    if primal.kind != "finite" or dual.kind != "finite":
        return False
    p, d = primal.value, dual.value
    delta = p - d if sense == "minimize" else d - p
    return delta >= 0 and delta <= float(TARGET) * abs(p)


def derive(package, contents, limit):
    runs = {item.run_id: item for item in package.snapshot.runs}
    configs = {item.config_id: item for item in package.snapshot.configurations}
    modes = {(item.solver, item.threads): item.mode for item in package.observation_plan.capabilities}
    output = {}
    for obs in package.observations:
        run = runs[obs.run_id]
        task = package.snapshot.tasks[run.task_id - 1]
        config = configs[task.config_id]
        final = run.result
        sense = run.model_observation.objective_sense if run.model_observation else "unknown"
        sources, scopes, names = set(), set(), set()
        incumbent = target = None
        for stream in obs.streams:
            sources.update(stream.sources)
            for ref in stream.chunks:
                for event in read_chunk(contents(chunk_name(ref.sha256), limit), ref, obs.run_id, stream.kind):
                    scopes.add(event.scope)
                    names.update(event.metrics)
                    if stream.kind != "progress" or stream.clock != EXECUTOR or event.scope != "global":
                        continue
                    primal, dual = event.metrics.get("bound.primal"), event.metrics.get("bound.dual")
                    if incumbent is None and primal and primal.kind == "finite":
                        incumbent = event.elapsed_ns
                    if target is None and event.precision == "native" and target_met(primal, dual, sense):
                        target = event.elapsed_ns
        durations = {name + "_ns": phase_duration(obs, name) for name in ("presolve", "root")}
        native = {}
        for stats in obs.final_statistics:
            if stats.scope == "global":
                for key in ("work.nodes_processed", "work.lp_iterations"):
                    if key in stats.metrics and METRIC_FIELDS[key]["type"] == "uint":
                        native[key] = stats.metrics[key]
        assessment = assess(run)
        outcome = run.execution.outcome
        time_limited = outcome == "wall_timeout" or (final and final.status == "time_limit")
        end = next((stream.coverage_end_elapsed_ns for stream in obs.streams if stream.kind == "progress"), None)
        wall = run.measurement.wall_time_s
        followed_to_end = (end is not None and wall is not None and obs.solve_start_elapsed_ns is not None
                           and end / 1e9 >= wall)
        if target is not None:
            time_to_target = "observed"
        elif time_limited and followed_to_end and assessment["reported_target_met"] is not True:
            time_to_target = "right_censored"
        elif outcome != "returned" or (final and final.status in {"infeasible", "unbounded", "infeasible_or_unbounded"}):
            time_to_target = "competing_event"
        else:
            time_to_target = "unavailable"
        output[obs.run_id] = {
            **durations,
            "mode": modes[(config.solver.name, config.request.threads)],
            "evidence": final.evidence if final else None,
            "reported_problem_resolved": final.status in {"optimal", "infeasible", "unbounded"} if final else None,
            "reported_gap_target_met": assessment["reported_target_met"],
            "first_incumbent_ns": incumbent, "first_target_ns": target, "time_to_target": time_to_target,
            "solve_start_ns": obs.solve_start_elapsed_ns, "progress_coverage_end_ns": end,
            "search_nodes": native.get("work.nodes_processed"), "lp_iterations": native.get("work.lp_iterations"),
            "sources": sorted(sources), "scopes": sorted(scopes),
            "has_bounds": {"bound.primal", "bound.dual"} <= names,
            "has_resources": any(name.startswith("resource.") for name in names),
            "has_presolve": any(row.phase == "presolve" for row in obs.phase_summaries),
            "has_root": any(row.phase == "root" for row in obs.phase_summaries),
        }
    return output
