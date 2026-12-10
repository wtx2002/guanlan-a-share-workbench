import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { usePoll } from "../hooks/usePoll";

describe("usePoll 慢请求不叠发", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("100ms 周期、首个请求 350ms 未完成再切回可见，只发 1 次", async () => {
    vi.useFakeTimers();
    let calls = 0;
    const fn = () => {
      calls += 1;
      return new Promise<string>((resolve) => {
        setTimeout(() => resolve("ok"), 350);
      });
    };
    const { result, unmount } = renderHook(() => usePoll(fn, 100));
    expect(calls).toBe(1);
    // 多个周期过去 + 切回可见，首个请求仍在途，不叠发。
    await act(async () => {
      vi.advanceTimersByTime(300);
      document.dispatchEvent(new Event("visibilitychange"));
      vi.advanceTimersByTime(49);
    });
    expect(calls).toBe(1);
    // 首个请求完成后再排下一轮。
    await act(async () => {
      vi.advanceTimersByTime(1);
    });
    expect(result.current.data).toBe("ok");
    await act(async () => {
      vi.advanceTimersByTime(100);
    });
    expect(calls).toBe(2);
    unmount();
  });

  it("卡住超时后重试成功，不叠发", async () => {
    vi.useFakeTimers();
    let calls = 0;
    const fn = () => {
      calls += 1;
      return calls === 1
        ? new Promise<string>(() => undefined)  // 卡住
        : Promise.resolve("ok");
    };
    const { result, unmount } = renderHook(
      () => usePoll(fn, 100, [], true, 200));
    expect(calls).toBe(1);
    await act(async () => { vi.advanceTimersByTime(199); });
    expect(calls).toBe(1);
    // 超时结束本轮，隔一个周期重试并成功。
    await act(async () => { vi.advanceTimersByTime(1); });
    expect(result.current.error).toContain("超时");
    await act(async () => { vi.advanceTimersByTime(100); });
    expect(calls).toBe(2);
    expect(result.current.data).toBe("ok");
    expect(result.current.error).toBe("");
    unmount();
  });

  it("卸载后不更新状态", async () => {
    vi.useFakeTimers();
    let resolveFn: (v: string) => void = () => undefined;
    const fn = () => new Promise<string>((resolve) => {
      resolveFn = resolve;
    });
    const { result, unmount } = renderHook(() => usePoll(fn, 100));
    unmount();
    await act(async () => {
      resolveFn("late");
      vi.advanceTimersByTime(1000);
    });
    expect(result.current.data).toBeNull();
  });
});
