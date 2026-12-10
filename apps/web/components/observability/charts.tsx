"use client";

import dynamic from "next/dynamic";
import { Empty } from "@/components/common";
import { finite, SECOND, type EvidenceSeries } from "@/lib/observability";

const Chart = dynamic(() => import("./chart"), { ssr: false, loading: () => <p className="table-note">Loading chart…</p> });
const colors = ["#5d51c3", "#17857b", "#ae7836", "#894878", "#476fa3", "#6b7467"];
const metricNames: Record<string, string> = {
  "bound.primal": "Primal", "bound.dual": "Dual", "gap.native": "Native gap",
  "work.nodes_processed": "Processed nodes", "work.nodes_open": "Open nodes", "work.lp_iterations": "LP iterations",
  "resource.memory_current_bytes": "Cgroup memory", "resource.memory_peak_bytes": "Cgroup peak",
  "resource.cpu_allocation_fraction": "Fraction of allocated CPU", "resource.cpu_utilization": "Cores used",
  "resource.io_read_bytes": "Bytes read", "resource.io_write_bytes": "Bytes written",
  "resource.oom_events": "OOM events", "resource.oom_kills": "OOM kills",
  "highs.work.active_cuts": "Active cuts", "highs.work.conflicts": "Conflicts",
  "scip.work.total_nodes": "SCIP total nodes", "scip.work.best_solutions_found": "Best solutions found",
};

export interface Curve extends EvidenceSeries {
  label?: string;
  offset?: number;
  divisor?: number;
}

export function LinePlot({ label, series, minimum = 0, maximum, cursor, scale = 1, compact = false,
  step = true, axisLabel = "s" }: {
  label: string; series: Curve[]; minimum?: number; maximum: number; cursor: number; scale?: number;
  compact?: boolean; step?: boolean; axisLabel?: string;
}) {
  if (!series.length) return <Empty>No observations for this window.</Empty>;
  const single = series.length === 1;
  const option = {
    animation: false, color: colors, aria: { enabled: true },
    grid: { left: 78, right: 24, top: 28, bottom: single ? 40 : 73 },
    legend: single ? undefined : { type: "scroll", bottom: 2, textStyle: { fontSize: 11 } },
    tooltip: { trigger: "axis", axisPointer: { type: "cross" }, confine: true },
    xAxis: { type: "value", min: minimum, max: Math.max(minimum + 0.000001, maximum),
      axisLabel: { formatter: (v: number) => v.toLocaleString("en", { maximumFractionDigits: 2 }) + axisLabel } },
    yAxis: { type: "value", scale: true, splitLine: { lineStyle: { color: "#dbe3ef" } } },
    series: series.map((line, index) => ({
      name: [line.label, metricNames[line.metric] ?? line.metric, line.source, line.scope,
        line.precision, line.epoch ? "epoch " + line.epoch : ""].filter(Boolean).join(" · "),
      type: "line", step: step ? "end" : false, connectNulls: false, symbolSize: 4,
      showSymbol: line.points.length < 200,
      data: line.points.map(point => {
        const value = finite(point[2]);
        return [(point[0] - (line.offset ?? 0)) / (line.divisor ?? SECOND), value == null ? null : value * scale];
      }),
      markLine: index === 0 ? { silent: true, symbol: "none", label: { show: false },
        lineStyle: { type: "dashed", color: "#50617b" }, data: [{ xAxis: cursor }] } : undefined,
    })),
  };
  return <><Chart label={label} option={option} compact={compact} />
    {series.some(line => line.downsampled) && <p className="table-note">Display points are reduced. Download the raw stream for every record.</p>}
  </>;
}

export function Bars({ label, labels, counts }: { label: string; labels: string[]; counts: number[] }) {
  return <Chart label={label} compact option={{
    animation: false, color: colors, aria: {enabled: true},
    grid: {left: 50, right: 10, top: 24, bottom: 63},
    tooltip: {trigger: "axis", confine: true},
    xAxis: {type: "category", data: labels, axisLabel: {rotate: 36, fontSize: 10}},
    yAxis: {type: "value"}, series: [{type: "bar", name: "Count", data: counts, barMaxWidth: 48,
      itemStyle: {borderRadius: [3, 3, 0, 0]}}],
  }} />;
}
