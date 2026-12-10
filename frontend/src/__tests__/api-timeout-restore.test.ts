import { afterEach, describe, expect, it, vi } from "vitest";
import { api, api3, GET_TIMEOUT_MS } from "../api";

describe("读取超时与备份上传", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("读取请求卡住时超时取消，不无限等待", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", (_path: string, init?: RequestInit) =>
      new Promise((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () =>
          reject(new Error("aborted")));
      }));
    const pending = api.overview();
    const assertion = expect(pending).rejects.toThrow("超时");
    await vi.advanceTimersByTimeAsync(GET_TIMEOUT_MS);
    await assertion;
  });

  it("恢复上传直接传 File，不整文件 arrayBuffer", async () => {
    let body: unknown;
    vi.stubGlobal("fetch", async (_path: string, init?: RequestInit) => {
      body = init?.body;
      return {
        ok: true,
        json: async () => ({ ok: true, settings: {} }),
      };
    });
    const file = new File(["db"], "backup.db");
    await api3.restore(file);
    expect(body).toBe(file);
  });
});
