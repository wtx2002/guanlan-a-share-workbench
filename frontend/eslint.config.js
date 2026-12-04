// ESLint flat config（已锁定零警告，2026-12-04 lint 清理）：
// JS/TS recommended + React Hooks 核心两条，any / 未用变量 /
// exhaustive-deps 均为 error，package.json lint 带 --max-warnings 0。
// 实测存量：any 0 处（charts 用 EChartsCoreOption），未用 import
// 1 处已清；exhaustive-deps 有 5 处有意 disable（mount/tab effect，
// 补齐依赖会引发重复请求/循环），逐处注释保留。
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
      "react-hooks/exhaustive-deps": "error",
      "@typescript-eslint/no-explicit-any": "error",
      "@typescript-eslint/no-unused-vars": [
        "error",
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
