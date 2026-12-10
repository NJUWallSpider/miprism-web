"use client";

import { useState } from "react";
import { Fields, Panel, Tiles } from "@/components/common";
import { Button } from "@/components/ui/button";
import { display, gib, human, number } from "@/lib/format";
import { coverageName, featurePath, type FeatureDetail, type FeatureRegistry, type Histogram } from "@/lib/observability";
import { Bars } from "./charts";

const palette = ["#5d51c3", "#1a8578", "#8796aa", "#ae7836", "#894878", "#476fa3"];

function histogramRows(key: string, value: Histogram, registry: FeatureRegistry) {
  const category = key === "vars.types" ? registry.variable_type_order :
    key === "class.labels" ? registry.constraint_label_order : null;
  const rows = value.counts.map((count, i) => ({
    label: category ? human(category[i]) : i === value.edges.length - 1
      ? "≥ " + value.edges[i] : "[" + value.edges[i] + ", " + value.edges[i + 1] + ")",
    count,
  }));
  if (value.overflow) rows.unshift({label: "< " + value.edges[0], count: value.overflow});
  return rows;
}

export function InstanceProfile({ feature, registry }: { feature: FeatureDetail; registry: FeatureRegistry }) {
  const artifact = feature.artifact;
  const [query, setQuery] = useState("");
  const [group, setGroup] = useState("");
  const [limit, setLimit] = useState(30);
  const variables = artifact.distributions["vars.types"];
  const sizes = ["size.rows", "size.cols", "size.nnz"] as const;
  const degree = artifact.distributions["degree.row_nnz"];
  const keys = Object.keys(registry.fields);
  const groups = [...new Set(keys.map(key => key.split(".")[0]))];
  const filtered = keys.filter(key => key.toLowerCase().includes(query.trim().toLowerCase()) &&
    (!group || key.startsWith(group + ".")));
  const variableRows = variables ? histogramRows("vars.types", variables, registry).filter(row => row.count > 0) : [];
  const total = variableRows.reduce((n, row) => n + row.count, 0);
  const degreeRows = degree ? histogramRows("degree.row_nnz", degree, registry) : [];
  const samples = Object.entries(artifact.approximation);
  const path = "/api/v1" + featurePath(feature.instance_id, feature.feature_id);
  return <>
    <div className="toolbar">
      <Button asChild><a href={path + "?download=true"}>Download feature JSON</a></Button>
      <Button asChild><a href={"/api/v1/registries/feature/" + feature.registry_digest + "?download=true"}>Feature registry</a></Button>
    </div>
    <Tiles items={[
      ...sizes.map((key, i): [string, string] => [["Rows", "Columns", "Nonzeros"][i], number(artifact.features[key] as number | null)]),
      ["L1 status", coverageName(feature.status)],
    ]} />
    {artifact.reason && <p className="notice">{human(artifact.reason)}</p>}
    <div className="detail-grid">
      <Panel title="Variable composition">
        {total > 0 && <>
          <div className="composition" role="img" aria-label={variableRows.map(row => row.label + " " + number(row.count)).join(", ")}>
            {variableRows.map((row, index) => {
              const share = 100 * row.count / total;
              return <span key={row.label} style={{ width: share + "%", background: palette[index % palette.length] }}
                title={row.label + " · " + number(row.count)}>{share >= 9 ? share.toFixed(0) + "%" : ""}</span>;
            })}
          </div>
          <p className="chart-legend">{variableRows.map((row, i) =>
            <span key={row.label}><i style={{background: palette[i % palette.length]}} />{row.label} · {number(row.count)}</span>)}</p>
        </>}
        {degreeRows.length > 0 && <><h3>Row degree histogram</h3><Bars label="Row degree histogram"
          labels={degreeRows.map(row => row.label)} counts={degreeRows.map(row => row.count)} /></>}
        {!total && !degreeRows.length && <p className="table-note">No variable or degree distribution was recorded.</p>}
      </Panel>
      <Panel title="Structure & numerics"><Fields values={[
        ["Connected components", artifact.features["graph.components"]],
        ["Density", artifact.features["size.density"]],
        ["Largest row component fraction", artifact.features["graph.largest_row_fraction"]],
        ["Repeated structural row groups", artifact.features["repeat.row.structural.groups"]],
        ["Largest absolute nonzero coefficient", artifact.features["matrix.abs_nonzero_coef.max"]],
        ["Feature specification", feature.spec], ["Reader", feature.reader.name + " " + feature.reader.version],
        ["Reader build", feature.reader.build_id], ["Configuration", feature.config_id],
        ["Extracted (UTC)", feature.extracted_at], ["Feature wall time (s)", artifact.measurement.wall_time_s],
        ["Feature CPU time (s)", artifact.measurement.cpu_time_s],
        ["Feature peak memory (GiB)", gib(artifact.measurement.peak_memory_bytes)],
        ["Feature ID", feature.feature_id], ["Registry", feature.registry_digest],
      ]} /></Panel>
    </div>
    {Object.entries(artifact.distributions).filter(([key]) => !["degree.row_nnz", "vars.types"].includes(key)).length > 0 &&
      <Panel title="Distributions">
        <div className="detail-grid">
          {Object.entries(artifact.distributions).filter(([key]) => !["degree.row_nnz", "vars.types"].includes(key)).map(([key, value]) => {
            const rows = histogramRows(key, value, registry);
            return <details key={key}><summary>{key}</summary><Bars label={key} labels={rows.map(row => row.label)}
              counts={rows.map(row => row.count)} /></details>;
          })}
        </div>
        {samples.length > 0 && <details><summary>Quantile populations and approximation</summary><div className="table-wrap"><table className="table">
          <thead><tr><th>Metric</th><th>Method</th><th>Sample</th><th>Population</th><th>Approximate</th></tr></thead>
          <tbody>{samples.map(([key, value]) => <tr key={key}><td>{key}</td><td>{human(value.method)}</td>
            <td>{number(value.sample_count)}</td><td>{number(value.total_count)}</td><td>{display(value.approximate)}</td></tr>)}</tbody>
        </table></div></details>}
      </Panel>}
    <div className="toolbar">
      <input className="search" type="search" aria-label="Search feature keys" placeholder="Search feature keys…" value={query}
        onChange={event => { setQuery(event.target.value); setLimit(30); }} />
      <select aria-label="Feature group" value={group} onChange={event => { setGroup(event.target.value); setLimit(30); }}>
        <option value="">All groups</option>{groups.map(key => <option key={key}>{key}</option>)}
      </select><span className="muted">{number(filtered.length)} registered fields</span>
    </div>
    <div className="table-wrap"><table className="table feature-table">
      <thead><tr><th>Metric key</th><th>Value</th><th>Unit</th><th>Evidence</th></tr></thead>
      <tbody>{filtered.slice(0, limit).map(key => {
        const observed = artifact.features[key];
        const evidence = artifact.missing_reasons[key] ?? (observed == null ? artifact.reason ?? "Unavailable" : "Native feature");
        return <tr key={key}><td title={registry.fields[key].population}><code>{key}</code></td>
          <td>{display(observed)}</td><td>{registry.fields[key].unit}</td><td>{human(evidence)}</td></tr>;
      })}</tbody>
    </table></div>
    {filtered.length > limit && <div className="toolbar"><Button onClick={() => setLimit(limit + 30)}>Show more fields</Button></div>}
  </>;
}
