export type ChatMessage = { role: "visitor" | "assistant"; text: string };

/** The live adapter can send this same conversation to a server endpoint. */
export interface FundingChatEngine {
  reply(messages: readonly ChatMessage[], signal: AbortSignal): Promise<string>;
}

export const previewPrompts = [
  "What are the requirements?",
  "What documents might I need?",
  "How do I apply?",
] as const;

export const fundingChatMock: FundingChatEngine = {
  async reply(messages, signal) {
    if (signal.aborted) throw signal.reason;
    const question = messages.findLast((message) => message.role === "visitor")?.text.toLowerCase() ?? "";
    if (/\b(document|documents|paperwork|statement|statements|upload)\b/u.test(question)) {
      return "This is where the assistant will explain which documents to prepare. Uploads are disabled in this preview.";
    }
    if (/\b(apply|application|applications|start)\b/u.test(question)) {
      return "This is where the assistant will explain how to apply and point you to the right application. This chat does not start or submit an application.";
    }
    if (/\b(requirement|requirements|qualify|qualified|eligible|eligibility|credit)\b/u.test(question)) {
      return "This is where the assistant will explain the funding requirements. This preview cannot tell you whether you qualify.";
    }
    return "This is a preview of the chat. Try asking about requirements, documents, or how to apply.";
  },
};

export const fundingChatLive: FundingChatEngine = {
  async reply(messages, signal) {
    const question = messages.findLast(message => message.role === "visitor")?.text;
    if (!question) throw new Error("Question required");
    const response = await fetch("/api/funding-chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
      cache: "no-store",
      signal,
    });
    if (!response.ok) throw new Error("Funding chat unavailable");
    const data: { reply?: unknown } = await response.json();
    if (typeof data.reply !== "string" || !data.reply) throw new Error("No reply");
    return data.reply;
  },
};
