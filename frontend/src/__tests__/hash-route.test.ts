import { describe, expect, it } from "vitest";
import { tabFromHash } from "../lib/useHashRoute";

describe("hash routing", () => {
  it("parses deep links", () => {
    expect(tabFromHash("#/boards")).toBe("boards");
    expect(tabFromHash("#/picks")).toBe("picks");
    expect(tabFromHash("#/sources")).toBe("sources");
  });
  it("falls back to dashboard", () => {
    expect(tabFromHash("")).toBe("dashboard");
    expect(tabFromHash("#/nope")).toBe("dashboard");
  });
});
