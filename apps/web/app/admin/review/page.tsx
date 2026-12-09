import Link from "next/link";
import { Empty, Heading } from "@/components/common";
import { ReviewPanel, type ReviewItem } from "@/components/review";
import { SignIn } from "@/components/sign-in";
import { api, ApiError } from "@/lib/api";
import type { Account, PageResult, SearchParams } from "@/lib/types";

export const metadata = { title: "Review" };

export default async function Review({searchParams}: {searchParams: Promise<SearchParams>}) {
  const requested = (await searchParams).state;
  const state = ["pending_review", "published", "rejected", "withdrawn"].find((item) => item === requested) || "pending_review";
  let account: Account;
  try { account = await api<Account>("/account", true); }
  catch (error) {
    if (!(error instanceof ApiError && error.status === 401)) throw error;
    return <><Heading title="Review queue" /><SignIn /></>;
  }
  if (!account.admin) return <><Heading title="Review queue" /><Empty>This page requires an administrator.</Empty></>;
  const queue = await api<PageResult<ReviewItem>>("/admin/receipts?state=" + state, true);
  return <><Heading title="Review queue" action={<Link className="button" href="/account">My account</Link>}>
    Review immutable snapshots and their publication history.
  </Heading><ReviewPanel items={queue.items} csrf={account.csrf_token} view={state} /></>;
}
