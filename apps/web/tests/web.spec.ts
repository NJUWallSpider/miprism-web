import { expect, test } from "@playwright/test";

test("the public explorer works on a narrow screen", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.getByRole("heading", {name: "Community Benchmarks"})).toBeVisible();
  await expect(page.getByRole("link", {name: "Contribute"})).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.getByRole("button", { name: "Advanced" }).click();
  await expect(page.getByRole("spinbutton", {name: "Min rows"})).toBeVisible();
});

test("a reviewed upload can be filtered, compared, exported, and withdrawn", async ({ page, context, baseURL }) => {
  const fixture = process.env.MIPRISM_E2E_BUNDLE;
  const suite = process.env.MIPRISM_E2E_SUITE;
  test.skip(!fixture, "Provide a fixture for the isolated test deployment.");
  const login = await context.request.post("/api/v1/auth/dev", {
    headers: { Origin: baseURL! }, maxRedirects: 0,
  });
  expect(login.status()).toBe(303);
  await page.goto("/contribute");
  await page.getByLabel("MBP ZIP").setInputFiles(fixture!);
  await page.getByRole("button", {name: "Preview bundle"}).click();
  await expect(page.getByRole("heading", {name: "Bundle preview"})).toBeVisible();
  if (suite) await expect(page.getByText(suite, {exact: true})).toBeVisible();
  const bundle = await page.getByText(/^sha256:[0-9a-f]{64}$/).first().textContent();
  await page.getByRole("checkbox", {name: /permission to publish/}).check();
  await page.getByRole("button", {name: "Submit for review"}).click();
  await expect(page.getByText("pending review", {exact: true})).toBeVisible();
  expect((await context.request.get("/api/v1/bundles/" + bundle + "/download")).status()).toBe(404);
  await page.goto("/admin/review");
  const item = page.locator(".panel").filter({hasText: bundle!});
  if (suite) await expect(item.getByText(suite, {exact: true})).toBeVisible();
  await item.getByRole("button", {name:"Approve",exact:true}).click();
  await expect(page.getByText("Review recorded.")).toBeVisible();
  const archive = await context.request.get("/api/v1/bundles/" + bundle + "/download");
  expect(archive.ok()).toBe(true);
  await page.goto("/benchmarks?view=all&limit=2");
  await expect(page.getByRole("table")).toBeVisible();
  if (suite) {
    const filter = page.getByRole("combobox", {name: "Suite"});
    const option = filter.getByRole("option").filter({hasText: suite});
    const key = await option.getAttribute("value");
    expect(key).toMatch(/^community-[0-9a-f]{64}$/);
    await filter.selectOption(key!);
    await page.getByRole("button", {name:"Apply"}).click();
    await expect(page).toHaveURL(new RegExp("suite=" + key));
    await expect(page.getByRole("table")).toBeVisible();
  }
  const selections = page.getByRole("checkbox", {name: /Compare .* run/});
  await expect(selections).toHaveCount(2);
  await selections.first().check();
  await selections.last().check();
  await page.getByRole("link", {name:"Compare (2)"}).click();
  await expect(page.getByRole("heading", {name:"Compare 2 runs"})).toBeVisible();
  await expect(page.getByText("Exploratory comparison")).toBeVisible();
  await page.goto("/benchmarks?view=all&limit=2");
  await page.getByRole("link", {name:"Next"}).click();
  await expect(page).toHaveURL(/cursor=/);
  const followingPage = page.url();
  await page.getByRole("link", {name:"Previous"}).click();
  await expect(page).not.toHaveURL(followingPage);
  await expect(page.getByRole("table")).toBeVisible();
  await page.getByRole("searchbox", {name: "Search instances"}).fill("no-matching-benchmark-123");
  await page.getByRole("button", {name:"Apply"}).click();
  await expect(page).toHaveURL(/q=no-matching-benchmark-123/);
  await expect(page.getByText("No published runs match these filters.")).toBeVisible();
  await page.getByRole("link", {name:"Clear filters"}).click();
  const exported = await context.request.get("/api/v1/exports/csv?view=all");
  expect(await exported.text()).toContain("gap_relative");
  await page.goto("/account");
  const row = page.getByRole("row").filter({hasText: bundle!.slice(0,24)});
  await row.getByRole("button", {name:"Withdraw", exact:true}).click();
  await row.getByRole("button", {name:"Confirm withdrawal"}).click();
  await expect(row.getByText("withdrawn", {exact:true})).toBeVisible();
  expect((await context.request.get("/api/v1/bundles/" + bundle + "/download")).status()).toBe(404);
  if (suite) {
    await page.goto("/benchmarks");
    await expect(page.getByRole("option").filter({hasText: suite})).toHaveCount(0);
  }
});

test("approved MBP 1.2 profiles are visible and downloadable", async ({page, context, baseURL}) => {
  const fixture = process.env.MIPRISM_E2E_PACKAGE;
  test.skip(!fixture, "Use a public MBP 1.2 fixture from an isolated test deployment.");
  const login = await context.request.post("/api/v1/auth/dev", {headers: {Origin: baseURL!}, maxRedirects: 0});
  expect(login.status()).toBe(303);
  await page.goto("/contribute");
  await page.getByLabel("MBP ZIP").setInputFiles(fixture!);
  await page.getByRole("button", {name: "Preview bundle"}).click();
  await expect(page.getByText("L2 disclosure", {exact: true})).toBeVisible();
  const id = await page.getByText(/^sha256:[0-9a-f]{64}$/).first().textContent();
  await page.getByRole("checkbox", {name: /permission to publish/}).check();
  await page.getByRole("button", {name: "Submit for review"}).click();
  await expect(page.getByText("pending review", {exact: true})).toBeVisible();
  const file = "/api/v1/bundles/" + id + "/download";
  expect((await context.request.get(file)).status()).toBe(404);
  await page.goto("/admin/review");
  await page.locator(".panel").filter({hasText: id!}).getByRole("button", {name: "Approve", exact: true}).click();
  await expect(page.getByText("Review recorded.")).toBeVisible();
  expect((await context.request.get(file)).ok()).toBe(true);
  const list = await (await context.request.get("/api/v1/observability/runs?view=all&coverage=complete")).json();
  const row = list.items.find((item: {bundle_id: string}) => item.bundle_id === id);
  expect(row?.profile_id).toBeTruthy();
  await page.goto("/runs/" + row.public_id + "?profile=" + row.profile_id);
  await expect(page.getByRole("heading", {name: "Solver Run Profile"})).toBeVisible();
  await expect(page.getByRole("slider", {name: "Time cursor"})).toBeVisible();
  await page.getByRole("button", {name: "Events", exact: true}).click();
  await expect(page.getByRole("table")).toBeVisible();
  await page.getByRole("button", {name: "Data", exact: true}).click();
  await expect(page.getByRole("link", {name: "Download MBP package"})).toBeVisible();
  await page.getByRole("link", {name: "Model profile", exact: true}).click();
  await expect(page.getByRole("heading", {name: "Instance Profile"})).toBeVisible();
  await page.getByRole("searchbox", {name: "Search feature keys"}).fill("size.rows");
  await expect(page.getByText("size.rows", {exact: true})).toBeVisible();
  await page.goto("/account");
  const receipt = page.getByRole("row").filter({hasText: id!.slice(0, 24)});
  await receipt.getByRole("button", {name: "Withdraw", exact: true}).click();
  await receipt.getByRole("button", {name: "Confirm withdrawal"}).click();
  await expect(receipt.getByText("withdrawn", {exact: true})).toBeVisible();
  expect((await context.request.get(file)).status()).toBe(404);
});
