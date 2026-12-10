import { Download } from "lucide-react";
import { Empty, Heading, Panel, Status } from "@/components/common";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { day, number } from "@/lib/format";
import type { Dataset, PageResult } from "@/lib/types";

export const metadata = { title: "Datasets" };

export default async function Datasets() {
  const releases = await api<PageResult<Dataset>>("/datasets");
  return <>
    <Heading title="Datasets">Versioned benchmark releases with provenance and file checksums.</Heading>
    <Panel title="Live exports">
      <p>Download the latest public collection or apply filters from Benchmarks before exporting.</p>
      <div className="toolbar"><Button asChild><a href="/api/v1/observability/exports/csv?view=all"><Download size={14} />CSV</a></Button>
        <Button asChild><a href="/api/v1/observability/exports/jsonl?view=all"><Download size={14} />JSONL</a></Button></div>
    </Panel>
    {releases.items.length ? releases.items.map((version) => <Panel title={version.version} key={version.version}>
      <p>{number(version.counts.benchmark_runs ?? version.counts.runs)} observations · MBP {(version.protocol_versions ?? [version.protocol_version]).join(", ")} · {version.assessment_version} · {day(version.generated_at)}
        {version.format === "typed-parquet-v1" && " · Typed Parquet"}</p>
      <p><a href={version.license}>CC BY 4.0</a> · SHA-256 <span className="mono">{version.archive_sha256}</span></p>
      <div className="toolbar">
        {version.withdrawn_at ? <><Status value="withdrawn" /><span className="muted">{day(version.withdrawn_at)}</span></>
          : <Button variant="primary" asChild><a href={"/api/v1/datasets/" + version.version + "/download"}><Download size={14} />Dataset ZIP</a></Button>}
        <Button asChild><a href={"/api/v1/datasets/" + version.version}>Manifest JSON</a></Button>
      </div>
    </Panel>) : <Empty>Fixed datasets will appear here when released.</Empty>}
  </>;
}
