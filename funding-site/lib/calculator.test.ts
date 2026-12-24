import { describe, expect, it } from "vitest";
import {
  FUNDING_MULTIPLE_OF_MONTHLY_REVENUE,
  MAX_ANNUAL_SALES,
  MAX_FUNDING_AMOUNT,
  MIN_ANNUAL_SALES,
  SLIDER_STEPS,
  TIB_TIERS,
  calculateEstimate,
  clampSales,
  estimateRange,
  isTibId,
  salesToSlider,
  sliderToSales,
} from "./calculator";
import { formatPhone, formatUSD, parseDollars } from "./format";
import { REQUEST_LIMITS } from "./site-config";

describe("calculateEstimate boundaries", () => {
  it("returns ineligible for 'Not open yet' at any sales figure", () => {
    for (const sales of [null, 0, 10_000, 300_000, 5_000_000]) {
      expect(calculateEstimate(sales, "not-open")).toEqual({ status: "ineligible" });
    }
  });

  it("returns incomplete when the input is cleared or below the minimum", () => {
    expect(calculateEstimate(null, "2-5y").status).toBe("incomplete");
    expect(calculateEstimate(0, "2-5y").status).toBe("incomplete");
    expect(calculateEstimate(9_999, "2-5y").status).toBe("incomplete");
    expect(calculateEstimate(Number.NaN, "2-5y").status).toBe("incomplete");
  });

  it("gives an estimate at the $10,000 minimum and flags specialist review", () => {
    const e = calculateEstimate(10_000, "2-5y");
    expect(e.status).toBe("ok");
    if (e.status !== "ok") return;
    expect(e.fundingAmount).toBe(1_600); // 833.33 a month x 2 = 1,666.67, rounded down to $100
    expect(e.totalPayback).toBe(2_112); // 1,600 x 1.32
    expect(e.monthlyPayment).toBe(176); // 2,112 / 12
    expect(e.weeklyPayment).toBe(41); // 2,112 / 52 = 40.6
    expect(e.needsSpecialistReview).toBe(true);
  });

  it("flags $299,999 for review but not $300,000", () => {
    const below = calculateEstimate(299_999, "2-5y");
    const at = calculateEstimate(300_000, "2-5y");
    expect(below.status === "ok" && below.needsSpecialistReview).toBe(true);
    expect(at.status === "ok" && at.needsSpecialistReview).toBe(false);
    expect(at.status === "ok" && at.fundingAmount).toBe(50_000); // 25,000 a month x 2
    expect(below.status === "ok" && below.fundingAmount).toBe(49_900); // 49,999.83, rounded down to $100
  });

  it("applies the factor rate and term at $300,000 / 2-5 years", () => {
    const e = calculateEstimate(300_000, "2-5y");
    if (e.status !== "ok") throw new Error("expected ok");
    expect(e.totalPayback).toBe(66_000); // 50,000 x 1.32
    expect(e.monthlyPayment).toBe(5_500); // 66,000 / 12
    expect(e.weeklyPayment).toBe(1_269); // 66,000 / 52 = 1,269.2
  });

  it("shows 2x MONTHLY revenue to every eligible tier, whatever the time in business", () => {
    expect(FUNDING_MULTIPLE_OF_MONTHLY_REVENUE).toBe(2);
    for (const tier of TIB_TIERS.filter((t) => t.eligible)) {
      expect(tier.revenueMultiple).toBe(2);
      // [annual sales, expected funding]: $10K, $25K, $50K and $100K a month.
      for (const [sales, funding] of [[120_000, 20_000], [300_000, 50_000], [600_000, 100_000], [1_200_000, 200_000]]) {
        const e = calculateEstimate(sales, tier.id);
        if (e.status !== "ok") throw new Error("expected ok");
        expect(e.fundingAmount).toBe(funding);
        expect(e.capped).toBe(false);
      }
    }
  });

  it("at the top of the slider ($5,000,000) shows $833,300, well inside the $5,000,000 ceiling", () => {
    const e = calculateEstimate(5_000_000, "5y-plus");
    if (e.status !== "ok") throw new Error("expected ok");
    expect(e.fundingAmount).toBe(833_300); // 416,666.67 a month x 2, rounded down
    expect(e.capped).toBe(false);
    expect(e.needsSpecialistReview).toBe(false);
  });

  it("never shows more than the ceiling, and the ceiling matches what the application form accepts", () => {
    expect(MAX_FUNDING_AMOUNT).toBe(5_000_000);
    expect(REQUEST_LIMITS.max).toBe(MAX_FUNDING_AMOUNT);
    for (const tier of TIB_TIERS.filter((t) => t.eligible)) {
      for (let sales = 10_000; sales <= MAX_ANNUAL_SALES; sales += 49_999) {
        const e = calculateEstimate(sales, tier.id);
        if (e.status !== "ok") throw new Error("expected ok");
        expect(e.fundingAmount).toBeLessThanOrEqual(MAX_FUNDING_AMOUNT);
      }
    }
  });

  it("keeps the illustrative payment below a quarter of monthly sales in every eligible tier", () => {
    // Guard the illustration only. These are not actual financing terms.
    for (const tier of TIB_TIERS.filter((t) => t.eligible)) {
      const sales = 600_000;
      const e = calculateEstimate(sales, tier.id);
      if (e.status !== "ok") throw new Error("expected ok");
      const shareOfMonthlyRevenue = e.monthlyPayment / (sales / 12);
      expect(shareOfMonthlyRevenue).toBeGreaterThan(0);
      expect(shareOfMonthlyRevenue).toBeLessThan(0.25);
    }
  });

  it("lowers the monthly payment for both newer-business tiers without changing the total payback", () => {
    for (const [tier, payback, monthly] of [["3-9m", 145_000, 10_357], ["10-24m", 138_000, 9_857]] as const) {
      const estimate = calculateEstimate(600_000, tier);
      if (estimate.status !== "ok") throw new Error("expected ok");
      expect(estimate.fundingAmount).toBe(100_000);
      expect(estimate.termMonths).toBe(14);
      expect(estimate.totalPayback).toBe(payback);
      expect(estimate.monthlyPayment).toBe(monthly);
    }
  });

  it("treats anything above $5,000,000 the same as $5,000,000", () => {
    expect(calculateEstimate(9_000_000, "2-5y")).toEqual(calculateEstimate(5_000_000, "2-5y"));
  });

  it("never returns a negative or non-finite number for any tier", () => {
    for (const tier of TIB_TIERS.filter((t) => t.eligible)) {
      for (const sales of [10_000, 299_999, 300_000, 1_234_567, 5_000_000]) {
        const e = calculateEstimate(sales, tier.id);
        if (e.status !== "ok") throw new Error("expected ok");
        for (const n of [e.fundingAmount, e.totalPayback, e.monthlyPayment, e.weeklyPayment]) {
          expect(Number.isFinite(n) && n >= 0).toBe(true);
        }
      }
    }
  });
});

