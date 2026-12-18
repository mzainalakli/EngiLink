"use strict";
// Antarmuka EngiLink: terminal xterm.js yang tersambung ke ConPTY lewat pywebview.
const $ = (id) => document.getElementById(id);
let api = null;
let started = false;
let state = null;

const term = new Terminal({
  fontFamily: 'Cascadia Mono, Consolas, "Courier New", monospace',
  fontSize: 14,
  cursorBlink: true,
  scrollback: 5000,
  allowProposedApi: true,
  theme: { background: "#000000" },
});
const fit = new FitAddon.FitAddon();
term.loadAddon(fit);
term.open($("term"));

// ---- dipanggil dari Python ----
window.__termWrite = (text) => term.write(text);
window.__termExit = (code) => {
  started = false;
  $("ended-text").textContent = "Sesi selesai (kode " + code + ").";
  $("ended").classList.remove("hidden");
};
window.__banner = (text, isError, withUpdate) => showBanner(text, isError, withUpdate);
// Pemasang Claude Code selesai: jika sudah terdeteksi, langsung mulai sesi.
window.__installFinished = async () => {
  started = false;
  await refreshState();
  if (state.claude_found) {
    await startSession("claude");
  } else {
    $("setup").classList.remove("hidden");
    showBanner("Claude Code belum terdeteksi. Jika pemasangan gagal, coba lagi.", true);
  }
};

// ---- util ----
function showBanner(text, isError, withUpdate) {
  const b = $("banner");
  b.className = "banner" + (isError ? " err" : "");
  b.innerHTML = "";
  const span = document.createElement("span");
  span.className = "grow";
  span.textContent = text;
  b.appendChild(span);
  if (withUpdate) {
    const go = document.createElement("button");
    go.className = "btn primary";
    go.textContent = "Pasang sekarang";
    go.onclick = () => { go.disabled = true; api.install_update(); };
    b.appendChild(go);
  }
  const x = document.createElement("button");
  x.className = "btn"; x.textContent = "Tutup";
  x.onclick = () => b.classList.add("hidden");
  b.appendChild(x);
}

function size() {
  try { fit.fit(); } catch (e) { /* belum terlihat */ }
  return { rows: term.rows || 30, cols: term.cols || 100 };
}

async function refreshState() {
  state = await api.get_state();
  $("ver").textContent = "v" + state.version;
  $("folder").textContent = state.folder;
  return state;
}

async function startSession(kind) {
  $("ended").classList.add("hidden");
  $("setup").classList.add("hidden");
  term.reset();
  const { rows, cols } = size();
  const res = await api.start_terminal(kind || "claude", rows, cols);
  if (!res.ok) { showBanner(res.message, true); return; }
  started = true;
  term.focus();
}

async function boot() {
  api = window.pywebview.api;
  await refreshState();
  $("setup-cmd").textContent = state.install_command;
  $("setup-git").classList.toggle("hidden", state.git_found);
  if (!state.claude_found) {
    $("setup").classList.remove("hidden");
  } else {
    await startSession("claude");
  }
  refreshAutocad();
  api.check_update_quiet();
}

async function refreshAutocad() {
  const r = await api.test_autocad();
  $("acad-dot").className = "dot " + (r.ok ? "on" : "off");
  $("btn-acad").title = r.message;
  return r;
}

// ---- masukan & ukuran ----
term.onData((d) => { if (started) api.write(d); });
term.attachCustomKeyEventHandler((e) => {
  if (e.type !== "keydown") return true;
  const k = e.key.toLowerCase();
  // Ctrl+C menyalin hanya bila ada teks terpilih; selain itu tetap menjadi interupsi.
  if (e.ctrlKey && !e.shiftKey && k === "c" && term.hasSelection()) {
    navigator.clipboard.writeText(term.getSelection()); term.clearSelection(); return false;
  }
  if (e.ctrlKey && e.shiftKey && k === "c") {
    navigator.clipboard.writeText(term.getSelection()); return false;
  }
  if (e.ctrlKey && e.shiftKey && k === "v") {
    navigator.clipboard.readText().then((t) => term.paste(t)); return false;
  }
  return true;
});

let resizeTimer = null;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    const { rows, cols } = size();
    if (api && started) api.resize(rows, cols);
  }, 80);
});

// ---- tombol ----
$("btn-folder").onclick = async () => {
  const r = await api.choose_folder();
  if (r.ok) { await refreshState(); showBanner("Folder kerja diganti. Klik “Mulai ulang” agar berlaku.", false); }
};
$("btn-restart").onclick = () => startSession("claude");
$("btn-again").onclick = () => startSession("claude");
$("btn-acad").onclick = async () => {
  const r = await refreshAutocad();
  showBanner(r.message, !r.ok);
};
$("btn-update").onclick = async () => {
  const r = await api.check_update();
  showBanner(r.message, !r.ok, r.update_available);
};
$("btn-install").onclick = () => startSession("install");
$("btn-recheck").onclick = async () => {
  await refreshState();
  if (state.claude_found) startSession("claude");
  else showBanner("Claude Code masih belum terdeteksi. Selesaikan pemasangan, lalu coba lagi.", true);
};

window.addEventListener("pywebviewready", boot);
