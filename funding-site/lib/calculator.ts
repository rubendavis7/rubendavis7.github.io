/**
 * FUNDING CALCULATOR MATH
 * =============================================================================
 * Everything the calculator shows comes from the constants in this file.
 * Change a number here and the homepage calculator, /calculator, the
 * thank-you screen and the API estimate all follow.
 *
 * !! EVERY NUMBER MARKED [VERIFY] IS A PLACEHOLDER. !!
 * They are NOT Delta Capital Group's real underwriting numbers. Replace them
 * with numbers you have confirmed, then set VERIFIED.calculator = true in
 * lib/site-config.ts to remove the on-page [VERIFY] tags.
 *
 * The calculator works in monthly revenue. The application continues to collect
 * annual sales and converts those to monthly revenue before using the same math.
 * The funding estimate is capped at MAX_FUNDING_AMOUNT, then its illustrative
 * payment is calculated using the existing tier's term and factor.
 *
 * Compliance note: the working-capital product is a purchase of future
 * receivables. It has a FACTOR RATE, not an interest rate or APR, and the
 * "payment" is an estimated remittance, not a fixed loan payment. Keep the
 * wording in the UI consistent with that.
 * =============================================================================
 */

const MONTHS_PER_YEAR = 12;
const MIN_ANNUAL_SALES = 10_000;
export const MAX_ANNUAL_SALES = 5_000_000;

/** Preserve the prior calculator's revenue bounds in whole monthly dollars. */
export const MIN_MONTHLY_REVENUE = Math.ceil(MIN_ANNUAL_SALES / MONTHS_PER_YEAR);
export const MAX_MONTHLY_REVENUE = Math.floor(MAX_ANNUAL_SALES / MONTHS_PER_YEAR);
export const DEFAULT_MONTHLY_REVENUE = Math.round(500_000 / MONTHS_PER_YEAR);

/** Below this monthly amount, keep the specialist-review notice. */
export const SMALL_OFFER_MONTHLY_REVENUE = 25_000;

/** Illustrative funding, not an underwriting rule. */
export const FUNDING_MULTIPLE_OF_MONTHLY_REVENUE = 1.25;

/** Matches REQUEST_LIMITS.max on the application. */
export const MAX_FUNDING_AMOUNT = 5_000_000;

const RANGE_ROUND_TO = 100;

/**
 * [VERIFY] The thank-you screen shows a range that runs from this share below the
 * estimate UP TO the estimate (0.2 = 20% below). It never goes above the headline.
 */
export const ESTIMATE_RANGE_SPREAD = 0.2;

const WEEKS_PER_MONTH = 52 / 12;

export type TibId = "not-open" | "3-9m" | "10-24m" | "2-5y" | "5y-plus";

export interface TibTier {
  /** Value used in URLs (?tib=...) and stored on the application. */
  id: TibId;
  /** Text on the pill button. */
  label: string;
  /** false = no estimate is shown for this tier. */
  eligible: boolean;
  /** [VERIFY] Funding amount as a multiple of ONE MONTH of revenue. */
  revenueMultiple: number;
  /** [VERIFY] Factor rate. Total payback = funding amount x factor rate. */
  factorRate: number;
  /** [VERIFY] Estimated term in months, used only to size the payment estimate. */
  termMonths: number;
}

/**
 * One row per time-in-business button, in the order they appear.
 * [VERIFY] all revenueMultiple / factorRate / termMonths values.
 */
export const TIB_TIERS: readonly TibTier[] = [
  { id: "not-open", label: "Not open yet", eligible: false, revenueMultiple: 0, factorRate: 0, termMonths: 0 },
  { id: "3-9m", label: "3 – 9 months", eligible: true, revenueMultiple: FUNDING_MULTIPLE_OF_MONTHLY_REVENUE, factorRate: 1.45, termMonths: 14 },
  { id: "10-24m", label: "10 – 24 months", eligible: true, revenueMultiple: FUNDING_MULTIPLE_OF_MONTHLY_REVENUE, factorRate: 1.38, termMonths: 14 },
  { id: "2-5y", label: "2 – 5 years", eligible: true, revenueMultiple: FUNDING_MULTIPLE_OF_MONTHLY_REVENUE, factorRate: 1.32, termMonths: 12 },
  { id: "5y-plus", label: "5 years+", eligible: true, revenueMultiple: FUNDING_MULTIPLE_OF_MONTHLY_REVENUE, factorRate: 1.28, termMonths: 15 },
];

export const DEFAULT_TIB: TibId = "2-5y";

export function isTibId(value: unknown): value is TibId {
  return typeof value === "string" && TIB_TIERS.some((t) => t.id === value);
}

export function getTier(id: TibId): TibTier {
  return TIB_TIERS.find((t) => t.id === id) ?? TIB_TIERS[0];
}

