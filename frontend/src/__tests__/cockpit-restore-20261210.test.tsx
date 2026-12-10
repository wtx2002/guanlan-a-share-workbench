import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mergeAnomalies, mergeNews } from "../App";
import type { Anomaly, NewsItem } from "../api";
import { SourcesPage } from "../pages/SourcesPage";

const news = (i: number): NewsItem => ({
  hash: `h${i}`,
  source: "sina",
  // i 越大越新；时间字典序即时间序。
  time: `2026-12-10 10:${String(i).padStart(2, "0")}:00`,
  text: `新闻${i}`,
  score: 1,
  keywords: [],
  stocks: [],
});

const anomaly = (i: number): Anomaly => ({
  kind: "surge", code: `6000${String(i).padStart(2, "0")}`,
  name: `股${i}`, pct: 1, ts: 1_700_000_000 + i * 60,
});

describe("驾驶舱合并：缓存满 50 条旧推送时轮询新消息不被截掉", () => {
  it("新闻：断线期间新消息排第一、不重复、截断保留最新 50", () => {
    const live = Array.from({ length: 50 }, (_, k) => news(49 - k));
    const fresh = news(59);
    // 轮询同时捞回一条与缓存重复的旧闻（h49）。
    const merged = mergeNews(live, [fresh, news(49)]);
    expect(merged).toHaveLength(50);
    expect(merged[0]).toBe(fresh);
    expect(merged.filter((n) => n.hash === "h49")).toHaveLength(1);
    expect(merged.some((n) => n.hash === "h0")).toBe(false);
    const times = merged.map((n) => n.time);
    expect(times).toEqual([...times].sort().reverse());
  });

  it("异动：同理按 ts 倒序合并去重", () => {
    const live = Array.from({ length: 50 }, (_, k) => anomaly(49 - k));
    const fresh = anomaly(59);
    const merged = mergeAnomalies(live, [fresh, anomaly(49)]);
    expect(merged).toHaveLength(50);
    expect(merged[0]).toBe(fresh);
    expect(merged.filter((a) => a.ts === anomaly(49).ts)).toHaveLength(1);
    expect(merged.some((a) => a.ts === anomaly(0).ts)).toBe(false);
  });
});

describe("数据库恢复：先确认再提交，取消零写入", () => {
  afterEach(() => vi.unstubAllGlobals());

  function renderSources(onRestore: (f: File) => void) {
    vi.stubGlobal("fetch", async (path: string) => ({
      ok: true,
      json: async () => path.includes("selftest")
        ? { ok: true, checked_at: "", checks: [] }
        : path.includes("acceptance")
          ? { status: "insufficient_data", date: "2026-12-10",
              is_trading_day: true, method: "" }
          : { items: [] },
    }));
    const { container } = render(
      <SourcesPage data={null} restoreMsg="" onRestore={onRestore} />);
    const input = container.querySelector<HTMLInputElement>(
      'input[type="file"]')!;
    return input;
  }

  it("选文件只展示信息不提交；取消零调用；确认才提交一次", async () => {
    const onRestore = vi.fn();
    const input = renderSources(onRestore);
    const file = new File(["x".repeat(2048)], "guanlan-backup.db",
      { lastModified: new Date("2026-12-09T15:00:00").getTime() });

    fireEvent.change(input, { target: { files: [file] } });
    expect(onRestore).not.toHaveBeenCalled();
    expect(screen.getByText(/guanlan-backup\.db/)).toBeTruthy();
    expect(screen.getByText(/2\.0 KB/)).toBeTruthy();
    expect(screen.getByText(/尚未上传/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(onRestore).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "确认恢复" }))
      .toBeNull();

    // 取消后重选同一文件仍可确认提交。
    fireEvent.change(input, { target: { files: [file] } });
    fireEvent.click(screen.getByRole("button", { name: "确认恢复" }));
    expect(onRestore).toHaveBeenCalledTimes(1);
    expect(onRestore).toHaveBeenCalledWith(file);
  });
});
