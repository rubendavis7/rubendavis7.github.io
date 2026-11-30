/**
 * DEMO MODE
 *
 * While demo mode is on, the site is a preview: the apply and feedback APIs
 * validate input and answer normally, but nothing is saved, looked up or sent
 * (no disk, no Redis, no webhook, no email), and a banner says so on the
 * calculator and application pages.
 *
 * Demo mode is ON by default. It turns OFF only when the environment variable
 * LIVE_INTAKE is exactly "true".
 *
 * To go live: set LIVE_INTAKE=true and redeploy (the banner on prerendered
 * pages is decided at build time, so a redeploy is required).
 * To remove this feature entirely: make isDemoMode() return false.
 */
export function isDemoMode(): boolean {
  return process.env.LIVE_INTAKE !== "true";
}

/** Prefix for the fake reference shown in demo mode, e.g. DEMO-7K2M9QXP. */
export const DEMO_ID_PREFIX = "DEMO";

export const DEMO_BANNER_TEXT = "Preview only. Nothing you enter is submitted, saved or sent.";
