// ESLint flat config（增量门禁）：JS/TS recommended + React Hooks 核心
// 两条。存量问题先降为 warn 并在 CI 输出中可见，清理后收紧：
// - @typescript-eslint/no-explicit-any：存量 any 较多，暂 warn；
// - @typescript-eslint/no-unused-vars：存量 1 处未用 import
//   （src/App.tsx 的 Pick，2026-12-03 盘点），暂 warn，清理后改 error；
// - react-hooks/exhaustive-deps：暂 warn（recommended 默认即 warn）。
// eslint-plugin-react-hooks v7 的 recommended 还含 React Compiler
// 系列规则（set-state-in-effect、immutability 等），存量代码未适配，
// 暂不整包启用，只开 rules-of-hooks（error）+ exhaustive-deps。
import js from "@eslint/js";
import globals from "globals";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist", "node_modules", "coverage"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    plugins: { "react-hooks": reactHooks },
    languageOptions: {
      globals: { ...globals.browser, ...globals.es2022 },
    },
    rules: {
      "react-hooks/rules-of-hooks": "error",
      "react-hooks/exhaustive-deps": "warn",
      "@typescript-eslint/no-explicit-any": "warn",
      "@typescript-eslint/no-unused-vars": [
        "warn",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_" },
      ],
    },
  },
  {
    // 构建/测试配置文件跑在 Node 里
    files: ["*.config.{js,ts}", "test-setup.ts"],
    languageOptions: { globals: { ...globals.node } },
  },
);
