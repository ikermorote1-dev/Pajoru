import { describe, expect, it } from "vitest";
import { makePacer } from "./pace";

describe("makePacer", () => {
  it("never polls faster than the minimum or than twice the last request", async () => {
    const p = makePacer(5000);
    expect(p.interval()).toBe(5000);
    await p.time(() => new Promise((r) => setTimeout(r, 30)));
    expect(p.interval()).toBe(5000);
    const slow = makePacer(10);
    await slow.time(() => new Promise((r) => setTimeout(r, 40)));
    expect(slow.interval()).toBeGreaterThanOrEqual(70);
  });
});
