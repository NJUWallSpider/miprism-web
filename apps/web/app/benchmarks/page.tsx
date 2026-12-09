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
    const [summary, runs, facets] = await Promise.all([
      api<{ published_runs: number; experiments: number; instances: number; cpus: number }>("/summary"),
      api<RunPage>("/runs?" + params),
      api<Facets>("/facets?" + new URLSearchParams({ view: params.get("view") || "primary" })),
    ]);
    return <>
      <Heading title="Community Benchmarks">Real-world optimization performance across models, solvers and hardware.</Heading>
      <Tiles items={[
        ["Published runs", number(summary.published_runs)], ["Experiments", number(summary.experiments)],
        ["Instances", number(summary.instances)], ["CPU models", number(summary.cpus)],
      ]} />
      <Benchmarks key={params.toString()} query={params.toString()} result={runs} facets={facets} />
    </>;
  } catch (error) {
    if (!(error instanceof ApiError && error.status === 422)) throw error;
    return <><Heading title="Community Benchmarks" /><p className="notice error">{error.message} <a href="/benchmarks">Clear filters</a></p></>;
  }
}
