// Vitest 全局 setup（jsdom 环境）：jest-dom 断言扩展 + 每个用例后
// 清理 Testing Library 渲染的 DOM，避免用例间互相污染。
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(() => {
  cleanup();
});
