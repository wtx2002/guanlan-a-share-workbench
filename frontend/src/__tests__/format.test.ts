import { describe, expect, it } from "vitest";
import { cls, heatColor, pct, price, yi } from "../lib/format";

describe("format", () => {
  it("pct signs and decimals", () => {
    expect(pct(1.234)).toBe("+1.23%");
    expect(pct(-0.5)).toBe("-0.50%");
    expect(pct(0)).toBe("+0.00%");
  });
  it("cls up/down/flat", () => {
    expect(cls(0.1)).toBe("up");
    expect(cls(-0.1)).toBe("down");
    expect(cls(0)).toBe("");
  });
  it("yi converts yuan to 亿", () => {
    expect(yi(3.25e8)).toBe("3.3亿");
    expect(yi(0)).toBe("0.0亿");
  });
  it("heatColor red for up, green for down, capped alpha", () => {
    expect(heatColor(2)).toContain("240,82,93");
    expect(heatColor(-2)).toContain("22,185,139");
    expect(heatColor(99)).toContain("0.87");
  });
  it("price guards missing values", () => {
    expect(price(5.87)).toBe("5.87");
    expect(price(null)).toBe("-");
    expect(price(undefined)).toBe("-");
  });
});
