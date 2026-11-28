import { expect, test } from "@playwright/test";

const PAGES: Array<[string, RegExp]> = [
  ["/", /research instrument/i],
  ["/dna", /How does this market behave/i],
  ["/twin", /living network/i],
  ["/time-machine", /without knowing the future/i],
  ["/butterfly", /What could have happened/i],
  ["/investigator", /evidence, not stories/i],
  ["/risk", /survive its rules/i],
  ["/events", /documented events/i],
  ["/quant", /try hard to break it/i],
  ["/bot-lab", /survive real costs/i],
  ["/pass-map", /How good do you need to be to pass/i],
  ["/card", /Your trading, on one card/i],
  ["/copilot", /Will you breach today/i],
  ["/mission", /Every live risk number of your account, on one screen/i],
  ["/memory", /searchable and versioned/i],
  ["/developers", /Build on the engine/i],
  ["/control", /Is everything healthy/i],
  ["/network", /anyone can re-run/i],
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

test("the Bot Lab judges a strategy on data it never saw", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/bot-lab");
  await page.getByRole("button", { name: "Test the bot" }).click();
  await expect(page.getByText("Test period: result per trade")).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText(/edge survived|inconclusive|no edge|too few trades/i).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "Every combination tried" })).toBeVisible();
});

test("the Pass Map places a trader on the odds of passing", async ({ page }) => {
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

test("the Risk Copilot publishes its out-of-sample calibration", async ({ page }) => {
  await page.goto("/copilot");
  await expect(page.getByText("Does it tell the truth? Out-of-sample calibration")).toBeVisible();
  await expect(page.getByRole("img", { name: "Reliability diagram of the breach forecasts" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Start the copilot" })).toBeDisabled();
});
