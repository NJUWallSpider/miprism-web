import { AccountPanel, type SavedToken } from "@/components/account-panel";
import { Heading } from "@/components/common";
import { SignIn } from "@/components/sign-in";
import { api, ApiError } from "@/lib/api";
import type { Account, PageResult, Receipt } from "@/lib/types";

export const metadata = { title: "My uploads" };

export default async function AccountPage() {
  let account: Account;
  try { account = await api<Account>("/account", true); }
  catch (error) {
    if (!(error instanceof ApiError && error.status === 401)) throw error;
    return <><Heading title="My uploads" /><SignIn /></>;
  }
  const [uploads, tokens] = await Promise.all([
    api<PageResult<Receipt>>("/account/receipts", true),
    account.can_contribute ? api<PageResult<SavedToken>>("/account/tokens", true) : { items: [] },
  ]);
  return <><Heading title="My uploads">Signed in as {account.github_login}</Heading>
    <AccountPanel account={account} receipts={uploads.items} tokens={tokens.items} /></>;
}
