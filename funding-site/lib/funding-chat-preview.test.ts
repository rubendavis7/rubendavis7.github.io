import { describe, expect, it } from "vitest";
import { fundingChatMock, previewPrompts } from "./funding-chat-preview";

const signal = new AbortController().signal;
const send = (text: string) => fundingChatMock.reply([{ role: "visitor", text }], signal);

describe("funding chat preview", () => {
  it.each([
    [previewPrompts[0], /cannot tell you whether you qualify/],
    [previewPrompts[1], /uploads are disabled/i],
    [previewPrompts[2], /does not start or submit/],
  ])("responds to %s without suggesting it is a live service", async (prompt, expected) => {
    expect(await send(prompt)).toMatch(expected);
  });

  it("uses a neutral fallback without echoing the text", async () => {
    const reply = await send("please recommend a specific deal for made-up business");
    expect(reply).toContain("preview");
    expect(reply).not.toContain("made-up business");
  });

  it("supports cancellation for a future adapter", async () => {
    const abort = new AbortController();
    abort.abort();
    await expect(fundingChatMock.reply([], abort.signal)).rejects.toMatchObject({ name: "AbortError" });
  });
});
