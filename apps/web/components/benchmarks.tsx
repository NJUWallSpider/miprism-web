"use client";

import {
  createColumnHelper, flexRender, getCoreRowModel, useReactTable,
} from "@tanstack/react-table";
import { ArrowDown, ArrowUp, Download, SlidersHorizontal } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useState } from "react";
import { Empty, Pager, Status } from "@/components/common";
import { Button } from "@/components/ui/button";
import { cpuLabel, decimal, gap, gib, human, number, shortDate, solver } from "@/lib/format";
import { coverageName } from "@/lib/observability";
import type { Facets, RunPage, RunSummary } from "@/lib/types";

const column = createColumnHelper<RunSummary>();
const sortFields: Record<string, string> = { instance: "instance", wall: "wall", peak: "peak", gap: "gap", published: "published" };
const browseControls = [["suite", "Suite"], ["solver", "Solver"], ["cpu", "CPU"], ["threads", "Threads"], ["status", "Status"]];
const advanced = [
  ["min_rows", "Min rows"], ["max_rows", "Max rows"], ["min_cols", "Min columns"], ["max_cols", "Max columns"],
  ["min_nnz", "Min nonzeros"], ["max_nnz", "Max nonzeros"], ["min_ram", "Min host RAM (GiB)"],
  ["max_ram", "Max host RAM (GiB)"], ["max_time_limit", "Max solver limit (s)"],
  ["max_wall_limit", "Max wall limit (s)"], ["max_memory_limit", "Max memory limit (GiB)"],
  ["max_target_gap", "Max requested gap (fraction)"], ["seed", "Requested seed"], ["config_id", "Configuration ID"],
  ["l1_min", "L1 minimum"], ["l1_max", "L1 maximum"], ["l2_min", "L2 minimum"], ["l2_max", "L2 maximum"],
];
const qualityControls = [["feature_status", "L1 coverage"], ["coverage", "L2 coverage"],
  ["obs_profile", "Observation profile"], ["mode", "Execution mode"], ["feature_registry", "Feature registry"],
  ["reader_build", "Reader build"], ["metric_registry", "Metric registry"], ["source", "Source"], ["scope", "Scope"]];
const metrics = {
  l1: ["size.density", "vars.binary.fraction", "degree.row_nnz.p50", "degree.col_nnz.p99",
    "graph.components", "matrix.abs_nonzero_coef.max"],
  l2: ["search_nodes", "lp_iterations", "presolve_ns", "root_ns", "first_incumbent_ns", "first_target_ns"],
};

function runLink(row: RunSummary) { return "/runs/" + row.public_id + (row.profile_id ? "?profile=" + row.profile_id : ""); }

const fields = [
  column.accessor((row) => row.instance.name, {
    id: "instance", header: "Instance", cell: ({ row, getValue }) => <Link href={runLink(row.original)}>{getValue()}</Link>,
  }),
  column.display({ id: "size", header: "Rows / Cols", cell: ({ row }) =>
    <span title={"Nonzeros " + number(row.original.nnz)}>{number(row.original.rows)} / {number(row.original.cols)}</span>,
  }),
  column.accessor("solver", { header: "Solver", cell: ({ getValue }) =>
    <>{solver(getValue().name)}<small>{getValue().version ?? "Unknown version"}</small></>,
  }),
  column.accessor("cpu", { header: "CPU / RAM", cell: ({ row }) =>
    <><span title={row.original.cpu || undefined}>{row.original.cpu ? cpuLabel(row.original.cpu) : "—"}</span>
      <small>{row.original.ram_bytes == null ? "—" : gib(row.original.ram_bytes) + " GiB"}</small></>,
  }),
  column.accessor("threads", { header: "Threads", cell: ({ getValue }) => number(getValue()) }),
  column.accessor("wall_time_s", { id: "wall", header: "Wall (s)", cell: ({ getValue }) => decimal(getValue()) }),
  column.accessor("peak_memory_bytes", { id: "peak", header: "Peak (GiB)", cell: ({ getValue }) => gib(getValue()) }),
  column.accessor("gap", { header: "Gap", cell: ({ getValue }) => gap(getValue()) }),
  column.accessor("status", { header: "Status", cell: ({ getValue }) => <Status value={getValue()} /> }),
  column.accessor("feature_status", { header: "L1", cell: ({ getValue }) => coverageName(getValue() ?? "legacy") }),
  column.accessor("coverage", { header: "L2", cell: ({ getValue, row }) =>
    <Link href={runLink(row.original)} title={row.original.obs_profile ?? undefined}>{coverageName(getValue() ?? "legacy")}</Link> }),
  column.accessor("published_at", { id: "published", header: "Published", cell: ({ getValue }) =>
    <time dateTime={getValue()} title={getValue()}>{shortDate(getValue())}</time>,
  }),
];

