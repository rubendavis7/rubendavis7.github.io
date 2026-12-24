import "server-only";

export function fundingChatPreviewEnabled() {
  return process.env.VERCEL_ENV === "preview" &&
    process.env.VERCEL_GIT_COMMIT_REF === "claude/funding-website-calculator-r8zpl1";
}

export function fundingChatPrivateKey() {
  return fundingChatPreviewEnabled() ? process.env.ANTHROPIC_API_KEY : undefined;
}
