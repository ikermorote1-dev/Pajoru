import { describe, expect, it } from "vitest";
import { NexusClient, NexusError } from "../src/index";

function mockFetch(handler: (url: string, init: RequestInit) => { status: number; body: unknown }) {
  const calls: Array<{ url: string; init: RequestInit }> = [];
  const impl = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = String(input);
    calls.push({ url, init });
    const { status, body } = handler(url, init);
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  }) as typeof fetch;
  return { impl, calls };
}

describe("NexusClient", () => {
  it("sends the API key and parses results", async () => {
    const { impl, calls } = mockFetch(() => ({
      status: 200,
      body: { status: "calculated", value: { annualised: { yang_zhang: 0.5 } }, provenance: { data_snapshots: ["a".repeat(64)] }, uncertainty: null, warnings: [] },
    }));
    const nx = new NexusClient({ baseUrl: "http://x", apiKey: "nxk_test", fetch: impl });
    const r = await nx.volatility(1, { window: 168 });
    expect(r.status).toBe("calculated");
    expect(calls[0]?.url).toBe("http://x/api/v1/dna/1/volatility?window=168");
    expect((calls[0]?.init.headers as Record<string, string>).Authorization).toBe("Bearer nxk_test");
  });

  it("throws NexusError with the server error envelope", async () => {
    const { impl } = mockFetch(() => ({ status: 404, body: { error: { code: "not_found", message: "series 9 not found", details: {}, request_id: "r1" } } }));
    const nx = new NexusClient({ fetch: impl });
    await expect(nx.garch(9)).rejects.toMatchObject({ status: 404, code: "not_found", requestId: "r1" });
    await expect(nx.garch(9)).rejects.toBeInstanceOf(NexusError);
  });

  it("polls jobs until they finish", async () => {
    let n = 0;
    const { impl } = mockFetch((url) => {
      if (url.includes("/jobs/")) {
        n += 1;
        return { status: 200, body: { id: "job_1", status: n < 3 ? "running" : "succeeded", progress: n / 3, result: { ok: true } } };
      }
      return { status: 404, body: {} };
    });
    const nx = new NexusClient({ fetch: impl });
    const j = await nx.wait("job_1", { pollMs: 1 });
    expect(j.status).toBe("succeeded");
    expect(n).toBe(3);
  });

  it("omits undefined query parameters and posts JSON bodies", async () => {
    const { impl, calls } = mockFetch(() => ({ status: 200, body: { status: "estimated", value: {}, provenance: {}, uncertainty: null, warnings: [] } }));
    const nx = new NexusClient({ fetch: impl });
    await nx.correlation([1, 2], { method: "spearman" });
    expect(calls[0]?.init.method).toBe("POST");
    expect(JSON.parse(String(calls[0]?.init.body))).toEqual({ series_ids: [1, 2], method: "spearman" });
    await nx.bars(3, { start: undefined, max_points: 500 });
    expect(calls[1]?.url).toBe("/api/v1/series/3/bars?max_points=500");
  });
});
