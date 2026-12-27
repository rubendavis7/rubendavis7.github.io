import { describe, expect, it } from "vitest";
import {
  FUNDING_MULTIPLE_OF_MONTHLY_REVENUE,
  MAX_MONTHLY_REVENUE,
  MAX_FUNDING_AMOUNT,
  MIN_MONTHLY_REVENUE,
  SLIDER_STEPS,
  TIB_TIERS,
  annualizeRevenue,
  calculateEstimate,
  calculateMonthlyEstimate,
  clampMonthlyRevenue,
  estimateRange,
  isTibId,
  monthlyRevenueToSlider,
  sliderToMonthlyRevenue,
} from "./calculator";
import { formatPhone, formatUSD, parseDollars } from "./format";
import { REQUEST_LIMITS } from "./site-config";

describe("monthly funding calculation", () => {
  it("returns ineligible for businesses that are not open", () => {
    for (const revenue of [null, 0, 25_000, MAX_MONTHLY_REVENUE]) {
      expect(calculateMonthlyEstimate(revenue, "not-open")).toEqual({ status: "ineligible" });
    }
  });

  it("returns incomplete when revenue is absent or below the minimum", () => {
    for (const revenue of [null, Number.NaN, 0, MIN_MONTHLY_REVENUE - 1]) {
      expect(calculateMonthlyEstimate(revenue, "2-5y").status).toBe("incomplete");
    }
  });

  it("estimates at the monthly minimum and retains the specialist-review flag", () => {
    expect(calculateMonthlyEstimate(MIN_MONTHLY_REVENUE, "2-5y")).toMatchObject({
      status: "ok", fundingAmount: 1585, needsSpecialistReview: true,
    });
    expect(calculateMonthlyEstimate(24_999, "2-5y")).toMatchObject({ needsSpecialistReview: true });
    expect(calculateMonthlyEstimate(25_000, "2-5y")).toMatchObject({ needsSpecialistReview: false });
  });

  it("applies 1.9x monthly revenue in every eligible tier and rounds to dollars", () => {
    expect(FUNDING_MULTIPLE_OF_MONTHLY_REVENUE).toBe(1.9);
    for (const tier of TIB_TIERS.filter(t => t.eligible)) {
      for (const [revenue, fundingAmount] of [[10_000, 19_000], [25_000, 47_500], [50_000, 95_000], [100_000, 190_000], [100_012, 190_023]]) {
        expect(calculateMonthlyEstimate(revenue, tier.id)).toMatchObject({ status: "ok", fundingAmount, capped: false });
      }
    }
  });

  it("keeps the tier terms and bases the payment on the new funding amount", () => {
    for (const [tier, termMonths, totalPayback, monthlyPayment] of [
      ["3-9m", 14, 137_750, 9839], ["10-24m", 14, 131_100, 9364],
      ["2-5y", 12, 125_400, 10_450], ["5y-plus", 15, 121_600, 8107],
    ] as const) {
      expect(calculateMonthlyEstimate(50_000, tier)).toMatchObject({
        status: "ok", fundingAmount: 95_000, termMonths, totalPayback, monthlyPayment,
      });
      expect(monthlyPayment / 50_000).toBeLessThan(0.25);
    }
  });

  it("keeps application annual-sales prefill and estimate aligned with the monthly calculator", () => {
    expect(annualizeRevenue(50_000)).toBe(600_000);
    for (const revenue of [MIN_MONTHLY_REVENUE, 25_000, 50_000, MAX_MONTHLY_REVENUE]) {
      expect(calculateEstimate(annualizeRevenue(revenue), "2-5y")).toEqual(calculateMonthlyEstimate(revenue, "2-5y"));
    }
    expect(calculateEstimate(9_999, "2-5y").status).toBe("incomplete");
    expect(calculateEstimate(10_000, "2-5y").status).toBe("ok");
  });

  it("retains the $5M funding ceiling and the previous slider range in monthly units", () => {
    expect(MAX_FUNDING_AMOUNT).toBe(5_000_000);
    expect(REQUEST_LIMITS.max).toBe(MAX_FUNDING_AMOUNT);
    expect(calculateMonthlyEstimate(MAX_MONTHLY_REVENUE, "5y-plus")).toMatchObject({ fundingAmount: 791_665, capped: false });
    expect(calculateEstimate(9_000_000, "2-5y")).toEqual(calculateEstimate(5_000_000, "2-5y"));
  });
});

describe("estimateRange", () => {
  it("is null without an estimate", () => {
    expect(estimateRange({ status: "ineligible" })).toBeNull();
    expect(estimateRange({ status: "incomplete" })).toBeNull();
  });
  it("keeps the headline as the upper end of the range", () => {
    expect(estimateRange(calculateMonthlyEstimate(25_000, "2-5y"))).toEqual({ low: 38_000, high: 47_500 });
    for (const revenue of [MIN_MONTHLY_REVENUE, 24_999, 50_000, MAX_MONTHLY_REVENUE]) {
      const estimate = calculateMonthlyEstimate(revenue, "5y-plus");
      const range = estimateRange(estimate);
      if (estimate.status !== "ok" || !range) throw new Error("expected a range");
      expect(range.high).toBe(estimate.fundingAmount);
      expect(range.low).toBeLessThanOrEqual(range.high);
    }
  });
});

describe("monthly slider mapping", () => {
  it("hits both ends exactly", () => {
    expect(sliderToMonthlyRevenue(0)).toBe(MIN_MONTHLY_REVENUE);
    expect(sliderToMonthlyRevenue(SLIDER_STEPS)).toBe(MAX_MONTHLY_REVENUE);
    expect(monthlyRevenueToSlider(MIN_MONTHLY_REVENUE)).toBe(0);
    expect(monthlyRevenueToSlider(MAX_MONTHLY_REVENUE)).toBe(SLIDER_STEPS);
    expect(monthlyRevenueToSlider(null)).toBe(0);
  });
  it("is monotonic, stays in range, and supports the common slider values", () => {
    let last = 0;
    for (let p = 0; p <= SLIDER_STEPS; p++) {
      const value = sliderToMonthlyRevenue(p);
      expect(value).toBeGreaterThanOrEqual(last);
      expect(value).toBeGreaterThanOrEqual(MIN_MONTHLY_REVENUE);
      expect(value).toBeLessThanOrEqual(MAX_MONTHLY_REVENUE);
      last = value;
    }
    for (const value of [25_000, 50_000, 100_000]) {
      expect(sliderToMonthlyRevenue(monthlyRevenueToSlider(value))).toBe(value);
    }
  });
  it("clamps out-of-range values", () => {
    expect(clampMonthlyRevenue(5)).toBe(MIN_MONTHLY_REVENUE);
    expect(clampMonthlyRevenue(99_000_000)).toBe(MAX_MONTHLY_REVENUE);
    expect(clampMonthlyRevenue(Number.NaN)).toBe(MIN_MONTHLY_REVENUE);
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
