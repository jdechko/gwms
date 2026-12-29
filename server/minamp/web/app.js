"use strict";
const state = { tab: "playlists", playlist: null, status: null, encoders: null, tracks: {}, drift: {}, getting: new Set(), savingPlaylists: false };
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST", body: JSON.stringify(body),
    headers: { "Content-Type": "application/json", "X-MinAmp": "1" },
  };
  let r;
  try {
    r = await fetch(path, { credentials: "same-origin", ...opts });
  } catch (e) {
    throw new Error("Server unreachable. Are you on your home Wi-Fi?");
  }
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && path !== "/web/login") {
    showLogin();
    const err = new Error("");
    err.signedOut = true;
    throw err;
  }
  if (!r.ok) throw new Error(data.error || `Error ${r.status}`);
  return data;
}

function showError(e) {
  const box = $("error");
  if (e && e.message) { box.textContent = e.message; box.classList.remove("hidden"); }
  else box.classList.add("hidden");
}

function setBusy(text) {
  const box = $("busy");
  box.textContent = text || "";
  box.classList.toggle("hidden", !text);
}

// --- sign in ---------------------------------------------------------------
function showLogin() {
  $("nav").classList.add("hidden");
  $("back").classList.add("hidden");
  $("title").textContent = "MinAmp";
  $("view").innerHTML = `
    <section>
      <div class="label">Sign in</div>
      <form id="login" class="card" style="padding:14px">
        <div class="label">User name</div>
        <input type="text" name="username" id="username" autocomplete="username" value="MinAmp" readonly style="margin-bottom:10px">
        <div class="label">Password</div>
        <input type="password" name="password" id="password" autocomplete="current-password" placeholder="Web password">
        <div class="buttons"><button class="btn" type="submit">Sign In</button></div>
      </form>
    </section>`;
  $("login").onsubmit = async (ev) => {
    ev.preventDefault();
    try {
      await api("/web/login", { password: $("password").value });
      showError(null);
      start();
    } catch (e) { showError(e); }
  };
}

// --- loading ------------------------------------------------------------------
async function refreshStatus() {
  state.status = await api("/web/api/status");
}

async function start() {
  try {
    await refreshStatus();
    $("nav").classList.remove("hidden");
    render();
    state.encoders = (await api("/web/api/encoders")).encoders;
    if (state.tab === "playlists" && !state.playlist) render();
  } catch (e) { showError(e); }
}

// After a change the server restarts; wait until it answers again.
async function waitForRestart(message) {
  setBusy(message);
  await new Promise((r) => setTimeout(r, 2500));
  for (let i = 0; i < 20; i++) {
    try { await refreshStatus(); setBusy(null); render(); return; }
    catch (e) {
      if (e && e.signedOut) { setBusy(null); return; }
      await new Promise((r) => setTimeout(r, 1000));
    }
  }
  setBusy(null);
  showError(new Error("The server hasn't come back. Check it on the Mac."));
}

// --- views ----------------------------------------------------------------
function render() {
  document.querySelectorAll("nav button").forEach((b) =>
    b.classList.toggle("active", b.dataset.tab === state.tab));
  const inPlaylist = state.tab === "playlists" && state.playlist;
  $("back").classList.toggle("hidden", !inPlaylist);
  if (inPlaylist) return renderPlaylist(state.playlist);
  $("title").textContent = state.tab === "server" ? "Server" : "Playlists";
  return state.tab === "server" ? renderServer() : renderPlaylists();
}

function picked() {
  const s = state.status;
  return s.playlists ?? s.folders.map((f) => f.name);
}

function isPicked(name) {
  return picked().some((p) => p.toLowerCase() === name.toLowerCase());
}

