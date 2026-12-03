import { describe, expect, it } from "vitest";
import { credibilityLabel, isDownKind, kindLabel, sourceLabel }
  from "../lib/labels";

describe("labels", () => {
  it("kind labels and fallback", () => {
    expect(kindLabel("new_limit_up")).toBe("新涨停");
    expect(kindLabel("unknown_kind")).toBe("unknown_kind");
  });
  it("down kinds are exactly the downside set", () => {
    expect(isDownKind("plunge")).toBe(true);
    expect(isDownKind("broken_board")).toBe(true);
    expect(isDownKind("surge")).toBe(false);
  });
  it("rumor credibility stays labelled unverified", () => {
    expect(credibilityLabel("rumor_unverified")).toBe("传闻·未证实");
    expect(credibilityLabel("official")).toBe("官方公告");
    expect(credibilityLabel(undefined)).toBe("");
  });
  it("source labels and fallback", () => {
    expect(sourceLabel("announcement")).toBe("上市公司公告");
    expect(sourceLabel("???")).toBe("???");
  });
});
