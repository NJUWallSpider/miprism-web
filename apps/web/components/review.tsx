"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { Empty, Fields, JsonBlock, Panel, Status } from "@/components/common";
import { Button } from "@/components/ui/button";
import { body, browserApi } from "@/lib/browser-api";
import type { Document, Receipt } from "@/lib/types";

export interface ReviewItem extends Receipt {
  attempted: number;
  duplicates: number;
  cross_account_conflict: boolean;
  history: { state: string; reason: string | null; created_at: string }[];
  manifest: Document;
}

export function ReviewPanel({ items, csrf, view }: { items: ReviewItem[]; csrf: string; view: string }) {
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const router = useRouter();

  async function mutate(event: FormEvent<HTMLFormElement>, path: string) {
    event.preventDefault();
    const values = new FormData(event.currentTarget, (event.nativeEvent as SubmitEvent).submitter);
    const github = values.get("github_id");
    const payload = github ? { github_id: Number(github) } : {
      state: values.get("state"), reason: values.get("reason"),
    };
    setBusy(true);
    setStatus("");
    try {
      await browserApi(path, csrf, body(payload));
      setStatus(github ? "Invitation recorded." : "Review recorded.");
      router.refresh();
    } catch (error) { setStatus((error as Error).message); }
    finally { setBusy(false); }
  }

  return <>
    <Panel title="Invite a contributor">
      <form className="toolbar" onSubmit={(event) => mutate(event, "/admin/invitations")}>
        <input type="number" name="github_id" aria-label="GitHub numeric user ID" placeholder="GitHub numeric user ID" min={1} required />
        <Button disabled={busy}>Invite</Button>
      </form>
    </Panel>
    <div className="toolbar">{["pending_review", "published", "rejected", "withdrawn"].map((state) =>
      <Button asChild variant={view === state ? "active" : "outline"} key={state}>
        <Link href={"/admin/review?state=" + state}>{state.replaceAll("_", " ")}</Link>
      </Button>)}</div>
    {status && <p className="notice" role="status">{status}</p>}
    {items.length ? items.map((item) => <Panel key={item.receipt_id} title={item.label || "MBP snapshot"}>
      <div className="toolbar"><Status value={item.publication_state} />
        {item.cross_account_conflict && <span className="status warn">Overlapping experiment with different contents</span>}</div>
      <Fields values={[
        ["Suite", item.custom_suite?.name ?? null],
        ["Bundle ID", item.bundle_id], ["Received (UTC)", item.received_at], ["Attribution", item.attribution],
        ["Attempted / planned", item.attempted + "/" + item.accepted.tasks], ["Attempts", item.accepted.runs],
        ["Environments", item.accepted.environments], ["Already published observations", item.duplicates],
      ]} />
      {item.package_summary && <Fields values={[
        ["Protocol", "MBP " + item.protocol_version], ["L1 features", item.package_summary.features],
        ["L2 coverage", item.package_summary.coverage], ["Disclosure", item.package_summary.disclosure],
        ["Trace sources", item.package_summary.sources.join(", ")], ["Counter scopes", item.package_summary.scopes.join(", ")],
        ["Terminal outcomes", item.package_summary.outcomes], ["Compressed index bytes", item.package_summary.index_bytes],
        ["Compressed block bytes", item.package_summary.blob_bytes], ["Expanded block bytes", item.package_summary.expanded_bytes],
      ]} />}
      {item.package_summary && <details><summary>Frozen observation capabilities</summary><JsonBlock value={item.package_summary.observation_plan} /></details>}
      <details><summary>Manifest and review history</summary><JsonBlock value={{manifest: item.manifest, history: item.history}} /></details>
      {item.publication_state !== "rejected" && <form className="toolbar" onSubmit={(event) => mutate(event, "/admin/receipts/" + item.receipt_id)}>
        <input className="search" name="reason" aria-label="Review reason" maxLength={400} placeholder="Reason for rejection or withdrawal" />
        {["pending_review", "withdrawn"].includes(item.publication_state) &&
          <Button disabled={busy} type="submit" name="state" value="published" variant="primary">Approve</Button>}
        {item.publication_state === "pending_review" &&
          <Button disabled={busy} type="submit" name="state" value="rejected">Reject</Button>}
        {item.publication_state === "published" &&
          <Button disabled={busy} type="submit" name="state" value="withdrawn">Withdraw</Button>}
      </form>}
    </Panel>) : <Empty>No receipts in this queue.</Empty>}
  </>;
}