function renderPlaylists() {
  const s = state.status;
  const encs = (state.encoders || []).filter((e) => e.available || e.value === s.encode);
  const options = encs.map((e) => `<option value="${esc(e.value)}" ${e.value === s.encode ? "selected" : ""}>${esc(e.label)}</option>`).join("");
  const rows = s.folders.map((f, i) => `
    <div class="row">
      <div class="main link" data-open="${i}">
        <div class="ellipsis">${esc(f.name)}</div>
        <div class="sub">${f.tracks} in folder${f.onWatch ? ` · ${f.onWatch} on watch` : ""}</div>
      </div>
      <label class="switch"><input type="checkbox" data-pick="${i}" ${isPicked(f.name) ? "checked" : ""} ${state.savingPlaylists ? "disabled" : ""}><span></span></label>
    </div>`).join("");
  $("view").innerHTML = `
    <section>
      <div class="label">Offered to the watch</div>
      <div class="card">${rows || '<div class="row sub">No playlist folders yet. Each folder in the music folder is a playlist.</div>'}</div>
    </section>
    <section style="margin-top:-6px">
      <div class="buttons"><button class="btn secondary" id="newpl">New Playlist</button></div>
    </section>
    <section>
      <div class="label">Encoding</div>
      <select id="encode" ${encs.length ? "" : "disabled"}>${options || `<option>${esc(s.encode)}</option>`}</select>
      ${s.encodeError ? `<div class="note" style="color:var(--bad)">${esc(s.encodeError)}</div>` : ""}
      ${s.encoding ? `<div class="note">${s.encoding} ${s.encoding === 1 ? "song" : "songs"} still encoding</div>` : ""}
    </section>
    <section>
      <div class="label">Watch</div>
      <div class="card"><div class="row"><div class="main">Last sync report</div><div class="sub">${reportText(s.watch)}</div></div></div>
    </section>`;
  $("encode").onchange = async (ev) => {
    if (!confirm("Change encoding? Every song is copied to the watch again.")) { ev.target.value = s.encode; return; }
    try {
      await api("/web/api/encode", { value: ev.target.value });
      state.tracks = {};
      showError(null);
      await refreshStatus(); render();
    } catch (e) { showError(e); render(); }
  };
  $("newpl").onclick = async () => {
    const name = (prompt("Name for the new playlist:") || "").trim();
    if (!name) return;
    try {
      await api("/web/api/new-playlist", { name });
      showError(null);
      await refreshStatus(); render();
    } catch (e) { showError(e); }
  };
  document.querySelectorAll("[data-open]").forEach((el) => el.onclick = () => {
    state.playlist = s.folders[+el.dataset.open].name;
    render();
  });
  document.querySelectorAll("[data-pick]").forEach((el) => el.onchange = async () => {
    if (state.savingPlaylists) { el.checked = !el.checked; return; }
    state.savingPlaylists = true;
    document.querySelectorAll("[data-pick]").forEach((cb) => { cb.disabled = true; });
    const name = s.folders[+el.dataset.pick].name;
    const names = picked().filter((p) => p.toLowerCase() !== name.toLowerCase());
    if (el.checked) names.push(name);
    try {
      await api("/web/api/playlists", { names });
      showError(null);
      await refreshStatus();
    } catch (e) { showError(e); el.checked = !el.checked; }
    finally { state.savingPlaylists = false; }
    if (state.tab === "playlists" && !state.playlist) render();
  });
}

function reportText(w) {
  if (!w || !(w.receivedAt || w.syncedAt)) return "None yet";
  const d = new Date(w.receivedAt || w.syncedAt);
  if (Number.isNaN(d.getTime())) return "None yet";
  return esc(d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) + (w.result ? `, ${w.result}` : ""));
}

function isViewingPlaylist(name) {
  return state.tab === "playlists" && state.playlist === name;
}

