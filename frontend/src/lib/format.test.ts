import { describe, expect, it } from "vitest";
import { date, num, pct, price, shortHash, signedPct, usd } from "./format";

describe("format", () => {
  it("formats percentages and signs", () => {
    expect(pct(0.1234)).toBe("12.3%");
    expect(signedPct(0.05)).toBe("+5.0%");
    expect(signedPct(-0.05)).toBe("-5.0%");
    expect(pct(null)).toBe("—");
    expect(pct(Number.NaN)).toBe("—");
  });
  it("formats numbers compactly", () => {
    expect(num(1_234_567)).toBe("1.23M");
    expect(num(12_345)).toBe("12.3k");
    expect(num(3.14159, 3)).toBe("3.142");
  });
  it("adapts price precision to magnitude", () => {
    expect(price(61234.5)).toBe("61,235");
    expect(price(1.5)).toBe("1.50");
    expect(price(0.004712)).toBe("0.004712");
  });
  it("renders UTC dates and hashes", () => {
    expect(date(1_704_067_200_000)).toBe("2024-01-01");
    expect(date(1_704_067_200_000, true)).toBe("2024-01-01 00:00 UTC");
    expect(shortHash("abcdef0123456789", 6)).toBe("abcdef…");
    expect(usd(50_000)).toBe("$50,000");
    expect(usd(-0.03)).toBe("-$0.03");
    expect(usd(0)).toBe("$0");
  });
});
