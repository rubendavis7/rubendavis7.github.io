import { describe, expect, it, vi } from "vitest";
import { fundingQuestionMayContainPrivateData, getFundingAnswer, safeFundingQuestion } from "./funding-chat-answer";

describe("funding chat classifier", () => {
  it.each([
    ["requirements", "vary by lender"], ["documents", "four most recent"],
    ["credit", "soft credit check"], ["collateral", "generally unsecured"],
    ["products", "line of credit"], ["filing", "including default"], ["apply", "Start application"],
  ])("returns checked text for %s, not provider prose", async (intent, expected) => {
    const mock = vi.fn<typeof fetch>().mockResolvedValue(Response.json({ content: [{ type: "text", text: intent }] }));
    const signal = new AbortController().signal;
    expect(await getFundingAnswer("A sample question", "not-a-real-key", signal, mock)).toContain(expected);
    expect(mock).toHaveBeenCalledOnce();
    const [url, init] = mock.mock.calls[0];
    expect(url).toBe("https://api.anthropic.com/v1/messages");
    expect(JSON.parse(String(init?.body)).messages).toEqual([{ role: "user", content: "A sample question" }]);
    expect(String(init?.body)).not.toContain("not-a-real-key");
    expect(init?.signal).toBe(signal);
  });

  it.each(["<script>unexpected</script>", "__proto__", "100% guaranteed approval"])("ignores non-category results", async (text) => {
    const mock = vi.fn<typeof fetch>().mockResolvedValue(Response.json({ content: [{ type: "text", text }] }));
    const reply = await getFundingAnswer("Who qualifies?", "not-a-real-key", new AbortController().signal, mock);
    expect(reply).toContain("can't quote pricing");
    expect(reply).not.toContain(text);
  });

  it("validates size and refuses recognizable sensitive input", () => {
    expect(safeFundingQuestion(null)).toBeNull();
    expect(safeFundingQuestion("a".repeat(501))).toBeNull();
    expect(safeFundingQuestion("   ")).toBeNull();
    expect(safeFundingQuestion("  How do I apply?  ")).toBe("How do I apply?");
    expect(fundingQuestionMayContainPrivateData("demo@example.test")).toBe(true);
    expect(fundingQuestionMayContainPrivateData("555 010 9999")).toBe(true);
  });

  it("does not return an answer or expose the upstream body on failure", async () => {
    const mock = vi.fn<typeof fetch>().mockResolvedValue(new Response("Upstream private body", { status: 401 }));
    await expect(getFundingAnswer("What documents?", "not-a-real-key", new AbortController().signal, mock))
      .rejects.toThrow(/^Classifier request failed \(401\)$/);
  });
});
