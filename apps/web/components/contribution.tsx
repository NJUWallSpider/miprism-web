"use client";

import { FileArchive } from "lucide-react";
import Link from "next/link";
import { type FormEvent, useState } from "react";
import { Fields, Panel, Status } from "@/components/common";
import { Button } from "@/components/ui/button";
import { body, browserApi } from "@/lib/browser-api";
import type { CustomSuite, Receipt } from "@/lib/types";

interface Preview {
  id: string;
  bundle_id: string;
  experiment: string | null;
  custom_suite?: CustomSuite | null;
  planned: number;
  attempted: number;
  runs: number;
  environments: number;
  consent_version: string;
  zip_sha256: string;
  protocol_version?: string;
  features?: Record<string, number>;
  coverage?: Record<string, number>;
  disclosure?: {features: boolean; telemetry: boolean};
  index_bytes?: number;
  blob_bytes?: number;
}

export function Contribution({ csrf, packages }: { csrf: string; packages: boolean }) {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [approved, setApproved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  async function select(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const file = new FormData(event.currentTarget).get("bundle");
    if (!(file instanceof File) || !file.size) return setMessage("Choose an MBP ZIP to preview.");
    const header = new TextDecoder().decode(await file.slice(30, 47).arrayBuffer());
    const portable = file.name.endsWith(".miprism-package.zip") || header === "index.miprism.zip";
    if (portable && !packages) return setMessage("MBP 1.2 contributions are temporarily paused.");
    const limit = portable ? 64 : 16;
    if (file.size > limit * 2 ** 20) return setMessage("Choose a ZIP within the " + limit + " MiB web upload limit.");
    setPreview(null);
    setReceipt(null);
    setApproved(false);
    setBusy(true);
    setMessage("");
    try {
      const inspected = await browserApi<Preview | Receipt>(portable ? "/account/package-previews" : "/account/previews", csrf, {
        method: "POST", headers: { "Content-Type": "application/zip" }, body: file,
      });
      if ("receipt_id" in inspected) setReceipt(inspected);
      else setPreview(inspected);
    } catch (error) {
      setMessage((error as Error).message);
    } finally { setBusy(false); }
  }

  async function submit() {
    if (!preview || !approved) return;
    setBusy(true);
    setMessage("");
    try {
      const route = preview.protocol_version === "1.2" ? "/account/package-previews/" : "/account/previews/";
      setReceipt(await browserApi<Receipt>(route + preview.id, csrf,
        body({ bundle_id: preview.bundle_id, consent_version: preview.consent_version })));
    } catch (error) {
      setMessage((error as Error).message);
    } finally { setBusy(false); }
  }

  return <>
    <Panel title="Upload an MBP ZIP">
      <form onSubmit={select} className="toolbar">
        <input type="file" accept=".zip,application/zip" name="bundle" aria-label="MBP ZIP" required />
        <Button type="submit" disabled={busy}><FileArchive size={14} />Preview bundle</Button>
      </form>
      <p className="muted">{packages ? "Public MBP 1.2 package up to 64 MiB · MBP 1.0 / 1.1 ZIP up to 16 MiB"
        : "Public MBP 1.0 / 1.1 ZIP up to 16 MiB"}</p>
    </Panel>
    {message && <p className="notice error" role="alert">{message}</p>}
    {receipt && !preview && <p className="notice"><Status value={receipt.publication_state} /> <Link href="/account">View existing receipt</Link></p>}
    {preview && <Panel title="Bundle preview">
      <Fields values={[
        ["Experiment", preview.experiment], ["Suite", preview.custom_suite?.name ?? null],
        ["Bundle ID", preview.bundle_id], ["ZIP SHA-256", preview.zip_sha256],
        ["Planned tasks", preview.planned], ["Attempted tasks", preview.attempted], ["Attempts", preview.runs],
        ["Environments", preview.environments], ["Policy", preview.consent_version],
        ["Published fields", "Plan, run results, configuration and environment metadata"],
        ...(preview.disclosure ? [
          ["Protocol", "MBP " + preview.protocol_version],
          ["L1 disclosure", preview.disclosure.features ? "Included" : "Withheld"],
          ["L2 disclosure", preview.disclosure.telemetry ? "Included" : "Withheld"],
          ["Features", preview.features], ["Observation coverage", preview.coverage],
        ] as [string, unknown][] : []),
      ]} />
      {receipt ? <div className="toolbar" role="status"><Status value={receipt.publication_state} />
        <Link href="/account">View receipt in My uploads</Link></div> : <>
        <label className="check-label toolbar"><input type="checkbox" checked={approved} onChange={(event) => setApproved(event.target.checked)} />
          I have permission to publish this Bundle and accept CC BY 4.0 and the publication terms.
        </label>
        <div className="toolbar"><Button variant="primary" disabled={!approved || busy} onClick={submit}>Submit for review</Button>
          <Link href="/docs#publication">Read publication terms</Link></div>
      </>}
    </Panel>}
  </>;
}
