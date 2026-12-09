import Link from "next/link";
import { Empty, Heading, Pager } from "@/components/common";
import { api } from "@/lib/api";
import { day, number, pageNumber } from "@/lib/format";
import type { Experiment, PageResult, SearchParams } from "@/lib/types";

export const metadata = { title: "Experiments" };

export default async function Experiments({ searchParams }: { searchParams: Promise<SearchParams> }) {
  const page = pageNumber((await searchParams).page);
  const data = await api<PageResult<Experiment>>("/experiments?page=" + page);
  return <><Heading title="Experiments">Frozen plans, published snapshots and attempt history.</Heading>
    {data.items.length ? <div className="table-wrap"><table className="table"><thead><tr>
      <th>Experiment</th><th>Task coverage</th><th>Attempts</th><th>Pending tasks</th><th>Last published</th>
    </tr></thead><tbody>{data.items.map((row) => <tr key={row.id}>
      <td><Link href={"/experiments/" + row.id}>{row.experiment.label || row.experiment.experiment_id}</Link>
        {row.experiment.custom_suite && <small>{row.experiment.custom_suite.name}</small>}
        <small>{row.experiment.producer.name} {row.experiment.producer.version}</small></td>
      <td>{number(row.attempted)} / {number(row.planned)}<span className="bars" aria-hidden="true">
        <b style={{ width: 100 * row.attempted / row.planned + "%" }} /></span></td>
      <td>{number(row.attempts)}</td><td>{number(row.pending)}</td><td>{day(row.last_published)}</td>
    </tr>)}</tbody></table></div> : <Empty>Published experiments will appear here.</Empty>}
    <Pager previous={page > 1 ? "/experiments?page=" + (page - 1) : undefined}
      next={data.has_more ? "/experiments?page=" + (page + 1) : undefined}>Page {page}</Pager>
  </>;
}