describe("estimateRange", () => {
  it("is null without an estimate", () => {
    expect(estimateRange({ status: "ineligible" })).toBeNull();
    expect(estimateRange({ status: "incomplete" })).toBeNull();
  });
  it("runs from 20% below the estimate UP TO the estimate, never above the headline", () => {
    expect(estimateRange(calculateEstimate(300_000, "2-5y"))).toEqual({ low: 40_000, high: 50_000 });
    expect(estimateRange(calculateEstimate(10_000, "2-5y"))).toEqual({ low: 1_300, high: 1_600 });
    for (const sales of [10_000, 299_999, 600_000, 1_234_567, 5_000_000]) {
      const e = calculateEstimate(sales, "5y-plus");
      const r = estimateRange(e);
      if (e.status !== "ok" || !r) throw new Error("expected a range");
      expect(r.high).toBe(e.fundingAmount);
      expect(r.low).toBeLessThanOrEqual(r.high);
      expect(r.high).toBeLessThanOrEqual(MAX_FUNDING_AMOUNT);
    }
  });
});

describe("slider mapping", () => {
  it("hits both ends exactly", () => {
    expect(sliderToSales(0)).toBe(MIN_ANNUAL_SALES);
    expect(sliderToSales(SLIDER_STEPS)).toBe(MAX_ANNUAL_SALES);
    expect(salesToSlider(MIN_ANNUAL_SALES)).toBe(0);
    expect(salesToSlider(MAX_ANNUAL_SALES)).toBe(SLIDER_STEPS);
    expect(salesToSlider(null)).toBe(0);
  });
  it("is monotonic and stays in range", () => {
    let last = 0;
    for (let p = 0; p <= SLIDER_STEPS; p++) {
      const v = sliderToSales(p);
      expect(v).toBeGreaterThanOrEqual(last);
      expect(v).toBeGreaterThanOrEqual(MIN_ANNUAL_SALES);
      expect(v).toBeLessThanOrEqual(MAX_ANNUAL_SALES);
      last = v;
    }
  });
  it("clamps out-of-range values", () => {
    expect(clampSales(5)).toBe(MIN_ANNUAL_SALES);
    expect(clampSales(99_000_000)).toBe(MAX_ANNUAL_SALES);
    expect(clampSales(Number.NaN)).toBe(MIN_ANNUAL_SALES);
  });
});

describe("helpers", () => {
  it("validates tib ids", () => {
    expect(isTibId("5y-plus")).toBe(true);
    expect(isTibId("forever")).toBe(false);
    expect(isTibId(undefined)).toBe(false);
  });
  it("parses and formats dollars", () => {
    expect(parseDollars("$1,250,000")).toBe(1_250_000);
    expect(parseDollars("")).toBeNull();
    expect(parseDollars("abc")).toBeNull();
    expect(parseDollars("300000.75")).toBe(300_000);
    expect(formatUSD(299_999)).toBe("$299,999");
  });
  it("formats phones", () => {
    expect(formatPhone("5551234567")).toBe("(555) 123-4567");
    expect(formatPhone("+1 555 123 4567")).toBe("(555) 123-4567");
    expect(formatPhone("555")).toBe("555");
  });
});
