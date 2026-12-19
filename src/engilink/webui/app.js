"use strict";
// Antarmuka EngiLink: tab Chat (agen bawaan) dan tab Claude Code (terminal xterm.js + ConPTY).
const $ = (id) => document.getElementById(id);
let api = null;
let state = null;
let busy = false;

// =====================================================================
// Util
// =====================================================================
const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
function inline(h) {
  return h.replace(/`([^`\n]+)`/g, "<code>$1</code>")
          .replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>")
          .replace(/\n/g, "<br>");
}
function md(s) {
  return s.split("```").map((p, i) =>
    i % 2 ? "<pre>" + esc(p.replace(/^[\w-]*\n/, "")) + "</pre>" : inline(esc(p))).join("");
}
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

function showBanner(text, isError, withUpdate) {
  const b = $("banner");
  b.className = "banner" + (isError ? " err" : "");
  b.innerHTML = "";
  b.appendChild(el("span", "grow", text));
  if (withUpdate) {
    const go = el("button", "btn primary", "Pasang sekarang");
    go.onclick = () => { go.disabled = true; api.install_update(); };
    b.appendChild(go);
  }
  const x = el("button", "btn", "Tutup");
  x.onclick = () => b.classList.add("hidden");
  b.appendChild(x);
}

async function refreshState() {
  state = await api.get_state();
  $("ver").textContent = "v" + state.version;
  $("folder").textContent = state.folder;
  return state;
}

async function refreshAutocad() {
  const r = await api.test_autocad();
  $("acad-dot").className = "dot " + (r.ok ? "on" : "off");
  $("btn-acad").title = r.message;
  return r;
}

// =====================================================================
// Terminal Claude Code
// =====================================================================
const term = new Terminal({
  fontFamily: 'Cascadia Mono, Consolas, "Courier New", monospace',
  fontSize: 14, cursorBlink: true, scrollback: 5000, allowProposedApi: true,
  theme: { background: "#000000" },
});
const fit = new FitAddon.FitAddon();
term.loadAddon(fit);
let termOpened = false;
let termStarted = false;       // ada proses di terminal
let termEverStarted = false;

function ensureTermOpen() {
  if (!termOpened) { term.open($("term")); termOpened = true; }
}
function termSize() {
  try { fit.fit(); } catch (e) { /* belum terlihat */ }
  return { rows: term.rows || 30, cols: term.cols || 100 };
}

window.__termWrite = (text) => term.write(text);
window.__termExit = (code) => {
  termStarted = false;
  $("ended-text").textContent = "Sesi selesai (kode " + code + ").";
  $("ended").classList.remove("hidden");
};
window.__installFinished = async () => {
  termStarted = false;
  await refreshState();
  if (state.claude_found) {
    await startTerminal("claude");
  } else {
    $("setup").classList.remove("hidden");
    showBanner("Claude Code belum terdeteksi. Jika pemasangan gagal, coba lagi.", true);
  }
};

async function startTerminal(kind) {
  ensureTermOpen();
  $("ended").classList.add("hidden");
  $("setup").classList.add("hidden");
  term.reset();
  const { rows, cols } = termSize();
  const res = await api.start_terminal(kind || "claude", rows, cols);
  if (!res.ok) { showBanner(res.message, true); return; }
  termStarted = true;
  termEverStarted = true;
  term.focus();
}

async function enterTerminal() {
  ensureTermOpen();
  await refreshState();
  $("setup-git").classList.toggle("hidden", state.git_found);
  if (!state.claude_found) { $("setup").classList.remove("hidden"); return; }
  if (!termEverStarted) { await startTerminal("claude"); return; }
  const { rows, cols } = termSize();
  if (termStarted) api.resize(rows, cols);
  term.focus();
}

