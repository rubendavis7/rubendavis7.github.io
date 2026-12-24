const $ = (id) => document.getElementById(id);
const main = $("main"), log = $("log"), box = $("box"), send = $("send"), scroll = $("scroll");
let current = null, running = null;

function bubble(role, text) {
  const el = document.createElement("div");
  el.className = "msg " + role;
  if (role === "user") el.textContent = text; else render(el, text);
  log.append(el);
  main.classList.remove("empty");
  return el;
}
function addListen(el, text) { if (window.Voice) Voice.addListen(el, text); }
function toEnd() { scroll.scrollTop = scroll.scrollHeight; }
function ready() {
  send.disabled = !running && !box.value.trim();
  send.classList.toggle("stop", !!running);
  send.setAttribute("aria-label", running ? "Stop" : "Send");
  log.setAttribute("aria-busy", String(!!running));
}
function fit() { box.style.height = "auto"; box.style.height = Math.min(box.scrollHeight, 200) + "px"; ready(); }
function side(open) { document.body.classList.toggle("side", open); if (open) $("close").focus(); }

async function getJson(url, options) {
  const r = await fetch(url, options);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Something went wrong. Try again.");
  return body;
}
async function refresh() {
  let chats;
  try { chats = await getJson("/api/conversations"); } catch { return; }
  $("list").replaceChildren(...chats.map((c) => {
    const row = document.createElement("div"), open = document.createElement("button"), del = document.createElement("button");
    row.className = "row" + (c.id === current ? " on" : "");
    open.className = "open"; open.type = "button"; open.textContent = c.title; open.title = c.title;
    if (c.id === current) open.setAttribute("aria-current", "true");
    open.onclick = () => show(c.id);
    del.className = "del"; del.type = "button"; del.textContent = "✕"; del.setAttribute("aria-label", "Remove " + c.title);
    del.onclick = async () => {
      if (!confirm("Remove this chat from your list? Delta Capital Group keeps its copy.")) return;
      try { await getJson("/api/conversations/" + c.id, { method: "DELETE" }); } catch (e) { alert(e.message); return; }
      if (c.id === current) fresh(); else refresh();
    };
    row.append(open, del);
    return row;
  }));
}
function fresh() {
  if (window.Voice) { Voice.close(); Voice.hush(); }
  if (running) running.abort();
  current = null; history.replaceState(null, "", "/");
  log.replaceChildren(); main.classList.add("empty"); side(false); box.focus(); refresh();
}
async function show(id) {
  if (window.Voice) { Voice.close(); Voice.hush(); }
  if (running) running.abort();
  try {
    const messages = await getJson("/api/conversations/" + id);
    current = id; history.replaceState(null, "", "#" + id);
    log.replaceChildren(); messages.forEach((m) => { const el = bubble(m.role, m.text); if (m.role === "assistant") addListen(el, m.text); });
    side(false); toEnd(); refresh();
  } catch { fresh(); }
}
// onText(answerSoFar, replaced) lets voice mode read the answer aloud while it arrives.
async function ask(text, onText) {
  const mine = running = new AbortController();
  bubble("user", text);
  const el = bubble("assistant", "");
  el.classList.add("wait"); ready(); toEnd();
  let answer = "", finished = false, problem = "";
  const here = () => el.isConnected;
  try {
    const r = await fetch("/api/chat", {
      method: "POST", headers: { "Content-Type": "application/json" }, signal: mine.signal,
      body: JSON.stringify({ message: text, conversation: current }),
    });
    if (!r.ok) {
      const body = await r.json().catch(() => ({}));
      throw new Error(typeof body.detail === "string" ? body.detail : "Something went wrong. Try again.");
    }
    const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
    let rest = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      const lines = (rest + value).split("\n");
      rest = lines.pop();
      for (const line of lines) {
        const e = JSON.parse(line);
        if (e.type === "start" && here()) { current = e.conversation; history.replaceState(null, "", "#" + current); }
        if (e.type === "error") throw new Error(e.text);
        if (e.type === "done") finished = true;
        if (e.type === "text" || e.type === "replace") {
          const low = scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 80;
          answer = e.type === "text" ? answer + e.text : e.text;
          el.classList.remove("wait"); render(el, answer);
          if (onText) onText(answer, e.type === "replace");
          if (low) toEnd();
        }
      }
    }
    if (!finished) throw new Error("The connection dropped. Try again.");
  } catch (e) {
    if (e.name === "AbortError") { if (!answer) el.remove(); }
    else {
      const msg = e instanceof TypeError ? "Can't reach the chat right now. Try again in a minute." : e.message;
      problem = msg;
      if (answer) bubble("error", msg); else { el.classList.add("error"); render(el, msg); }
    }
  }
  el.classList.remove("wait");
  if (answer && el.isConnected) addListen(el, answer);
  if (running === mine) running = null;
  ready(); refresh();
  return { stopped: mine.signal.aborted, problem };
}
$("form").onsubmit = (e) => {
  e.preventDefault();
  if (running) { running.abort(); return; }
  const text = box.value.trim();
  if (!text) return;
  box.value = ""; fit(); ask(text);
};
box.oninput = fit;
box.onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!running) $("form").requestSubmit(); }
};
$("new").onclick = fresh;
$("menu").onclick = () => side(true);
$("close").onclick = $("shade").onclick = () => side(false);
document.onkeydown = (e) => { if (e.key === "Escape") { side(false); if (window.Voice) Voice.close(); } };
ready();
window.addEventListener("DOMContentLoaded", () => { if (location.hash.length > 1) show(location.hash.slice(1)); else refresh(); });
