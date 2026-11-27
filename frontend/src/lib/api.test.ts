import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, buildUrl } from "./api";

afterEach(() => vi.restoreAllMocks());

describe("api client", () => {
  it("builds versioned URLs and drops empty parameters", () => {
    expect(buildUrl("/dna/1/garch", { start: "2024-01-01", end: undefined, x: "" })).toBe("/api/v1/dna/1/garch?start=2024-01-01");
  });

  it("sends the CSRF cookie value as a header on unsafe methods", async () => {
    document.cookie = "nexus_csrf=tok123";
    const spy = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response("{}", { status: 200 }));
    await api.post("/auth/logout");
    const init = spy.mock.calls[0][1] as RequestInit;
    expect((init.headers as Record<string, string>)["X-CSRF-Token"]).toBe("tok123");
    await api.get("/series");
    expect((spy.mock.calls[1][1] as RequestInit).headers).not.toHaveProperty("X-CSRF-Token");
  });

  it("maps the error envelope to ApiError", async () => {
    const body = JSON.stringify({ error: { code: "insufficient_data", message: "GARCH needs 250 returns", request_id: "r9" } });
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(body, { status: 422 }));
    await expect(api.get("/dna/1/garch")).rejects.toMatchObject({ status: 422, code: "insufficient_data", requestId: "r9" });
    await expect(api.get("/dna/1/garch")).rejects.toBeInstanceOf(ApiError);
  });
});
