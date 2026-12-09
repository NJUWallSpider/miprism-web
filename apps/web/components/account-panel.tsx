"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { Empty, Panel, Status } from "@/components/common";
import { Button } from "@/components/ui/button";
import { body, browserApi } from "@/lib/browser-api";
import { day } from "@/lib/format";
import type { Account, Receipt } from "@/lib/types";

export interface SavedToken {
  id: string;
  label: string;
  created_at: string;
  expires_at: string;
  revoked_at: string | null;
}

export function AccountPanel({ account, receipts, tokens }: { account: Account; receipts: Receipt[]; tokens: SavedToken[] }) {
  const router = useRouter();
  const [notice, setNotice] = useState("");
  const [shown, setShown] = useState("");
  const [busy, setBusy] = useState(false);
  const [withdrawing, setWithdrawing] = useState("");

  async function action(operation: () => Promise<void>) {
    setBusy(true);
    setNotice("");
    try { await operation(); }
    catch (error) { setNotice((error as Error).message); }
    finally { setBusy(false); }
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const label = String(new FormData(event.currentTarget).get("label") || "");
    await action(async () => {
      const response = await browserApi<{ token: string }>("/account/tokens", account.csrf_token, body({ label }));
      setShown(response.token);
      router.refresh();
    });
  }

  async function setAttribution(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = String(new FormData(event.currentTarget).get("name") || "");
    await action(async () => {
      await browserApi("/account/attribution", account.csrf_token, body({ name: name.trim() || null }, "PUT"));
      setNotice("Attribution saved for future submissions.");
      router.refresh();
    });
  }

  return <>
    <div className="toolbar">
      {account.can_contribute && <Button asChild variant="primary"><Link href="/contribute">New contribution</Link></Button>}
      {account.admin && <Button asChild><Link href="/admin/review">Review queue</Link></Button>}
      <Button disabled={busy} onClick={() => action(async () => {
        // Read the response without following its HTML redirect.
        const result = await fetch("/api/v1/auth/logout", {
          method: "POST", headers: {"X-CSRF-Token": account.csrf_token}, redirect: "manual",
        });
        if (result.type !== "opaqueredirect" && !result.ok) throw new Error("Sign-out failed.");
        window.location.assign("/");
      })}>Sign out</Button>
    </div>
    {notice && <p className="notice" role="status">{notice}</p>}
    {!account.can_contribute ? <Empty>This account is awaiting an invitation.</Empty> : <>
      <Panel title="My uploads">
        {receipts.length ? <div className="table-wrap"><table className="table"><thead><tr>
          <th>Bundle</th><th>Submitted</th><th>Attempts</th><th>Status</th><th>Action</th>
        </tr></thead><tbody>{receipts.map((receipt) => <tr key={receipt.receipt_id}>
          <td>{receipt.experiment_url ? <a href={receipt.experiment_url}>{receipt.label || receipt.bundle_id.slice(0, 25)}</a>
            : receipt.label || receipt.bundle_id.slice(0, 25)}<small className="mono" title={receipt.bundle_id}>{receipt.bundle_id.slice(0, 24)}…</small></td>
          <td>{day(receipt.received_at)}</td><td>{receipt.accepted.runs}</td><td><Status value={receipt.publication_state} /></td>
          <td>{["published", "pending_review"].includes(receipt.publication_state) && (withdrawing === receipt.receipt_id
            ? <div className="toolbar"><Button disabled={busy} onClick={() => action(async () => {
              await browserApi("/account/receipts/" + receipt.receipt_id + "/withdraw", account.csrf_token, body({}));
              setWithdrawing(""); router.refresh();
            })}>Confirm withdrawal</Button><Button onClick={() => setWithdrawing("")}>Cancel</Button></div>
            : <Button onClick={() => setWithdrawing(receipt.receipt_id)}>Withdraw</Button>)}</td>
        </tr>)}</tbody></table></div> : <Empty>No submitted snapshots.</Empty>}
      </Panel>
      <Panel title="Attribution">
        <form className="toolbar" onSubmit={setAttribution}>
          <input name="name" aria-label="Public attribution" maxLength={80} placeholder="Anonymous" defaultValue={account.attribution || ""} />
          <Button disabled={busy}>Save</Button>
        </form>
      </Panel>
      <Panel title="Publish tokens">
        <form className="toolbar" onSubmit={create}>
          <input required name="label" aria-label="Token name" maxLength={80} placeholder="Token name, e.g. Lab workstation" />
          <Button variant="primary" disabled={busy}>Create token</Button>
        </form>
        {shown && <div className="notice" role="status"><p>Copy this token into miprism login. This value is shown once.</p>
          <code className="mono">{shown}</code><div className="toolbar">
            <Button onClick={() => action(async () => { await navigator.clipboard.writeText(shown); setNotice("Token copied."); })}>Copy token</Button>
            <Button onClick={() => setShown("")}>Hide</Button></div></div>}
        {tokens.length > 0 && <div className="table-wrap"><table className="table"><thead><tr>
          <th>Token</th><th>Issued</th><th>Expires</th><th>State</th><th>Action</th>
        </tr></thead><tbody>{tokens.map((token) => {
          const active = !token.revoked_at && Date.parse(token.expires_at) > Date.now();
          return <tr key={token.id}><td>{token.label}</td><td>{day(token.created_at)}</td><td>{day(token.expires_at)}</td>
            <td>{token.revoked_at ? "Revoked" : active ? "Active" : "Expired"}</td>
            <td>{active && <Button disabled={busy} onClick={() => action(async () => {
              await browserApi("/account/tokens/" + token.id, account.csrf_token, { method: "DELETE" });
              setShown(""); router.refresh();
            })}>Revoke</Button>}</td></tr>;
        })}</tbody></table></div>}
      </Panel>
    </>}
  </>;
}
