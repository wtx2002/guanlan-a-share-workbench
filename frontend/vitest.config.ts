import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  test: {
    // jsdom + @testing-library/react：组件交互测试跑在模拟 DOM 里；
    // 纯函数测试不受影响。setup 注册 jest-dom 断言与自动 cleanup。
    environment: "jsdom",
    setupFiles: ["./test-setup.ts"],
    include: ["src/__tests__/**/*.test.{ts,tsx}"],
  },
});
