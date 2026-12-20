import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, errorMessage, setToken } from "@/lib/api";

afterEach(() => {
  vi.unstubAllGlobals();
  setToken(null);
});

describe("api", () => {
  it("sends the persona token and the idempotency key, and posts JSON", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    setToken("tok");
    await api("/api/invoices/INV-1/resolve", { body: { resolution: "reject_duplicate" }, idempotencyKey: "k-1" });
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe("http://localhost:8104/api/invoices/INV-1/resolve");
    expect(init.method).toBe("POST");
    expect(init.headers).toMatchObject({
      Authorization: "Bearer tok",
      "Idempotency-Key": "k-1",
      "Content-Type": "application/json",
    });
  });

  it("raises the server's own explanation, including for validation errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          new Response(JSON.stringify({ detail: "This step needs the controller role" }), { status: 403 }),
        ),
    );
    await expect(api("/api/approvals/1/decide", { body: {} })).rejects.toMatchObject({
      status: 403,
      message: "This step needs the controller role",
    });
    expect(errorMessage({ detail: [{ msg: "too short", loc: ["body", "note"] }] }, "x")).toBe("note: too short");
    expect(new ApiError(500, "m", null)).toBeInstanceOf(Error);
  });
});