async function renderPlaylist(name) {
  $("title").textContent = name;
  const t = state.tracks[name];
  if (!t) {
    $("view").innerHTML = `<section><div class="note">Loading…</div></section>`;
    try {
      state.tracks[name] = await api("/web/api/tracks?name=" + encodeURIComponent(name));
      showError(null);
    } catch (e) { showError(e); return; }
    if (isViewingPlaylist(name)) renderPlaylist(name);
    return;
  }
  const inFolder = t.songs.filter((s) => s.inFolder).length;
  const onWatch = t.songs.filter((s) => s.onWatch).length;
  const inMusic = t.songs.filter((s) => s.inMusic === true).length;
  const summary = (t.musicPlaylist ? `${inMusic} in Apple Music · ` : "Folder only · ") +
    `${inFolder} in folder · ${onWatch} on watch` +
    (t.otherOnWatch ? ` · ${t.otherOnWatch} old copies on watch until it syncs` : "");
  const d = state.drift[name];
  let driftHtml = "";
  if (d) {
    const removed = d.removed.length
      ? `<div class="row"><div class="main"><div>Moved to the Trash</div><div class="sub">${d.removed.map((p) => esc(p.split("/").pop())).join(", ")}</div></div></div>`
      : d.extra.length
      ? `<div class="row"><div class="main"><div><b>Not in the Apple Music playlist: ${d.extra.length}</b></div><div class="sub">${d.extra.map((p) => esc(p.split("/").pop())).join(", ")}</div></div>
          <button class="btn small secondary" id="trash">Move to Trash</button></div>` : "";
    const missing = d.missing.map((m, i) => {
      const busy = state.getting.has(`${name}\0${m.id}`);
      return `
      <div class="row">
        <div class="main"><div class="ellipsis">${esc(m.title)}</div><div class="sub ellipsis">${esc(m.artist)}</div></div>
        ${m.canGet ? `<button class="btn small" data-get="${i}" ${busy ? "disabled" : ""}>${busy ? "Getting…" : "Get"}</button>` : ""}
      </div>`;
    }).join("");
    driftHtml = `
      <section>
        <div class="label">Drift check</div>
        <div class="card">
          ${removed}
          ${d.missing.length ? `<div class="row"><div class="main"><b>Missing from the folder: ${d.missing.length}</b></div>
            <button class="btn small secondary" id="copy">Copy List</button></div>${missing}`
            : `<div class="row">Nothing missing.</div>`}
        </div>
        ${d.missing.some((m) => m.canGet) ? `<div class="note">Get copies the Music app's own file on the Mac.</div>` : ""}
      </section>`;
  }
  const songs = t.songs.map((s) => `
    <div class="row">
      <div class="main"><div class="ellipsis">${esc(s.title)}</div><div class="sub ellipsis">${esc(s.artist)}</div></div>
      <div class="marks">
        ${s.inMusic === null ? "" : `<span>${s.inMusic ? "<b>✓</b>" : "–"} Music</span>`}
        <span>${s.inFolder ? "<b>✓</b>" : "–"} Folder</span>
        <span>${s.onWatch ? "<b>✓</b>" : "–"} Watch</span>
      </div>
    </div>`).join("");
  $("view").innerHTML = `
    <section>
      <div class="note" style="margin-top:0">${esc(summary)}</div>
      <div class="note">Watch report: ${reportText(t.watch)}</div>
      <div class="buttons">
        <button class="btn secondary" id="reload">Reload</button>
        <button class="btn secondary" id="add">Add Songs</button>
        <input type="file" id="files" multiple accept=".mp3,.m4a,audio/mpeg,audio/mp4,audio/x-m4a" class="hidden">
        ${t.musicPlaylist ? `<button class="btn" id="drift">Check Drift</button>` : ""}
      </div>
      ${t.musicPlaylist ? `<div class="note">Songs no longer in the Apple Music playlist go to the Trash.</div>` : ""}
    </section>
    ${driftHtml}
    <section>
      <div class="label">Songs</div>
      <div class="card">${songs || '<div class="row sub">No songs.</div>'}</div>
    </section>`;
  $("reload").onclick = async () => {
    delete state.tracks[name];
    try { await refreshStatus(); } catch (e) {}
    if (isViewingPlaylist(name)) renderPlaylist(name);
  };
  $("add").onclick = () => $("files").click();
  $("files").onchange = async (ev) => {
    const files = [...ev.target.files];
    ev.target.value = "";
    const failed = [];
    for (let i = 0; i < files.length; i++) {
      setBusy(`Uploading ${i + 1} of ${files.length}: ${files[i].name}`);
      try {
        const q = new URLSearchParams({ name, filename: files[i].name });
        const r = await fetch("/web/api/upload?" + q, {
          method: "POST", body: files[i], credentials: "same-origin",
          headers: { "Content-Type": "application/octet-stream", "X-MinAmp": "1" },
        });
        const data = await r.json().catch(() => ({}));
        if (r.status === 401) { setBusy(null); showLogin(); return; }
        if (!r.ok) throw new Error(data.error || `Error ${r.status}`);
      } catch (e) { failed.push(e.message === "Failed to fetch" ? `${files[i].name}: upload failed` : e.message); }
    }
    setBusy(null);
    showError(failed.length ? new Error(failed.join("; ")) : null);
    delete state.tracks[name];
    try { await refreshStatus(); } catch (e) {}
    if (isViewingPlaylist(name)) renderPlaylist(name);
  };
  if ($("drift")) $("drift").onclick = async () => {
    $("drift").disabled = true;
    setBusy("Checking drift…");
    try {
      state.drift[name] = await api("/web/api/drift", { name });
      delete state.tracks[name];
      showError(null);
    } catch (e) { showError(e); }
    setBusy(null);
    if (isViewingPlaylist(name)) renderPlaylist(name);
  };
  if ($("trash")) $("trash").onclick = async () => {
    if (!confirm(`Move ${d.extra.length} file(s) from ${name} to the Trash on the Mac?`)) return;
    $("trash").disabled = true;
    setBusy("Moving to the Trash…");
    try {
      state.drift[name] = await api("/web/api/drift", { name, remove: true });
      delete state.tracks[name];
      showError(null);
    } catch (e) { showError(e); }
    setBusy(null);
    if (isViewingPlaylist(name)) renderPlaylist(name);
  };
  if ($("copy")) $("copy").onclick = async () => {
    const text = d.missing.map((m) => `${m.artist} - ${m.title}`).join("\n");
    try { await navigator.clipboard.writeText(text); $("copy").textContent = "Copied"; }
    catch (e) { showError(new Error("Couldn't copy to the clipboard.")); }
  };
  document.querySelectorAll("[data-get]").forEach((el) => el.onclick = async () => {
    const m = d.missing[+el.dataset.get];
    const key = `${name}\0${m.id}`;
    if (state.getting.has(key)) return;
    state.getting.add(key);
    el.disabled = true;
    el.textContent = "Getting…";
    try {
      await api("/web/api/get-song", { name, id: m.id });
      const cur = state.drift[name];
      if (cur) cur.missing = cur.missing.filter((x) => x.id !== m.id);
      delete state.tracks[name];
      showError(null);
    } catch (e) {
      showError(new Error(`${m.title}: ${e.message}`));
    } finally {
      state.getting.delete(key);
    }
    if (isViewingPlaylist(name)) renderPlaylist(name);
  });
}

function renderServer() {
  const s = state.status;
  const agent = (a) => `<span class="dot ${a.running ? "on" : "off"}"></span>${a.running ? "Running" : a.loaded ? "Not running" : "Stopped"}`;
  $("view").innerHTML = `
    <section>
      <div class="label">Server</div>
      <div class="card">
        <div class="row"><div class="main">Music server</div><div>${agent(s.server)}</div></div>
        <div class="row"><div class="main">HTTPS proxy</div><div>${agent(s.caddy)}</div></div>
        <div class="row"><div class="main"><div>Music folder</div><div class="sub ellipsis">${esc(s.musicRoot)}</div></div></div>
      </div>
      <div class="buttons"><button class="btn secondary" id="restart">Restart Server</button></div>
      <div class="note">Start, stop and the music folder are in the menu bar app on the Mac.</div>
    </section>
    <section>
      <div class="label">Watch</div>
      <div class="card"><div class="row"><div class="main">Last sync report</div><div class="sub">${reportText(s.watch)}</div></div></div>
    </section>
    <section>
      <div class="label">Log</div>
      <div class="buttons"><button class="btn secondary" id="logs">View Log</button></div>
      <pre id="logbox" class="hidden" style="margin:8px 0 0;padding:10px;background:var(--card,#111);border:1px solid var(--line);border-radius:10px;font-size:11px;line-height:1.4;max-height:60vh;overflow:auto;white-space:pre-wrap;word-break:break-all"></pre>
    </section>
    <section>
      <div class="label">Change password</div>
      <form id="pwform" class="card" style="padding:14px">
        <div class="label">User name</div>
        <input type="text" name="username" autocomplete="username" value="MinAmp" readonly style="margin-bottom:10px">
        <input type="password" id="curpw" autocomplete="current-password" placeholder="Current password" required style="margin-bottom:10px">
        <input type="password" id="newpw" autocomplete="new-password" placeholder="New password (8 or more characters)" minlength="8" maxlength="128" required>
        <div class="buttons"><button class="btn" type="submit">Change Password</button></div>
        <div class="note">Signs out your other devices.</div>
      </form>
    </section>
    <section>
      <div class="buttons"><button class="btn secondary" id="logout">Sign Out</button></div>
    </section>`;
  $("restart").onclick = async () => {
    try { await api("/web/api/restart", {}); await waitForRestart("Restarting the server…"); }
    catch (e) { showError(e); }
  };
  $("logs").onclick = async () => {
    const box = $("logbox");
    try {
      const d = await api("/web/api/logs?lines=300");
      box.textContent = d.lines.length ? d.lines.join("\n") : "The log is empty.";
      box.classList.remove("hidden");
      $("logs").textContent = "Refresh Log";
      box.scrollTop = box.scrollHeight;
      showError(null);
    } catch (e) { showError(e); }
  };
  $("pwform").onsubmit = async (ev) => {
    ev.preventDefault();
    try {
      await api("/web/api/password", { current: $("curpw").value, new: $("newpw").value });
      showError(null);
      $("pwform").reset();
      alert("Password changed.");
    } catch (e) { showError(e); window.scrollTo(0, 0); }
  };
  $("logout").onclick = async () => {
    try { await api("/web/logout", {}); } catch (e) {}
    showLogin();
  };
}

document.querySelectorAll("nav button").forEach((b) => b.onclick = async () => {
  state.tab = b.dataset.tab;
  state.playlist = null;
  showError(null);
  try { await refreshStatus(); } catch (e) { showError(e); }
  render();
});
$("back").onclick = () => { state.playlist = null; render(); };
// Keeps the "still encoding" count current while the Playlists screen is showing.
setInterval(async () => {
  const onList = () => state.tab === "playlists" && !state.playlist && !$("nav").classList.contains("hidden");
  if (document.hidden || !onList()) return;
  const before = state.status.encoding;
  try { await refreshStatus(); } catch (e) { return; }
  if (onList() && state.status.encoding !== before) render();
}, 4000);
start();
