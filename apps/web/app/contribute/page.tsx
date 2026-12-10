import Link from "next/link";
import { Empty, Heading, Panel } from "@/components/common";
import { Contribution } from "@/components/contribution";
import { SignIn } from "@/components/sign-in";
import { api, ApiError } from "@/lib/api";
import type { Account } from "@/lib/types";

export const metadata = { title: "Contribute" };

export default async function Contribute() {
  let account: Account | null = null;
  try { account = await api<Account>("/account", true); }
  catch (error) { if (!(error instanceof ApiError && error.status === 401)) throw error; }
  const [policy, caps] = await Promise.all([
    api<{uploads_enabled: boolean}>("/policy"),
    api<{protocol_versions: string[]}>("/bundles/capabilities"),
  ]);
  return <>
    <Heading title="Contribute benchmarks" action={<Link className="button" href="/account">My uploads</Link>}>
      Publish a frozen public MBP snapshot for review.
    </Heading>
    {!account ? <SignIn /> : !account.can_contribute
      ? <Empty>This signed-in account is awaiting a contribution invitation.</Empty>
      : policy.uploads_enabled ? <Contribution csrf={account.csrf_token} packages={caps.protocol_versions.includes("1.2")} />
      : <Empty>New uploads are temporarily paused.</Empty>}
    <Panel title="Publish with the CLI">
      <p>Create a publish token in <Link href="/account">Account</Link> and follow the <Link href="/docs#publication">publication guide</Link>.</p>
    </Panel>
  </>;
}
