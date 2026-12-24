"use client";

import { ArrowUp, MessageCircleMore, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { fundingChatLive, fundingChatMock, previewPrompts, type ChatMessage } from "@/lib/funding-chat-preview";

const INTRO: ChatMessage = {
  role: "assistant",
  text: "Ask a sample question about requirements, paperwork, or applying.",
};

export function FundingChatPreview({ live }: { live: boolean }) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([live ? { role: "assistant", text: "Ask me a question about business funding." } : INTRO]);
  const [busy, setBusy] = useState(false);
  const launcher = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const thread = useRef<HTMLDivElement>(null);
  const request = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!open) return;
    heading.current?.focus({ preventScroll: true });
    const onEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      setOpen(false);
      launcher.current?.focus();
    };
    window.addEventListener("keydown", onEscape);
    return () => window.removeEventListener("keydown", onEscape);
  }, [open]);

  useEffect(() => {
    if (open && thread.current) thread.current.scrollTop = thread.current.scrollHeight;
  }, [messages, busy, open]);

  useEffect(() => () => request.current?.abort(), []);

  function close() {
    setOpen(false);
    launcher.current?.focus();
  }

  async function send(value: string) {
    const trimmed = value.trim().slice(0, 500);
    if (!trimmed || request.current) return;
    const controller = new AbortController();
    request.current = controller;
    const next: ChatMessage[] = [...messages.slice(-28), { role: "visitor", text: trimmed }];
    setText("");
    setMessages(next);
    setBusy(true);
    try {
      const reply = await (live ? fundingChatLive : fundingChatMock).reply(next.slice(-16), controller.signal);
      if (!controller.signal.aborted) setMessages([...next, { role: "assistant", text: reply }]);
    } catch {
      if (!controller.signal.aborted) {
        setMessages([...next, { role: "assistant", text: live ? "Chat couldn't answer right now. You can try again or use the application link." : "The preview couldn't answer that. You can try again." }]);
      }
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send(text);
  }

  return (
    <div className="funding-chat-widget">
      <section id={`${id}-panel`} className="funding-chat-panel" data-open={open} role="dialog"
        aria-modal="false" aria-labelledby={`${id}-title`} aria-hidden={!open} inert={!open}>
        <div className="funding-chat-header">
          <div className="funding-chat-brandIcon" aria-hidden="true"><MessageCircleMore size={21} /></div>
          <div>
            <h2 ref={heading} tabIndex={-1} id={`${id}-title`} className="funding-chat-title">Funding chat</h2>
            <p className="funding-chat-subtitle">{live ? "Private preview · live answers" : "Interactive preview · sample replies"}</p>
          </div>
          <button type="button" className="funding-chat-close" aria-label="Close funding chat" onClick={close}>
            <X size={21} aria-hidden="true" />
          </button>
        </div>
        <div className="funding-chat-thread" ref={thread} role="log" aria-label="Conversation" aria-live="polite" aria-relevant="additions text" tabIndex={0}>
          {messages.map((message, index) => (
            <div className="funding-chat-message" data-role={message.role} key={index}>
              <span className="sr-only">{message.role === "visitor" ? "You: " : "Funding chat: "}</span>{message.text}
            </div>
          ))}
          {busy && <p className="funding-chat-waiting">Replying…</p>}
          {messages.length === 1 && (
            <div className="funding-chat-examples" aria-label="Sample questions">
              {previewPrompts.map((prompt) => <button type="button" key={prompt} onClick={() => void send(prompt)}>{prompt}</button>)}
            </div>
          )}
        </div>
        <form className="funding-chat-composer" onSubmit={submit}>
          <label className="sr-only" htmlFor={`${id}-input`}>{live ? "Ask a funding question" : "Ask a sample question"}</label>
          <div className="funding-chat-inputRow">
            <input id={`${id}-input`} placeholder={live ? "Ask a funding question…" : "Ask a sample question…"} maxLength={500} value={text}
              onChange={(event) => setText(event.target.value)} autoComplete="off" />
            <button type="submit" disabled={!text.trim() || busy} aria-label="Send question">
              <ArrowUp size={19} aria-hidden="true" />
            </button>
          </div>
          {live && <a className="funding-chat-apply" href="https://deltacapitalgroup.com/ruben/" target="_blank" rel="noopener noreferrer">Start application <span aria-hidden="true">↗</span></a>}
          <p className="funding-chat-notice">{live ? "Questions are sent to Claude. Do not enter personal or financial information." : "Do not enter personal or financial information."}</p>
        </form>
      </section>
      <button ref={launcher} type="button" className="funding-chat-orb" aria-expanded={open} aria-controls={`${id}-panel`}
        aria-label={open ? "Close funding chat bubble" : "Open funding chat"} onClick={open ? close : () => setOpen(true)}>
        {open ? <X size={24} aria-hidden="true" /> : <MessageCircleMore size={25} aria-hidden="true" />}
      </button>
    </div>
  );
}