term.onData((d) => { if (termStarted) api.write(d); });
term.attachCustomKeyEventHandler((e) => {
  if (e.type !== "keydown") return true;
  const k = e.key.toLowerCase();
  // Ctrl+C menyalin hanya bila ada teks terpilih; selain itu tetap menjadi interupsi.
  if (e.ctrlKey && !e.shiftKey && k === "c" && term.hasSelection()) {
    navigator.clipboard.writeText(term.getSelection()); term.clearSelection(); return false;
  }
  if (e.ctrlKey && e.shiftKey && k === "c") { navigator.clipboard.writeText(term.getSelection()); return false; }
  if (e.ctrlKey && e.shiftKey && k === "v") { navigator.clipboard.readText().then((t) => term.paste(t)); return false; }
  return true;
});

let resizeTimer = null;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    if (api && termStarted && !$("view-term").classList.contains("hidden")) {
      const { rows, cols } = termSize();
      api.resize(rows, cols);
    }
  }, 80);
});

// =====================================================================
// Chat
// =====================================================================
const TOOL_LABELS = {
  draw_line: "Menggambar garis", draw_circle: "Menggambar lingkaran",
  draw_rectangle: "Menggambar persegi panjang", add_text: "Menambah teks",
  list_layers: "Membaca daftar layer", create_layer: "Membuat layer",
  get_entities: "Membaca isi gambar", get_drawing_preview: "Memeriksa hasil (pratinjau)",
  save_document: "Menyimpan gambar", run_command: "Menjalankan perintah AutoCAD",
  run_script: "Menjalankan script", autocad_status: "Mengecek koneksi AutoCAD",
  engilink_version: "Mengecek versi EngiLink", draw_polyline: "Menggambar polyline",
  draw_arc: "Menggambar busur", baca_lampiran: "Membaca lampiran", add_dimension: "Menambah dimensi",
};
const EXAMPLES = [
  "Gambar persegi panjang 100x50 mm",
  "Buat denah ruangan 4 x 5 m dengan satu pintu dan satu jendela",
  "Apa saja layer di gambar ini?",
  "Gambar tempat sampah tampak depan, tinggi 650 mm",
];
let cur = null, curBubble = null, curText = "";
const toolBoxes = {};
let totalIn = 0, totalOut = 0;

function scrollDown() { const m = $("messages"); m.scrollTop = m.scrollHeight; }

