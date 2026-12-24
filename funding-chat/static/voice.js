// Talk and listen, using the speech features built into the visitor's browser.
window.Voice = (() => {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const synth = window.speechSynthesis;
  const mic = $("mic"), panel = $("voice"), orb = $("orb"), heard = $("heard");
  const lang = navigator.language || "en-US";
  let on = false, state = "", rec = null, turn = 0;
  let keep = [], reading = null, watch = 0; // keep: browsers can drop a sentence if nothing holds on to it

  const labels = {
    idle: ["Tap to talk", "Tap to talk"],
    listening: ["Listening…", "Listening. Tap to send"],
    thinking: ["Thinking…", "Thinking. Tap to stop"],
    speaking: ["Tap to interrupt", "Speaking. Tap to interrupt"],
  };
  function set(next, text) {
    state = next;
    $("state").textContent = labels[next][0];
    orb.setAttribute("aria-label", labels[next][1]);
    if (text !== undefined) heard.textContent = text;
    Orb.rest({ idle: 0.06, listening: 0.22, thinking: 0.12, speaking: 0.4 }[next]);
  }

  // ---- reading aloud ----
  function plain(text) {
    return text
      .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
      .replace(/https?:\/\/\S+/g, "the link on your screen")
      .replace(/^\s*(?:[-*•]|#{1,6})\s+/gm, "")
      .replace(/[*_`#]/g, "").trim();
  }
  function bestVoice() {
    const base = lang.slice(0, 2).toLowerCase();
    const all = synth.getVoices().filter((v) => v.lang.toLowerCase().startsWith(base));
    const score = (v) => (/natural|premium|enhanced|neural/i.test(v.name) ? 4 : 0) + (/google|siri|samantha/i.test(v.name) ? 2 : 0)
      + (v.lang.replace("_", "-").toLowerCase() === lang.toLowerCase() ? 1 : 0);
    return all.sort((a, b) => score(b) - score(a))[0];
  }
  function say(text) {
    const words = plain(text);
    if (!/[\p{L}\p{N}]/u.test(words)) return;
    const u = new SpeechSynthesisUtterance(words), voice = bestVoice();
    u.lang = voice ? voice.lang : lang;
    if (voice) u.voice = voice;
    u.onstart = u.onboundary = () => Orb.level(0.6 + Math.random() * 0.4);
    keep.push(u);
    synth.speak(u);
  }
  function hush() {
    clearInterval(watch);
    keep = [];
    if (synth) synth.cancel();
    if (reading) { reading.textContent = "Listen"; reading = null; }
  }
  // Checked by polling, because some browsers never report that speech ended.
  function whenQuiet(then) {
    let quiet = 0;
    clearInterval(watch);
    watch = setInterval(() => {
      quiet = synth.speaking || synth.pending ? 0 : quiet + 1;
      if (quiet >= 2) { clearInterval(watch); keep = []; then(); }
    }, 250);
  }
  // Reads each sentence as soon as it is complete, so speech starts before the answer is finished.
  function reader() {
    let at = 0;
    const next = (text, all) => {
      const re = /[.!?:](?=\s)|\n/g;
      let m;
      re.lastIndex = at;
      while ((m = re.exec(text))) { say(text.slice(at, re.lastIndex)); at = re.lastIndex; }
      if (all) { say(text.slice(at)); at = text.length; }
    };
    return { next, restart() { at = 0; keep = []; synth.cancel(); } };
  }
  function addListen(el, text) {
    if (!synth) return;
    const b = document.createElement("button");
    b.type = "button"; b.className = "listen"; b.textContent = "Listen";
    b.onclick = () => {
      const mine = reading === b;
      close(); hush();
      if (mine) return;
      reading = b; b.textContent = "Stop";
      reader().next(text, true);
      whenQuiet(hush);
    };
    el.after(b);
  }

  // ---- conversation ----
  function drop() { if (rec) { const r = rec; rec = null; r.onend = r.onresult = r.onerror = null; r.abort(); } }
  const problems = {
    "not-allowed": "The microphone is blocked. Allow it in your browser's site settings, then tap the orb.",
    "service-not-allowed": "Voice is turned off in this browser. Try opening this page in Chrome or Safari.",
    "audio-capture": "No microphone found.",
    network: "Voice needs an internet connection. You can still type.",
    "language-not-supported": "Voice doesn't support your browser's language. You can still type.",
  };
  function listen() {
    drop();
    const mine = ++turn, r = rec = new Recognition();
    let words = "", failed = "";
    r.lang = lang; r.interimResults = true; r.continuous = false;
    r.onresult = (e) => {
      words = Array.from(e.results, (x) => x[0].transcript).join(" ").replace(/\s+/g, " ").trim();
      heard.textContent = words;
      Orb.level(0.55 + Math.random() * 0.45);
    };
    r.onspeechstart = () => Orb.level(0.7);
    r.onerror = (e) => { failed = problems[e.error] || ""; };
    r.onend = () => {
      if (mine !== turn) return;
      rec = null;
      if (words) answer(words.slice(0, 4000)); else set("idle", failed);
    };
    set("listening", "");
    try { r.start(); } catch { rec = null; set("idle", ""); }
  }
  async function answer(words) {
    const mine = ++turn, read = reader();
    let latest = "";
    set("thinking", "");
    const result = await ask(words, (text, replaced) => {
      if (mine !== turn) return;
      if (replaced) read.restart();
      latest = text;
      read.next(text, false);
      if (keep.length && state !== "speaking") set("speaking", "");
    });
    if (mine !== turn || result.stopped) return;
    read.next(latest, true);
    if (result.problem) say(result.problem);
    if (keep.length) set("speaking", "");
    whenQuiet(() => { if (mine === turn) { if (result.problem) set("idle", ""); else listen(); } });
  }
  function interrupt() { turn++; hush(); if (running) running.abort(); }
  function open() {
    interrupt();
    on = true; main.classList.add("voice"); panel.hidden = $("voicenote").hidden = false;
    Orb.start();
    // iPhones only allow speech later if something is spoken during the tap.
    if (synth) { const u = new SpeechSynthesisUtterance(" "); u.volume = 0; synth.speak(u); }
    listen(); orb.focus(); toEnd();
  }
  function close() {
    if (!on) return;
    on = false; interrupt(); drop(); Orb.stop();
    main.classList.remove("voice"); panel.hidden = $("voicenote").hidden = true;
    box.focus();
  }
  orb.onclick = () => {
    if (state === "listening") { if (rec) rec.stop(); }
    else { interrupt(); listen(); }
  };
  mic.onclick = open;
  $("end").onclick = close;
  document.addEventListener("visibilitychange", () => { if (document.hidden) { close(); hush(); } });
  addEventListener("pagehide", hush);
  if (synth) synth.getVoices(); // starts loading the list
  mic.hidden = !(Recognition && synth);
  return { addListen, close, hush };
})();
