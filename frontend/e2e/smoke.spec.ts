import { expect, test } from "@playwright/test";

const PAGES: Array<[string, RegExp]> = [
  ["/", /Know what to risk before the next trade/],
  ["/dna", /Volatility & regimes/],
  ["/twin", /Correlations/],
  ["/time-machine", /Replay/],
  ["/butterfly", /Scenarios/],
  ["/investigator", /Investigator/],
  ["/risk", /Account & rules/],
  ["/events", /Events/],
  ["/quant", /Backtests/],
  ["/bot-lab", /Bot tester/],
  ["/pass-map", /Pass map/],
  ["/policy", /Risk policy/],
  ["/trade-replay", /Trade replay/],
  ["/card", /Trader card/],
  ["/copilot", /Breach risk/],
  ["/mission", /Desk/],
  ["/memory", /Notes/],
  ["/developers", /^API$/],
  ["/control", /System status/],
  ["/network", /Shared research/],
];

for (const [path, heading] of PAGES) {
  test(`renders ${path}`, async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(heading);
    await page.waitForLoadState("networkidle");
    expect(errors).toEqual([]);
  });
}

test("market DNA shows computed results with provenance", async ({ page }) => {
  await page.goto("/dna");
  await expect(page.getByText("Volatility (Yang–Zhang)")).toBeVisible();
  await expect(page.getByText(/Methodology & limitations/).first()).toBeVisible({ timeout: 30_000 });
});

test("anonymous visitors can replay history point-in-time", async ({ page }) => {
  await page.goto("/time-machine");
  await page.getByRole("button", { name: "Start replay" }).click();
  await expect(page.getByText("ephemeral replay · not saved")).toBeVisible({ timeout: 30_000 });
  const price = page.getByText("Price at cursor").locator("..").locator("..");
  await expect(price).toContainText(/\d/, { timeout: 30_000 });
  const before = await page.getByLabel("Cursor").inputValue();
  await page.getByRole("button", { name: "Forward one day" }).click();
  await expect.poll(async () => Number(await page.getByLabel("Cursor").inputValue())).toBe(Number(before) + 24 * 3_600_000);
});

test("anonymous visitors can run a Monte Carlo scenario", async ({ page }) => {
  await page.goto("/butterfly");
  await page.getByRole("button", { name: "Run scenario" }).click();
  await expect(page.getByText("Median terminal return")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/simulated/i).first()).toBeVisible();
});

test("risk page offers a read-only MyFundedPerps connection", async ({ page }) => {
  await page.goto("/risk");
  await expect(page.getByRole("heading", { name: "Connect a MyFundedPerps account" })).toBeVisible();
  const connect = page.getByRole("button", { name: "Connect" });
  await expect(connect).toBeDisabled();
  await page.getByLabel("API key").fill("not-a-key");
  await expect(connect).toBeDisabled();
  await page.getByLabel("API key").fill("fp_test_example");
  await expect(connect).toBeEnabled();
});

test("researcher can sign in and run a simulation", async ({ page }) => {
  test.skip(!process.env.E2E_PASSWORD, "E2E_PASSWORD not set");
  await page.goto("/login");
  await page.getByLabel("Email").fill(process.env.E2E_EMAIL ?? "researcher@nexus.local");
  await page.getByLabel("Password").fill(process.env.E2E_PASSWORD as string);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/$/);
  await page.goto("/risk");
  await page.getByRole("tab", { name: "Evaluation simulator" }).click();
  await page.getByRole("button", { name: "Simulate evaluation" }).click();
  await expect(page.getByText("Best P(pass)")).toBeVisible({ timeout: 60_000 });
});

test("researcher can run an evidence-locked investigation offline", async ({ page }) => {
  test.skip(!process.env.E2E_PASSWORD, "E2E_PASSWORD not set");
  test.setTimeout(150_000);
  await page.goto("/login");
  await page.getByLabel("Email").fill(process.env.E2E_EMAIL ?? "researcher@nexus.local");
  await page.getByLabel("Password").fill(process.env.E2E_PASSWORD as string);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/$/);
  await page.goto("/investigator");
  const button = page.getByRole("button", { name: /^Investigat/ });
  await button.click();
  await expect(button).toHaveText("Investigating…");
  await expect(button).toHaveText("Investigate", { timeout: 120_000 }); // job finished (not a previous result)
  await expect(page.getByText("Grounding score")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Evidence ledger" })).toBeVisible();
});

test("the bot tester judges a strategy on data it never saw", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/bot-lab");
  await page.getByRole("button", { name: "Test the bot" }).click();
  await expect(page.getByText("Test period: result per trade")).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText(/edge survived|inconclusive|no edge|too few trades/i).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "Every combination tried" })).toBeVisible();
});