/** Lowest factor rate across eligible tiers. Used for "factor rates from ..." copy. */
export const LOWEST_FACTOR_RATE = Math.min(
  ...TIB_TIERS.filter((t) => t.eligible).map((t) => t.factorRate),
);

export type Estimate =
  | {
      status: "ok";
      fundingAmount: number;
      totalPayback: number;
      monthlyPayment: number;
      weeklyPayment: number;
      factorRate: number;
      termMonths: number;
      /** true when monthly revenue is under SMALL_OFFER_MONTHLY_REVENUE. */
      needsSpecialistReview: boolean;
      /** true when the estimate was limited by MAX_FUNDING_AMOUNT. */
      capped: boolean;
    }
  /** "Not open yet" (or any tier marked eligible: false). */
  | { status: "ineligible" }
  /** Sales figure missing or below MIN_ANNUAL_SALES. */
  | { status: "incomplete" };

/** Converts the calculator input for the existing annual-sales application field. */
export function annualizeRevenue(monthlyRevenue: number): number {
  return Math.round(monthlyRevenue * MONTHS_PER_YEAR);
}

/** Application entry point: preserve annual data and use the same monthly calculation. */
export function calculateEstimate(annualSales: number | null, tibId: TibId): Estimate {
  return calculateMonthlyEstimate(annualSales === null ? null : annualSales / MONTHS_PER_YEAR, tibId);
}

export function calculateMonthlyEstimate(monthlyRevenue: number | null, tibId: TibId): Estimate {
  const tier = getTier(tibId);
  if (!tier.eligible) return { status: "ineligible" };
  if (monthlyRevenue === null || !Number.isFinite(monthlyRevenue) || monthlyRevenue < MIN_ANNUAL_SALES / MONTHS_PER_YEAR) {
    return { status: "incomplete" };
  }

  const revenue = Math.min(monthlyRevenue, MAX_ANNUAL_SALES / MONTHS_PER_YEAR);
  const uncapped = revenue * tier.revenueMultiple;
  const capped = uncapped > MAX_FUNDING_AMOUNT;
  const fundingAmount = Math.round(Math.min(uncapped, MAX_FUNDING_AMOUNT));

  const totalPayback = fundingAmount * tier.factorRate;
  const monthlyPayment = totalPayback / tier.termMonths;
  const weeklyPayment = totalPayback / (tier.termMonths * WEEKS_PER_MONTH);

  return {
    status: "ok",
    fundingAmount,
    totalPayback: Math.round(totalPayback),
    monthlyPayment: Math.round(monthlyPayment),
    weeklyPayment: Math.round(weeklyPayment),
    factorRate: tier.factorRate,
    termMonths: tier.termMonths,
    needsSpecialistReview: revenue < SMALL_OFFER_MONTHLY_REVENUE,
    capped,
  };
}

/** Low/high range for the thank-you screen: from ESTIMATE_RANGE_SPREAD below the estimate up to it. null when there is no estimate. */
export function estimateRange(estimate: Estimate): { low: number; high: number } | null {
  if (estimate.status !== "ok" || estimate.fundingAmount <= 0) return null;
  const round = (n: number) => Math.round(n / RANGE_ROUND_TO) * RANGE_ROUND_TO;
  return {
    low: Math.min(estimate.fundingAmount, round(estimate.fundingAmount * (1 - ESTIMATE_RANGE_SPREAD))),
    high: estimate.fundingAmount, // never above the headline figure the visitor saw
  };
}

/** Log scale gives the lower end of the monthly revenue range more room. */
export const SLIDER_STEPS = 1000;
const LOG_RATIO = Math.log(MAX_MONTHLY_REVENUE / MIN_MONTHLY_REVENUE);

export function clampMonthlyRevenue(value: number): number {
  if (!Number.isFinite(value)) return MIN_MONTHLY_REVENUE;
  return Math.min(MAX_MONTHLY_REVENUE, Math.max(MIN_MONTHLY_REVENUE, Math.round(value)));
}

export function sliderToMonthlyRevenue(position: number): number {
  const p = Math.min(SLIDER_STEPS, Math.max(0, position));
  if (p === 0) return MIN_MONTHLY_REVENUE;
  if (p === SLIDER_STEPS) return MAX_MONTHLY_REVENUE;
  const value = MIN_MONTHLY_REVENUE * Math.exp((LOG_RATIO * p) / SLIDER_STEPS);
  const step = value < 10_000 ? 100 : value < 100_000 ? 500 : 2_500;
  return clampMonthlyRevenue(Math.round(value / step) * step);
}

export function monthlyRevenueToSlider(revenue: number | null): number {
  if (revenue === null) return 0;
  return Math.round((Math.log(clampMonthlyRevenue(revenue) / MIN_MONTHLY_REVENUE) / LOG_RATIO) * SLIDER_STEPS);
}