function addUser(text, files) {
  const wrap = el("div", "msg user");
  const bubble = el("div", "bubble", text);
  if (files && files.length) {
    const row = el("div", "files");
    files.forEach((f) => row.appendChild(el("span", "", "📎 " + f.name)));
    bubble.appendChild(row);
  }
  wrap.appendChild(bubble);
  $("messages").appendChild(wrap);
  scrollDown();
}
function addAiText(text) {
  const wrap = el("div", "msg ai");
  const b = el("div", "bubble");
  b.innerHTML = md(text);
  wrap.appendChild(b);
  $("messages").appendChild(wrap);
  return wrap;
}
function addError(message) {
  const wrap = el("div", "msg err");
  wrap.appendChild(el("div", "bubble", message));
  $("messages").appendChild(wrap);
  scrollDown();
}
function appendAi(delta) {
  if (!cur) {
    cur = el("div", "msg ai");
    curBubble = el("div", "bubble typing");
    cur.appendChild(curBubble);
    $("messages").appendChild(cur);
    curText = "";
  }
  curText += delta;
  curBubble.innerHTML = md(curText);
  scrollDown();
}
function endAi() {
  if (curBubble) curBubble.classList.remove("typing");
  cur = curBubble = null;
}
function summarize(input) {
  const s = Object.entries(input || {}).map(([k, v]) =>
    k + "=" + (typeof v === "string" && v.length > 40 ? v.slice(0, 40) + "…" : v)).join(", ");
  return s.length > 90 ? s.slice(0, 90) + "…" : s;
}
function addTool(ev) {
  endAi();
  const wrap = el("div", "tool");
  const box = el("div", "box");
  const st = el("span", "st", "⏳");
  box.appendChild(st);
  box.appendChild(document.createTextNode(TOOL_LABELS[ev.name] || ev.name));
  box.appendChild(el("span", "args", summarize(ev.input)));
  wrap.appendChild(box);
  $("messages").appendChild(wrap);
  toolBoxes[ev.id] = { st, box };
  scrollDown();
}
function finishTool(ev) {
  const t = toolBoxes[ev.id];
  if (!t) return;
  t.st.textContent = ev.ok ? "✓" : "✗";
  t.st.className = "st " + (ev.ok ? "ok" : "bad");
  if (!ev.ok && ev.text) t.box.appendChild(el("div", "args", ev.text));
  if (ev.image) {
    const img = document.createElement("img");
    img.onload = scrollDown;
    img.title = "Klik untuk memperbesar";
    img.onclick = () => img.classList.toggle("big");
    img.src = "data:" + ev.mime + ";base64," + ev.image;
    t.box.appendChild(img);
  }
  scrollDown();
}
function addConfirm(ev) {
  endAi();
  const wrap = el("div", "tool confirm");
  const box = el("div", "box");
  const WHAT = { run_command: "menjalankan perintah AutoCAD", run_script: "menjalankan script",
                 save_document: "menyimpan gambar Anda" };
  const what = WHAT[ev.name] || "menjalankan " + ev.name;
  const detail = ev.input.command || ev.input.path || "";
  box.appendChild(el("div", "", "Claude ingin " + what + (detail ? ":" : ".")));
  if (detail) box.appendChild(el("code", "", detail));
  const btns = el("div", "btns");
  const decide = (allow, always) => {
    api.chat_confirm(ev.id, allow, always);
    btns.replaceWith(el("div", "args", allow ? "Diizinkan." : "Ditolak."));
  };
  const yes = el("button", "btn primary", "Izinkan");
  yes.onclick = () => decide(true, false);
  const no = el("button", "btn", "Tolak");
  no.onclick = () => decide(false, false);
  const all = el("button", "btn", "Izinkan semuanya di sesi ini");
  all.onclick = () => decide(true, true);
  btns.append(yes, no, all);
  box.appendChild(btns);
  wrap.appendChild(box);
  $("messages").appendChild(wrap);
  scrollDown();
}

let statusEl = null;
function clearStatus() { if (statusEl) { statusEl.remove(); statusEl = null; } }
function showStatus(text) {
  if (!statusEl) { statusEl = el("div", "status"); $("messages").appendChild(statusEl); }
  statusEl.textContent = text;
  scrollDown();
}

window.__chat = (ev) => {
  if (ev.type !== "status") clearStatus();
  switch (ev.type) {
    case "status": showStatus(ev.text); break;
    case "text": appendAi(ev.delta); break;
    case "tool_start": addTool(ev); break;
    case "tool_result": finishTool(ev); break;
    case "confirm": addConfirm(ev); break;
    case "usage":
      totalIn += ev.input; totalOut += ev.output;
      $("usage").textContent = "Token: " + totalIn + " masuk · " + totalOut + " keluar";
      break;
    case "error": endAi(); addError(ev.message); break;
    case "done": endAi(); setBusy(false); break;
  }
};

function setBusy(b) {
  busy = b;
  $("btn-send").textContent = b ? "Berhenti" : "Kirim";
  $("btn-undo").disabled = b;
  $("btn-new").disabled = b;
}

function renderExamples() {
  const box = $("examples");
  box.innerHTML = "";
  if ($("messages").children.length) return;
  EXAMPLES.forEach((t) => {
    const b = el("button", "", t);
    b.onclick = () => sendMessage(t);
    box.appendChild(b);
  });
}

function showChatOrOnboard() {
  const hasKey = state.has_key;
  $("onboard").classList.toggle("hidden", hasKey);
  $("chat").classList.toggle("hidden", !hasKey);
  setModelLabel();
  if (!hasKey) renderOnboard();
  if (hasKey) {
    if (!$("messages").children.length) {
      addAiText("Halo! Saya bisa menggambar di AutoCAD untuk Anda. Buka AutoCAD dengan satu " +
                "gambar aktif, lalu ceritakan apa yang ingin dibuat.");
    }
    renderExamples();
    $("chat-input").focus();
  }
}

