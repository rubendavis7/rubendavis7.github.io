import { getFundingAnswer, fundingQuestionMayContainPrivateData, safeFundingQuestion } from "@/lib/funding-chat-answer";
import { fundingChatPrivateKey } from "@/lib/funding-chat-settings";

const headers = { "Cache-Control": "no-store" };
const limit = 2048;
let minute = -1;
let requests = 0;

async function readQuestion(request: Request) {
  if (Number(request.headers.get("content-length")) > limit) return null;
  const reader = request.body?.getReader();
  if (!reader) return null;
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let total = 0;
  let json = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > limit) {
        void reader.cancel().catch(() => {});
        return null;
      }
      json += decoder.decode(value, { stream: true });
    }
    return safeFundingQuestion(JSON.parse(json + decoder.decode())?.question);
  } catch {
    return null;
  } finally {
    reader.releaseLock();
  }
}

export async function POST(request: Request) {
  const key = fundingChatPrivateKey();
  if (!key) return new Response(null, { status: 404, headers });
  const host = request.headers.get("host");
  if (!host || request.headers.get("origin") !== `https://${host}` ||
      request.headers.get("sec-fetch-site") === "cross-site") {
    return new Response(null, { status: 403, headers });
  }
  if (request.headers.get("content-type")?.split(";")[0] !== "application/json") {
    return new Response(null, { status: 415, headers });
  }
  const question = await readQuestion(request);
  if (!question) return new Response(null, { status: 400, headers });
  if (fundingQuestionMayContainPrivateData(question)) {
    return Response.json({ reply: "Please remove personal details or account numbers and ask your question again." }, { headers });
  }

  // Limits repeat calls on one warm function instance. This is not a daily account cap.
  const currentMinute = Math.floor(Date.now() / 60_000);
  if (currentMinute !== minute) {
    minute = currentMinute;
    requests = 0;
  }
  if (requests >= 20) return new Response(null, { status: 429, headers });
  requests++;
  try {
    const signal = AbortSignal.any([request.signal, AbortSignal.timeout(8000)]);
    return Response.json({ reply: await getFundingAnswer(question, key, signal) }, { headers });
  } catch (error) {
    // Record only an allowlisted status for debugging. Never log inputs or provider bodies.
    const status = error instanceof Error && /^Classifier request failed \(\d{3}\)$/.test(error.message)
      ? error.message : "Classifier unavailable";
    console.warn(status);
    return new Response(null, { status: 503, headers });
  }
}