export function Benchmarks({ result, facets, query }: { result: RunPage; facets: Facets; query: string }) {
  const router = useRouter();
  const params = new URLSearchParams(query);
  const [selected, setSelected] = useState<string[]>([]);
  const [selectedProfiles, setSelectedProfiles] = useState<Record<string, string>>({});
  const [showAdvanced, setShowAdvanced] = useState(
    advanced.some(([key]) => params.has(key)) ||
    ["include_unknown", "version", "container", "target_met", "l1_metric", "l2_metric", ...qualityControls.map(([key]) => key)].some(key => params.has(key)),
  );
  const [pending, setPending] = useState(false);

  useEffect(() => {
    try {
      const stored: unknown = JSON.parse(sessionStorage.getItem("miprism-compare") || "[]");
      if (Array.isArray(stored)) setSelected(stored.filter((id) => typeof id === "string").slice(0, 4));
      const variants = JSON.parse(sessionStorage.getItem("miprism-compare-profiles") || "{}");
      if (typeof variants === "object" && variants) setSelectedProfiles(variants);
    } catch { /* storage is optional */ }
  }, []);

  function toggle(id: string, profile?: string | null) {
    const ids = selected.includes(id) ? selected.filter((item) => item !== id) : [...selected, id].slice(0, 4);
    const profiles = {...selectedProfiles};
    if (profile && ids.includes(id)) profiles[id] = profile; else delete profiles[id];
    setSelected(ids);
    setSelectedProfiles(profiles);
    try {
      sessionStorage.setItem("miprism-compare", JSON.stringify(ids));
      sessionStorage.setItem("miprism-compare-profiles", JSON.stringify(profiles));
    } catch { /* storage is optional */ }
  }

  function url(key: string, value?: string) {
    const destination = new URLSearchParams(query);
    if (key !== "cursor") destination.delete("cursor");
    if (value) destination.set(key, value); else destination.delete(key);
    return "/benchmarks?" + destination;
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const output = new URLSearchParams();
    for (const [key, value] of new FormData(event.currentTarget)) {
      if (typeof value === "string" && value.trim()) output.set(key, value.trim());
    }
    for (const name of ["sort", "view", "limit", "profile_mode", "profile_id", "instance"]) {
      const current = params.get(name);
      if (current) output.set(name, current);
    }
    if (!showAdvanced) {
      for (const key of [...advanced.map(([item]) => item), ...qualityControls.map(([key]) => key),
        "version", "container", "target_met", "include_unknown", "l1_metric", "l2_metric"]) {
        const value = params.get(key);
        if (value) output.set(key, value);
      }
    }
    if (output.get("q") === params.get("q") && output.toString() === params.toString()) return;
    setPending(true);
    router.push("/benchmarks?" + output);
  }

  const sort = params.get("sort") || "published_desc";
  const table = useReactTable({
    data: result.items, columns: [
      column.display({ id: "pick", header: "Pick", cell: ({ row }) => {
        const item = row.original;
        const checked = selected.includes(item.public_id);
        return <input type="checkbox" aria-label={"Compare " + item.instance.name + " run " + item.public_id.slice(0, 8)}
          checked={checked} disabled={!checked && selected.length >= 4} onChange={() => toggle(item.public_id, item.profile_id)} />;
      } }),
      ...fields,
    ],
    getRowId: (row) => row.public_id + "/" + (row.profile_id ?? row.experiment_id),
    getCoreRowModel: getCoreRowModel(),
    manualPagination: true, manualFiltering: true, manualSorting: true,
  });
  const exportParams = new URLSearchParams(query);
  exportParams.delete("cursor");
  const compareParams = new URLSearchParams({ids: selected.join(",")});
  for (const id of selected) if (selectedProfiles[id]) compareParams.set("p_" + id, selectedProfiles[id]);
  const optionLabel = (key: string, value: string | number) =>
    key === "solver" ? solver(String(value)) : key === "cpu" ? cpuLabel(String(value)) : human(String(value));

  function dropdown(key: string, label: string) {
    const current = params.get(key) || "";
    const values = facets[key] || [];
    return <select key={key} name={key} aria-label={label} defaultValue={current} title={label}>
      <option value="">All {label === "CPU" ? label + "s" : label.toLowerCase() + (key === "status" ? "es" : key === "threads" ? "" : "s")}</option>
      {current && !values.some((item) => String(item.value) === current) && <option value={current}>{optionLabel(key, current)}</option>}
      {values.map(({ value, count, label }) => {
        const repeated = label && values.some((item) => item.value !== value && item.label === label);
        const name = repeated ? label + " · " + String(value).slice(10, 18) : label ?? optionLabel(key, value);
        return <option key={value} value={value}>{name} ({count})</option>;
      })}
    </select>;
  }

  return <>
    <form onSubmit={submit}>
      <div className="toolbar benchmark-filters">
        <input className="search" type="search" name="q" aria-label="Search instances" placeholder="Search all instances…" defaultValue={params.get("q") || ""} />
        {browseControls.map(([key, label]) => dropdown(key, label))}
        <Button type="button" variant={showAdvanced ? "active" : "outline"} aria-expanded={showAdvanced} onClick={() => setShowAdvanced(!showAdvanced)}><SlidersHorizontal size={13} />Advanced</Button>
        <Button type="submit" disabled={pending}>{pending ? "Applying…" : "Apply"}</Button>
      </div>
      {showAdvanced && <div className="advanced">
        {advanced.map(([key, label]) => <label className="form-field" key={key}>{label}<input
          name={key} defaultValue={params.get(key) || ""}
          type={key === "config_id" ? "text" : "number"} min={key.startsWith("l1_") ? undefined : "0"}
          step={key.startsWith("l1_") || key.startsWith("max_") || key.endsWith("_ram") ? "any" : "1"} /></label>)}
        {qualityControls.map(([key, label]) => <label className="form-field" key={key}>{label}{dropdown(key, label)}</label>)}
        {Object.entries(metrics).map(([level, keys]) => <label className="form-field" key={level}>{level.toUpperCase()} metric
          <select name={level + "_metric"} defaultValue={params.get(level + "_metric") || ""}>
            <option value="">Select metric</option>{keys.map(key => <option key={key}>{key}</option>)}
          </select></label>)}
        <label className="form-field">Actual solver version{dropdown("version", "Versions")}</label>
        <label className="form-field">Container<select name="container" defaultValue={params.get("container") || ""}>
          <option value="">All</option><option value="true">Yes</option><option value="false">No</option></select></label>
        <label className="form-field">Reported target met<select name="target_met" defaultValue={params.get("target_met") || ""}>
          <option value="">All</option><option value="true">Yes</option><option value="false">No</option></select></label>
        <label className="check-label"><input type="checkbox" name="include_unknown" value="true" defaultChecked={params.get("include_unknown") === "true"} /> Include unknown in ranges</label>
      </div>}
    </form>
    <div className="toolbar">
      <small>Attempt view</small>
      {[["primary", "Primary"], ["latest", "Latest"], ["all", "All"]].map(([id, title]) =>
        <Button key={id} asChild variant={result.view === id ? "active" : "outline"}>
          <Link href={url("view", id === "primary" ? undefined : id)}>{title}</Link>
        </Button>)}
      <span className="spacer" />
      <Button asChild><Link href={url("profile_mode", params.get("profile_mode") === "all" ? undefined : "all")}>
        {params.get("profile_mode") === "all" ? "One profile per run" : "All profiles"}</Link></Button>
      <Button asChild><Link href="/benchmarks">Clear filters</Link></Button>
      <Button asChild><a href={"/api/v1/observability/exports/csv?" + exportParams}><Download size={13} />Export CSV</a></Button>
      <Button asChild><a href={"/api/v1/observability/exports/jsonl?" + exportParams}>JSONL</a></Button>
      {selected.length >= 2 ? <Button asChild variant="primary"><Link href={"/compare?" + compareParams}>
        Compare ({selected.length})</Link></Button> : <Button variant="primary" disabled>Compare ({selected.length})</Button>}
      {selected.length > 0 && <button className="sort muted" aria-label="Clear comparison" onClick={() => {
        setSelected([]);
        try { sessionStorage.removeItem("miprism-compare"); } catch { /* storage is optional */ }
      }}>×</button>}
    </div>
    <p className="table-note">Primary shows the first attempt per planned task. Gap uses {result.assessment_version}. Solver reported.</p>
    {result.items.length ? <div className="table-wrap" tabIndex={0} aria-label="Benchmark runs">
      <table className="table run-table">
        <thead>{table.getHeaderGroups().map((group) => <tr key={group.id}>
          {group.headers.map((header) => {
            const id = header.column.id;
            const field = sortFields[id];
            const sorted = field && sort.startsWith(field + "_");
            const down = sort.endsWith("desc");
            const align = ["size", "threads", "wall", "peak", "gap"].includes(id);
            return <th key={header.id} className={align ? "right" : undefined}
              aria-sort={sorted ? (down ? "descending" : "ascending") : undefined}>
              {field ? <Link className="sort" href={url("sort", field + "_" + (sorted && !down ? "desc" : "asc"))}>
                {flexRender(header.column.columnDef.header, header.getContext())}
                {sorted && (down ? <ArrowDown size={12}/> : <ArrowUp size={12}/>)}
              </Link> : flexRender(header.column.columnDef.header, header.getContext())}
            </th>;
          })}
        </tr>)}</thead>
        <tbody>{table.getRowModel().rows.map((row) => <tr key={row.id} className={selected.includes(row.original.public_id) ? "picked" : undefined}>
          {row.getVisibleCells().map((cell) => <td key={cell.id} className={
            ["size", "threads", "wall", "peak", "gap"].includes(cell.column.id) ? "right" : undefined}>
            {flexRender(cell.column.columnDef.cell, cell.getContext())}
          </td>)}
        </tr>)}</tbody>
      </table>
    </div> : <Empty>No published runs match these filters.</Empty>}
    <Pager previous={result.previous_cursor ? url("cursor", result.previous_cursor) : undefined}
      next={result.next_cursor ? url("cursor", result.next_cursor) : undefined}>
      {result.items.length} {result.items.length === 1 ? "run" : "runs"} on this page
    </Pager>
  </>;
}