test("the pass map places a trader on the odds of passing", async ({ page }) => {
  test.setTimeout(90_000);
  await page.goto("/pass-map");
  await page.getByRole("button", { name: "Draw the map" }).click();
  await expect(page.getByText("Your chance of passing")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("heading", { name: "What the rules demand" })).toBeVisible();
  await expect(page.getByRole("img", { name: /Pass Map: Chance of passing/ })).toBeVisible();
  await page.getByRole("combobox", { name: "Colour by" }).selectOption("p_fail_daily");
  await expect(page.getByRole("img", { name: /daily loss limit/ })).toBeVisible();
});

test("a Trader Card link that does not exist says so", async ({ page }) => {
  await page.goto("/card/card_0000000000000000");
  await expect(page.getByText("This card does not exist or was deleted")).toBeVisible();
  const og = await page.request.get("/card/card_0000000000000000/opengraph-image");
  expect(og.status()).toBe(200);
  expect(og.headers()["content-type"]).toContain("image/png");
});

test("the breach-risk page publishes its out-of-sample calibration", async ({ page }) => {
  await page.goto("/copilot");
  await expect(page.getByText("Calibration on past data")).toBeVisible();
  await expect(page.getByRole("img", { name: "Reliability diagram of the breach forecasts" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Start", exact: true })).toBeDisabled();
});

test("the risk policy solves the rules and checks itself by simulation", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/policy");
  await page.getByLabel("Days to pass").fill("10");
  await page.getByRole("button", { name: "Solve" }).click();
  await expect(page.getByText("What to risk at the start of each day")).toBeVisible({ timeout: 90_000 });
  await expect(page.getByRole("img", { name: /Recommended risk per trade at the start of each day/ })).toBeVisible();
  await expect(page.getByText("Gain from adapting")).toBeVisible();
  await expect(page.getByText("Your risk card")).toBeVisible();
  await expect(page.getByText("at the start", { exact: true })).toBeVisible();
});

test("the demo works without a key, across pages, from a recorded sandbox account", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/");
  await expect(page.getByText("Pajoru never")).toBeVisible();
  await page.getByRole("button", { name: /Try the demo, no key needed/ }).click();
  await page.waitForURL(/mission/);
  await expect(page.getByText(/Demo · recorded sandbox account/)).toBeVisible();
  // the Today strip: room, breach risk, next-trade risk and chance of passing, without pressing anything
  await expect(page.getByText("Room left today")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/your \d+ trades \+ \d+ assumed \(42% wins, payoff 1\.8\) lose [\d.]+ R a trade after costs/)).toBeVisible({ timeout: 90_000 });
  // the pre-trade gate blocks: the recorded trades lose after costs
  await page.getByRole("button", { name: "Check order" }).click();
  await expect(page.getByText("BLOCK", { exact: true })).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText(/Edge after costs\./)).toBeVisible();
  // trade replay starts on its own with the connected demo account
  await page.goto("/trade-replay");
  await expect(page.getByText("At Pajoru's size").first()).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText("stop: edge so far loses").first()).toBeVisible();
  await expect(page.getByText("Where the difference comes from")).toBeVisible();
  await expect(page.getByRole("button", { name: "Download CSV" })).toBeVisible();
  // discipline checks read from the same recorded fills
  await page.goto("/risk", { waitUntil: "networkidle" });
  await expect(async () => {
    await page.getByRole("button", { name: "Connect", exact: true }).click();
    await expect(page.getByRole("button", { name: "Analyse my trading history" })).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 30_000 });
  await page.getByRole("button", { name: "Analyse my trading history" }).click();
  await expect(page.getByText("Discipline checks")).toBeVisible({ timeout: 60_000 });
  await page.goto("/policy", { waitUntil: "networkidle" });
  // the page must be hydrated before clicks count: retry until the tab is really selected
  const tab = page.getByRole("tab", { name: "My MyFundedPerps account" });
  await expect(async () => {
    await tab.click();
    await expect(tab).toHaveAttribute("aria-selected", "true", { timeout: 1_000 });
  }).toPass({ timeout: 30_000 });
  await expect(page.getByLabel("API key")).toHaveAttribute("placeholder", /Demo connected/);
  await page.getByRole("button", { name: "Solve" }).click();
  await expect(page.getByText("What to risk at the start of each day")).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText(/topped up to 20 with \d+ trades at the win rate and payoff you entered/)).toBeVisible();
  await expect(page.getByText("Does it still work when you only estimate your edge?")).toBeVisible();
});