// ---------- lampiran ----------
const MAX_FILES = 5;
const MAX_FILE_BYTES = 10 * 1024 * 1024;
let pending = [];        // {id, name, size, summary}
let uploading = 0;

const fmtSize = (n) => (n < 1048576 ? Math.max(1, Math.round(n / 1024)) + " KB" : (n / 1048576).toFixed(1) + " MB");

function renderTray() {
  const tray = $("attach-tray");
  tray.innerHTML = "";
  pending.forEach((f) => {
    const chip = el("span", "fchip");
    chip.title = f.summary || f.name;
    chip.appendChild(el("span", "nm", f.name));
    chip.appendChild(el("span", "sz", fmtSize(f.size)));
    const x = el("button", "", "×");
    x.title = "Hapus lampiran";
    x.onclick = async () => { pending = pending.filter((p) => p.id !== f.id); renderTray(); await api.attach_remove(f.id); };
    chip.appendChild(x);
    tray.appendChild(chip);
  });
  if (uploading) tray.appendChild(el("span", "fchip busy", "Membaca file…"));
  tray.classList.toggle("hidden", !pending.length && !uploading);
}

function readAsBase64(file) {
  return new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onload = () => resolve(String(fr.result).split(",")[1] || "");
    fr.onerror = () => reject(fr.error);
    fr.readAsDataURL(file);
  });
}

async function attachFiles(files) {
  for (const file of files) {
    if (pending.length >= MAX_FILES) { showBanner("Maksimal " + MAX_FILES + " lampiran per pesan.", true); break; }
    if (file.size > MAX_FILE_BYTES) { showBanner("“" + file.name + "” terlalu besar (maks 10 MB).", true); continue; }
    uploading++; renderTray();
    try {
      const r = await api.attach_data(file.name || "gambar.png", await readAsBase64(file));
      if (r.ok) pending.push(r.item); else showBanner(r.message, true);
    } catch (e) { showBanner("File tidak bisa dibaca.", true); }
    uploading--; renderTray();
  }
}

$("btn-attach").onclick = async () => {
  if (pending.length >= MAX_FILES) { showBanner("Maksimal " + MAX_FILES + " lampiran per pesan.", true); return; }
  const r = await api.attach_pick();
  (r.items || []).forEach((it) => { if (pending.length < MAX_FILES) pending.push(it); });
  (r.errors || []).forEach((m) => showBanner(m, true));
  renderTray();
};

// seret-letakkan dan tempel gambar
function hasFiles(e) { return e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files"); }
function dropZone(zoneId, maskId, onFiles) {
  const zone = $(zoneId), mask = $(maskId);
  let depth = 0;
  zone.addEventListener("dragenter", (e) => { if (hasFiles(e)) { e.preventDefault(); depth++; mask.classList.remove("hidden"); } });
  zone.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
  zone.addEventListener("dragleave", () => { depth = Math.max(0, depth - 1); if (!depth) mask.classList.add("hidden"); });
  zone.addEventListener("drop", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault(); depth = 0; mask.classList.add("hidden");
    onFiles(Array.from(e.dataTransfer.files));
  });
}
dropZone("chat", "chat-drop", attachFiles);
$("chat-input").addEventListener("paste", (e) => {
  const files = Array.from(e.clipboardData ? e.clipboardData.files : []);
  if (files.length) { e.preventDefault(); attachFiles(files); }
});
// cegah browser membuka file bila dilepas di luar area
["dragover", "drop"].forEach((t) => window.addEventListener(t, (e) => { if (hasFiles(e)) e.preventDefault(); }));

