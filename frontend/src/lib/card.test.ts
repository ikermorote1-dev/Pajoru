import { describe, expect, it } from "vitest";
import { type Card, money, pctText, ramp, shareText } from "./card";

describe("trader card helpers", () => {
  it("formats dollars without false precision", () => {
    expect(money(1234.5)).toBe("$1,235");
    expect(money(160.14, true)).toBe("+$160");
    expect(money(-0.03)).toBe("−$0.03");
    expect(money(null)).toBe("—");
  });

  it("formats shares and keeps the ramp inside its two colours", () => {
    expect(pctText(0.345)).toBe("35 %");
    expect(ramp(-1)).toBe(ramp(0));
    expect(ramp(2)).toBe("rgb(157,200,247)");
  });

  it("says sandbox in the share text and never invents odds", () => {
    const base = { environment: "sandbox", trades: { count: 4 }, odds: null } as unknown as Card;
    expect(shareText(base)).toContain("(sandbox)");
    expect(shareText(base)).not.toContain("%");
    const withOdds = { ...base, environment: "live", odds: { p_pass: 0.34 } } as unknown as Card;
    expect(shareText(withOdds)).toContain("34 % simulated chance");
    expect(shareText(withOdds)).not.toContain("sandbox");
  });
});
