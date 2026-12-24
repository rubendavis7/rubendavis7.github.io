// Turns the assistant's text into page elements. Builds nodes, never HTML strings, so nothing in a reply can run.
function inline(parent, text) {
  const re = /\*\*(.+?)\*\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+|tel:[^\s)]+|mailto:[^\s)]+)\)|(https?:\/\/[^\s<>()*]+[^\s<>()*.,;:!?'"])/g;
  let at = 0, m;
  while ((m = re.exec(text))) {
    parent.append(text.slice(at, m.index));
    if (m[1]) {
      const b = document.createElement("strong");
      inline(b, m[1]);
      parent.append(b);
    } else {
      const a = document.createElement("a");
      a.href = m[3] || m[4];
      a.textContent = m[2] || m[4];
      if (a.href.startsWith("http")) { a.target = "_blank"; a.rel = "noopener"; }
      parent.append(a);
    }
    at = re.lastIndex;
  }
  parent.append(text.slice(at));
}
function render(el, text) {
  el.replaceChildren();
  let list = null, para = null;
  for (const raw of text.split("\n")) {
    const line = raw.trim(), item = line.match(/^(?:([-*•])|(\d+)[.)])\s+(.*)/);
    if (item) {
      const tag = item[1] ? "UL" : "OL";
      if (!list || list.tagName !== tag) {
        list = document.createElement(tag);
        if (item[2]) list.start = Number(item[2]);
        el.append(list);
      }
      const li = document.createElement("li");
      inline(li, item[3]);
      list.append(li);
      para = null;
    } else if (!line) {
      para = null;
    } else {
      list = null;
      if (para) para.append(document.createElement("br"));
      else { para = document.createElement("p"); el.append(para); }
      const heading = line.match(/^#{1,6}\s+(.*)/);
      inline(para, heading ? `**${heading[1]}**` : line);
    }
  }
}
