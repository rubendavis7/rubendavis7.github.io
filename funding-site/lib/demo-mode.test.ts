import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// Wrap the real storage and notify functions in spies so we can count calls
// while still letting them run for real in the live-mode test.
vi.mock("@/lib/storage", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/storage")>();
  return {
    ...real,
    saveApplication: vi.fn(real.saveApplication),
    saveFeedback: vi.fn(real.saveFeedback),
    findApplication: vi.fn(real.findApplication),
  };
});
vi.mock("@/lib/notify", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/notify")>();
  return {
    ...real,
    notifyNewApplication: vi.fn(real.notifyNewApplication),
    notifyFeedback: vi.fn(real.notifyFeedback),
  };
});

import { POST as apply } from "@/app/api/apply/route";
import { POST as feedback } from "@/app/api/feedback/route";
import { calculateEstimate, estimateRange } from "@/lib/calculator";
import { isDemoMode } from "@/lib/demo-mode";
import * as notify from "@/lib/notify";
import * as storage from "@/lib/storage";

const GOOD = {
  businessName: "Demo Test Co",
  industry: "Retail",
  timeInBusiness: "2-5y" as const,
  annualSales: 300_000,
  requestedAmount: 25_000,
  useOfFunds: "Inventory",
  fullName: "Test Person",
  email: "test@example.com",
  phone: "(555) 234-5678",
  consent: true,
};

// The estimate the API should return for GOOD. Derived from the calculator, not
// hard-coded, so this test keeps checking the demo bypass (not the calculator's
// math, which lib/calculator.test.ts covers) when the multiple or terms change.
const EXPECTED_ESTIMATE = estimateRange(calculateEstimate(GOOD.annualSales, GOOD.timeInBusiness));

let ipCounter = 0;
function post(url: string, body: unknown): Request {
  ipCounter += 1; // a fresh IP per request keeps the rate limiter out of the way
  return new Request(`http://localhost${url}`, {
    method: "POST",
    headers: { "content-type": "application/json", "x-forwarded-for": `10.0.0.${ipCounter}` },
    body: JSON.stringify(body),
  });
}

let dataDir: string;
let fetchSpy: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  dataDir = path.join(mkdtempSync(path.join(tmpdir(), "demo-mode-")), "data");
  vi.stubEnv("DATA_DIR", dataDir);
  vi.stubEnv("WEBHOOK_URL", "https://hooks.invalid/would-be-called");
  vi.stubEnv("RESEND_API_KEY", "test-key");
  vi.stubEnv("NOTIFY_EMAIL", "alerts@example.com");
  vi.stubEnv("KV_REST_API_URL", "");
  vi.stubEnv("UPSTASH_REDIS_REST_URL", "");
  fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("ok"));
  vi.clearAllMocks();
});

afterEach(() => {
  vi.unstubAllEnvs();
  fetchSpy.mockRestore();
  rmSync(path.dirname(dataDir), { recursive: true, force: true });
});

function expectNothingLeftTheBuilding() {
  expect(storage.saveApplication).not.toHaveBeenCalled();
  expect(storage.saveFeedback).not.toHaveBeenCalled();
  expect(storage.findApplication).not.toHaveBeenCalled();
  expect(notify.notifyNewApplication).not.toHaveBeenCalled();
  expect(notify.notifyFeedback).not.toHaveBeenCalled();
  expect(fetchSpy).not.toHaveBeenCalled(); // no webhook, no Resend, no Redis
  expect(existsSync(dataDir)).toBe(false); // nothing written to disk
}

describe("isDemoMode", () => {
  it("is on by default and for anything other than exactly LIVE_INTAKE=true", () => {
    for (const value of [undefined, "", "false", "1", "yes", "TRUE", "True", " true"]) {
      if (value === undefined) vi.stubEnv("LIVE_INTAKE", undefined as unknown as string);
      else vi.stubEnv("LIVE_INTAKE", value);
      expect(isDemoMode()).toBe(true);
    }
  });
  it("is off only when LIVE_INTAKE is exactly 'true'", () => {
    vi.stubEnv("LIVE_INTAKE", "true");
    expect(isDemoMode()).toBe(false);
  });
});

describe("demo mode (default): POST /api/apply", () => {
  it("returns the usual success shape with a DEMO id and the estimate, and saves or sends nothing", async () => {
    const res = await apply(post("/api/apply", GOOD));
    expect(res.status).toBe(201);
    const json = await res.json();
    expect(Object.keys(json).sort()).toEqual(["applicationId", "estimate", "ok"]);
    expect(json.ok).toBe(true);
    expect(json.applicationId).toMatch(/^DEMO-[2-9A-Z]{8}$/);
    expect(EXPECTED_ESTIMATE).not.toBeNull();
    expect(json.estimate).toEqual(EXPECTED_ESTIMATE);
    expectNothingLeftTheBuilding();
  });

  it("still runs normal validation first", async () => {
    const res = await apply(post("/api/apply", { ...GOOD, email: "nope", consent: false }));
    expect(res.status).toBe(422);
    const json = await res.json();
    expect(json.fieldErrors.email).toBeTruthy();
    expect(json.fieldErrors.consent).toBeTruthy();
    expectNothingLeftTheBuilding();
  });

  it("stays in demo mode for near-miss values of LIVE_INTAKE", async () => {
    vi.stubEnv("LIVE_INTAKE", "TRUE");
    const json = await (await apply(post("/api/apply", GOOD))).json();
    expect(json.applicationId).toMatch(/^DEMO-/);
    expectNothingLeftTheBuilding();
  });
});

describe("demo mode (default): POST /api/feedback", () => {
  it("returns ok without looking up the application, saving or alerting", async () => {
    const res = await feedback(post("/api/feedback", { applicationId: "DEMO-ABCD2345", rating: 4, comment: "Clear." }));
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ ok: true });
    expectNothingLeftTheBuilding();
  });

  it("still validates the rating", async () => {
    const res = await feedback(post("/api/feedback", { applicationId: "DEMO-ABCD2345", rating: 9 }));
    expect(res.status).toBe(422);
    expectNothingLeftTheBuilding();
  });
});

describe("live mode (LIVE_INTAKE=true)", () => {
  beforeEach(() => vi.stubEnv("LIVE_INTAKE", "true"));

  it("saves the application, alerts, and accepts feedback against it", async () => {
    const res = await apply(post("/api/apply", GOOD));
    expect(res.status).toBe(201);
    const { applicationId } = await res.json();
    expect(applicationId).toMatch(/^DCG-[2-9A-Z]{8}$/);
    expect(storage.saveApplication).toHaveBeenCalledTimes(1);
    expect(notify.notifyNewApplication).toHaveBeenCalledTimes(1);
    expect(fetchSpy).toHaveBeenCalledTimes(2); // webhook + Resend
    expect(readFileSync(path.join(dataDir, "applications.jsonl"), "utf8")).toContain(applicationId);

    const fb = await feedback(post("/api/feedback", { applicationId, rating: 5 }));
    expect(fb.status).toBe(200);
    expect(storage.findApplication).toHaveBeenCalledWith(applicationId);
    expect(storage.saveFeedback).toHaveBeenCalledTimes(1);
    expect(notify.notifyFeedback).toHaveBeenCalledTimes(1);
  });

  it("rejects feedback for an unknown application", async () => {
    const res = await feedback(post("/api/feedback", { applicationId: "DCG-ZZZZZZZZ", rating: 3 }));
    expect(res.status).toBe(404);
    expect(storage.saveFeedback).not.toHaveBeenCalled();
  });
});