// seret file ke terminal Claude Code: disalin ke folder kerja/uploads lalu rujukannya diketik
dropZone("view-term", "term-drop", async (files) => {
  const refs = [];
  for (const file of files) {
    if (file.size > 30 * 1048576) { showBanner("“" + file.name + "” terlalu besar (maks 30 MB).", true); continue; }
    const r = await api.terminal_upload(file.name, await readAsBase64(file));
    if (r.ok) refs.push(r.ref); else showBanner(r.message, true);
  }
  if (refs.length && termStarted) { api.write(refs.join(" ") + " "); term.focus(); }
  else if (refs.length) showBanner("Mulai Claude Code dulu, lalu seret file lagi.", true);
});

async function sendMessage(text) {
  text = (text === undefined ? $("chat-input").value : text).trim();
  if ((!text && !pending.length) || busy || uploading) return;
  $("chat-input").value = "";
  autoGrow();
  $("examples").innerHTML = "";
  const files = pending;
  pending = [];
  renderTray();
  addUser(text || "Tolong lihat lampiran ini.", files);
  setBusy(true);
  const r = await api.chat_send(text, files.map((f) => f.id));
  if (!r.ok) {
    setBusy(false);
    if (r.need_key) { await refreshState(); showChatOrOnboard(); } else addError(r.message);
  }
}

function autoGrow() {
  const t = $("chat-input");
  t.style.height = "auto";
  t.style.height = Math.min(t.scrollHeight, 140) + "px";
}
$("chat-input").addEventListener("input", autoGrow);
$("chat-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); }
});
$("btn-send").onclick = () => { if (busy) api.chat_stop(); else sendMessage(); };
$("btn-undo").onclick = async () => {
  const r = await api.undo();
  showBanner(r.message, !r.ok);
};
$("btn-new").onclick = async () => {
  const r = await api.chat_reset();
  if (!r.ok) { showBanner(r.message, true); return; }
  pending = [];
  renderTray();
  $("messages").innerHTML = "";
  totalIn = totalOut = 0;
  $("usage").textContent = "";
  showChatOrOnboard();
};

// =====================================================================
// Penyedia AI, kunci API & pengaturan
// =====================================================================
let selectedProvider = null;

function renderOnboard() {
  selectedProvider = selectedProvider || state.provider;
  const cards = $("provider-cards");
  cards.innerHTML = "";
  state.providers.forEach((p) => {
    const b = el("button", "pcard" + (p.id === selectedProvider ? " sel" : "") + (p.free ? "" : " paid"));
    b.appendChild(el("b", "", p.label));
    b.appendChild(el("span", "", p.badge));
    b.onclick = () => { selectedProvider = p.id; renderOnboard(); };
    cards.appendChild(b);
  });
  const p = state.providers.find((x) => x.id === selectedProvider);
  const ol = $("provider-steps");
  ol.innerHTML = "";
  p.steps.forEach((t, i) => {
    const li = el("li", "", t);
    if (i === 0) {
      const open = el("button", "btn small", "Buka halaman");
      open.onclick = () => api.open_url(p.key_url);
      li.appendChild(open);
    }
    ol.appendChild(li);
  });
  $("key-input").placeholder = "Tempel API key (" + p.placeholder + ")";
  $("provider-note").textContent = p.note;
  $("key-msg").textContent = "";
}

async function saveKey(provider, inputId, msgId, btn) {
  const value = $(inputId).value;
  const msg = $(msgId);
  btn.disabled = true;
  msg.className = "muted";
  msg.textContent = "Menguji key…";
  const r = await api.save_key(provider, value);
  btn.disabled = false;
  msg.className = r.ok ? "" : "warn";
  msg.textContent = r.message;
  if (r.ok) {
    $(inputId).value = "";
    await refreshState();
    await fillSettings();
    showChatOrOnboard();
  }
}
$("btn-key-save").onclick = (e) => saveKey(selectedProvider || state.provider, "key-input", "key-msg", e.currentTarget);
$("btn-key-save2").onclick = (e) => saveKey(state.provider, "key-input2", "key-msg2", e.currentTarget);
$("key-input").addEventListener("keydown", (e) => { if (e.key === "Enter") $("btn-key-save").click(); });

function setModelLabel() {
  $("model-label").textContent = state.has_key ? state.provider_label + (state.model ? " · " + state.model : "") : "";
}

