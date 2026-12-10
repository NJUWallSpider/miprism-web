import { Benchmarks } from "@/components/benchmarks";
import { Heading, Tiles } from "@/components/common";
import { api, ApiError } from "@/lib/api";
import { number, search } from "@/lib/format";
import type { Facets, RunPage, SearchParams } from "@/lib/types";

export const metadata = { title: "Benchmarks" };
export const dynamic = "force-dynamic";

export default async function Page({ searchParams }: { searchParams: Promise<SearchParams> }) {
  const params = search(await searchParams);
  try {
    const facetParams = new URLSearchParams(params);
    facetParams.delete("cursor");
    const [summary, runs, facets] = await Promise.all([
      api<{ published_runs: number; attempts: number; planned_tasks: number; feature_instances: number;
        profiled_runs: number }>("/observability/summary"),
      api<RunPage>("/observability/runs?" + params),
      api<Facets>("/observability/facets?" + facetParams),
    ]);
    return <>
      <Heading title="Community Benchmarks">Real-world optimization performance across models, solvers and hardware.</Heading>
      <Tiles items={[
        ["Published runs", number(summary.published_runs)], ["Planned tasks", number(summary.planned_tasks)],
        ["Published attempts", number(summary.attempts)], ["L1 instances", number(summary.feature_instances)],
        ["L2 runs", number(summary.profiled_runs)],
      ]} />
      <Benchmarks key={params.toString()} query={params.toString()} result={runs} facets={facets} />
    </>;
  } catch (error) {
    if (!(error instanceof ApiError && error.status === 422)) throw error;
    return <><Heading title="Community Benchmarks" /><p className="notice error">{error.message} <a href="/benchmarks">Clear filters</a></p></>;
  }
}
