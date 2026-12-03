import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import App from "../App";

describe("App smoke (SSR, effects/network not run)", () => {
  it("renders header and nav tabs", () => {
    const html = renderToString(<App />);
    expect(html).toContain("观澜");
    expect(html).toContain("市场驾驶舱");
    expect(html).toContain("板块");
    expect(html).toContain("下跌异动（默认关）");
  });
});