async function loadModels() {
  const sel = $("model-select");
  const msg = $("model-msg");
  sel.innerHTML = "";
  if (!state.has_key) { msg.textContent = "Masukkan API key untuk penyedia ini agar daftar model muncul."; return; }
  msg.textContent = "Memuat daftar model…";
  const r = await api.list_models();
  if (!r.ok) { msg.textContent = r.message; return; }
  r.models.forEach((m) => { const o = el("option", "", m.label); o.value = m.id; sel.appendChild(o); });
  if (r.current) sel.value = r.current;
  msg.textContent = state.providers.find((p) => p.id === state.provider).note;
}

async function fillSettings() {
  const ps = $("provider-select");
  ps.innerHTML = "";
  state.providers.forEach((p) => {
    const o = el("option", "", p.label + " (" + p.badge + ")");
    o.value = p.id;
    ps.appendChild(o);
  });
  ps.value = state.provider;
  $("key-state").textContent = state.has_key ? "Tersimpan: " + state.key_hint : "Belum ada key untuk penyedia ini";
  setModelLabel();
  await loadModels();
}
$("btn-settings").onclick = async () => {
  await refreshState();
  $("key-msg2").textContent = "";
  $("settings").classList.remove("hidden");
  await fillSettings();
};
$("btn-settings-close").onclick = async () => {
  $("settings").classList.add("hidden");
  await refreshState();
  setModelLabel();
  showChatOrOnboard();
};
$("provider-select").onchange = async (e) => {
  await api.set_provider(e.target.value);
  await refreshState();
  await fillSettings();
};
$("model-select").onchange = async (e) => { await api.set_model(e.target.value); await refreshState(); setModelLabel(); };
$("btn-key-open").onclick = () => api.open_url(state.providers.find((p) => p.id === state.provider).key_url);
$("btn-key-del").onclick = async () => {
  await api.delete_key(state.provider);
  await refreshState();
  await fillSettings();
};

// =====================================================================
// Tab, bar atas, tombol umum
// =====================================================================
function setTab(tab, persist) {
  const chat = tab === "chat";
  $("tab-chat").classList.toggle("active", chat);
  $("tab-term").classList.toggle("active", !chat);
  $("view-chat").classList.toggle("hidden", !chat);
  $("view-term").classList.toggle("hidden", chat);
  $("btn-folder").classList.toggle("hidden", chat);
  if (persist) api.set_mode(chat ? "chat" : "term");
  if (chat) showChatOrOnboard(); else enterTerminal();
}
$("tab-chat").onclick = () => setTab("chat", true);
$("tab-term").onclick = () => setTab("term", true);
$("btn-to-term").onclick = () => setTab("term", true);

document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-url]");
  if (b) api.open_url(b.dataset.url);
});

$("btn-folder").onclick = async () => {
  const r = await api.choose_folder();
  if (r.ok) { await refreshState(); showBanner("Folder kerja diganti. Terminal baru memakainya saat dimulai ulang.", false); }
};
$("btn-again").onclick = () => startTerminal("claude");
$("btn-acad").onclick = async () => {
  const r = await refreshAutocad();
  showBanner(r.message, !r.ok);
};
$("btn-update").onclick = async () => {
  const r = await api.check_update();
  showBanner(r.message, !r.ok, r.update_available);
};
$("btn-install").onclick = () => startTerminal("install");
$("btn-recheck").onclick = async () => {
  await refreshState();
  if (state.claude_found) startTerminal("claude");
  else showBanner("Claude Code masih belum terdeteksi. Selesaikan pemasangan, lalu coba lagi.", true);
};
window.__banner = (text, isError, withUpdate) => showBanner(text, isError, withUpdate);

async function boot() {
  api = window.pywebview.api;
  await refreshState();
  $("setup-cmd").textContent = state.install_command;
  setTab(state.mode === "term" ? "term" : "chat", false);
  refreshAutocad();
  api.check_update_quiet();
}
window.addEventListener("pywebviewready", boot);
