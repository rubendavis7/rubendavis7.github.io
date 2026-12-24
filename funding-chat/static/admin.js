const $ = (id) => document.getElementById(id);
const when = (t) => new Date(t * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
const by = { visitor: "Visitor", claude: "Claude", ollama: "Ollama", quick: "Quick answer" };
let offset = 0, turn = 0;
async function get(url, options) {
  const r = await fetch(url, options);
  if (!r.ok) throw new Error("Could not load. Reload the page.");
  return r.json();
}
function note(text) { const p = document.createElement("p"); p.className = "msg error"; p.textContent = text; return p; }
async function load(reset) {
  const mine = ++turn;
  if (reset) offset = 0;
  try {
    const rows = await get(`/admin/api/conversations?offset=${offset}&q=${encodeURIComponent($("q").value)}`);
    if (mine !== turn) return;
    if (reset) $("chats").replaceChildren();
    offset += rows.length;
    $("more").hidden = rows.length < 200;
    if (!offset) $("chats").append(note($("q").value ? "Nothing matches." : "No conversations yet."));
    for (const c of rows) {
      const b = document.createElement("button"), s = document.createElement("small");
      b.className = "chat"; b.type = "button"; b.textContent = c.title;
      s.textContent = `${when(c.updated)} · ${c.count} messages · visitor ${c.visitor}${c.hidden ? " · removed from their list" : ""}`;
      b.append(s); b.onclick = () => view(c, b); $("chats").append(b);
    }
  } catch (e) { $("chats").replaceChildren(note(e.message)); }
}
async function view(c, button) {
  document.querySelectorAll(".chat.on").forEach((x) => x.classList.remove("on"));
  button.classList.add("on");
  try {
    const nodes = (await get("/admin/api/conversations/" + c.id)).flatMap((m) => {
      const w = document.createElement("span"), d = document.createElement("div");
      w.className = "who"; w.textContent = `${by[m.source] || m.source} · ${when(m.created)}`;
      d.className = "msg " + m.role;
      if (m.role === "user") d.textContent = m.text; else render(d, m.text);
      return [w, d];
    });
    const erase = document.createElement("button");
    erase.className = "erase"; erase.type = "button"; erase.textContent = "Delete permanently";
    erase.onclick = async () => {
      if (!confirm("Delete this conversation for good? This can't be undone.")) return;
      try { await get("/admin/api/conversations/" + c.id, { method: "DELETE" }); $("view").replaceChildren(note("Deleted.")); load(true); }
      catch (e) { alert(e.message); }
    };
    $("view").replaceChildren(...nodes, erase);
  } catch (e) { $("view").replaceChildren(note(e.message)); }
}
let timer;
$("q").oninput = () => { clearTimeout(timer); timer = setTimeout(() => load(true), 250); };
$("more").onclick = () => load(false);
load(true);
get("/admin/api/status").then((s) => {
  const mode = { claude: "Claude", ollama: "Ollama on this computer", basic: "quick answers only (no AI key)" }[s.mode];
  $("status").textContent = `Answers by: ${mode}. AI answers in the last 24 hours: ${s.ai_today} of ${s.ai_limit}.` + (s.last_error ? ` Last problem: ${s.last_error}` : "");
}).catch(() => {});
