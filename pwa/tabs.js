/* Assistant PWA — Today / Reminders / Mail / Places tabs.
   Ported from the Telegram mini app (webapp/index.html). Loaded after app.js and wrapped in an IIFE
   because app.js declares many top-level names in the shared global scope. CSP: no inline styles, so
   dynamic styling goes through data-st="prop:value;..." which fx() applies with el.style after insertion. */
(() => {
"use strict";
/* ================================================================ setup */
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const cap1 = s => s ? s[0].toUpperCase() + s.slice(1) : "";
const APP = $("#app"), CHAT = $("#chat"), TV = $("#tabview"), LAYER = $("#tvlayer"), BAR = $("#tabbar");
const TABS = ["chat", "today", "reminders", "mail", "places"];

/* apply data-st="prop:value;prop:value" (CSP forbids style attributes in markup) */
function fx(root){
  const list = root.matches?.("[data-st]") ? [root] : [];
  root.querySelectorAll("[data-st]").forEach(e => list.push(e));
  for (const e of list) {
    for (const part of e.dataset.st.split(";")) { const i = part.indexOf(":"); if (i > 0) e.style.setProperty(part.slice(0, i).trim(), part.slice(i + 1).trim()); }
    e.removeAttribute("data-st");
  }
  return root;
}
const put = (e, html) => { e.innerHTML = html; fx(e); return e; };

/* light / dark for both roots */
const dm = matchMedia("(prefers-color-scheme: dark)");
const applyScheme = () => $$(".tv").forEach(e => { e.dataset.scheme = dm.matches ? "dark" : "light"; });
applyScheme(); dm.addEventListener?.("change", applyScheme);

const hap = {tap(){}, sel(){}, ok(){}, warn(){}, err(){}};

/* ================================================================ icons (SF-Symbols-like) */
const ic = (d, s = 17, w = 1.8, extra = "") => `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" ${extra}><g stroke-width="${w}">${d}</g></svg>`;
const P = {
  clock: '<circle cx="12" cy="12" r="8.6"/><path d="M12 7.4V12l3 2"/>',
  house: '<path d="M3.6 11.2L12 4.2l8.4 7"/><path d="M5.8 9.6V19.8h4.6v-5.2h3.2v5.2h4.6V9.6"/>',
  leave: '<path d="M10 4.2H6.4a2 2 0 0 0-2 2v11.6a2 2 0 0 0 2 2H10"/><path d="M14.6 8l4 4-4 4M18.6 12H9.4"/>',
  pin: '<path d="M12 21s-6.4-5.7-6.4-10.9a6.4 6.4 0 0 1 12.8 0C18.4 15.3 12 21 12 21z"/><circle cx="12" cy="10.2" r="2.3"/>',
  loc: '<path d="M20.2 3.8L3.8 10.6l7 2.6 2.6 7z" fill="currentColor"/>',
  repeat: '<path d="M4.5 11V9.6a3 3 0 0 1 3-3h11.5M16 3.6l3 3-3 3M19.5 13v1.4a3 3 0 0 1-3 3H5M8 20.4l-3-3 3-3"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  more: '<circle cx="5.5" cy="12" r="1.5" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.5" fill="currentColor" stroke="none"/><circle cx="18.5" cy="12" r="1.5" fill="currentColor" stroke="none"/>',
  chev: '<path d="M9 5.5l6.5 6.5L9 18.5"/>',
  env: '<rect x="3.2" y="5.6" width="17.6" height="12.8" rx="2.4"/><path d="M4 7.2l8 6 8-6"/>',
  sparkle: '<path d="M11 3.5l1.9 4.9 4.9 1.9-4.9 1.9L11 17.1l-1.9-4.9-4.9-1.9 4.9-1.9z" fill="currentColor" stroke="none"/><path d="M18.2 14.6l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z" fill="currentColor" stroke="none"/>',
  up: '<circle cx="12" cy="12" r="10" fill="currentColor" stroke="none"/><path d="M12 16.6V7.8M8.2 11.4L12 7.6l3.8 3.8" stroke="var(--card)" stroke-width="2.2"/>',
  compose: '<path d="M11 4.4H6.4a2 2 0 0 0-2 2v11.2a2 2 0 0 0 2 2h11.2a2 2 0 0 0 2-2V13"/><path d="M17.6 3.6a1.9 1.9 0 0 1 2.7 2.7l-7.6 7.6-3.5.9.9-3.5z"/>',
  bag: '<path d="M5.4 8.2h13.2l-1 11.6H6.4z"/><path d="M9 8.2V6.8a3 3 0 0 1 6 0v1.4"/>',
  play: '<rect x="3.4" y="5" width="17.2" height="14" rx="3"/><path d="M10.2 9.2v5.6l4.6-2.8z" fill="currentColor"/>',
  chart: '<path d="M5.5 19.5v-7M10 19.5V5.5M14.5 19.5v-9M19 19.5V8.5"/>',
  check: '<path d="M5 12.6l4.4 4.4L19 7.4"/>',
  list: '<path d="M4.5 6.8l1.9 1.9 3.4-3.7M4.5 13.6l1.9 1.9 3.4-3.7"/><circle cx="7" cy="19.6" r="1.6"/><path d="M13 7h7.5M13 13.8h7.5M13 19.6h7.5"/>',
  tray: '<path d="M3.6 13.4l2.6-7.2a1.6 1.6 0 0 1 1.5-1h8.6a1.6 1.6 0 0 1 1.5 1l2.6 7.2v4.4a2 2 0 0 1-2 2H5.6a2 2 0 0 1-2-2z"/><path d="M3.6 13.4h4.6l1.2 2.4h5.2l1.2-2.4h4.6"/>',
  doc: '<path d="M6.5 3.6h7.2l4 4v12.8H6.5z"/><path d="M13.4 3.8v4.2h4.2M9.4 12.4h5.2M9.4 15.8h5.2"/>',
  reply: '<path d="M9.6 6.2L4.4 11.4l5.2 5.2"/><path d="M4.8 11.4h9.4a5.4 5.4 0 0 1 5.4 5.4v1"/>',
};
const tile = (k, color, s = 18) => `<div class="tile" data-st="background:${color}">${ic(P[k], s, 2)}</div>`;
const KIND_ICON = {time: "clock", arrive: "house", leave: "leave", place_enter: "pin", place_exit: "pin"};
const KIND_COLOR = {time: "var(--red)", arrive: "var(--blue)", leave: "var(--indigo)", place_enter: "var(--orange)", place_exit: "var(--orange)"};
const CHK = `<svg viewBox="0 0 24 24" width="24" height="24"><circle class="ring" cx="12" cy="12" r="10.6"/><circle class="dot" cx="12" cy="12" r="11.4"/><path class="tick" d="M7.4 12.4l3.1 3.1 6.1-6.6"/></svg>`;

/* ================================================================ time (always UK time, like the server) */
// Display timezone: the server's configured TIMEZONE (from /api/state), else the device's own.
const _fmtOpts = {year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23", weekday: "long"};
let TZ = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
let _fmt = new Intl.DateTimeFormat("en-GB", {..._fmtOpts, timeZone: TZ});
function setTZ(z){ if (!z || z === TZ) return; try { _fmt = new Intl.DateTimeFormat("en-GB", {..._fmtOpts, timeZone: z}); TZ = z; } catch (e) {} }
function uk(ts){ const o = {}; for (const p of _fmt.formatToParts(new Date(ts * 1000))) o[p.type] = p.value;
  return {y: +o.year, mo: +o.month, d: +o.day, h: +o.hour, mi: +o.minute, wd: o.weekday}; }
const nowS = () => Date.now() / 1000;
const dayNo = p => Date.UTC(p.y, p.mo - 1, p.d) / 864e5;
const MON = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
const MONTHS = ["January","February","March","April","May","June","July","August","September","October","November","December"];
function clock(p){ if (p.h === 12 && p.mi === 0) return "midday"; if (p.h === 0 && p.mi === 0) return "midnight";
  const h = p.h % 12 || 12; return h + (p.mi ? ":" + String(p.mi).padStart(2, "0") : "") + (p.h < 12 ? "am" : "pm"); }
function delta(ts){ return dayNo(uk(ts)) - dayNo(uk(nowS())); }
function dayWord(ts){ const p = uk(ts), dd = delta(ts);
  if (dd === 0) return "Today"; if (dd === 1) return "Tomorrow"; if (dd > 1 && dd < 7) return p.wd;
  return `${p.wd.slice(0, 3)} ${p.d} ${MON[p.mo - 1]}`; }
const fmtWhen = ts => `${dayWord(ts)} at ${clock(uk(ts))}`;
function shortTime(ts){ const p = uk(ts), dd = delta(ts);
  if (dd === 0) return clock(p); if (dd === 1) return "Tomorrow, " + clock(p); if (dd > 1 && dd < 7) return `${p.wd}, ${clock(p)}`;
  return `${p.wd.slice(0, 3)} ${p.d} ${MON[p.mo - 1]}, ${clock(p)}`; }
function ago(ts){ if (!ts) return ""; const s = nowS() - ts; if (s < 60) return "now"; if (s < 3600) return Math.round(s / 60) + "m ago";
  const dd = delta(ts); if (dd === 0) return clock(uk(ts)); if (dd === -1) return "Yesterday"; const p = uk(ts); return `${p.d} ${MON[p.mo - 1]}`; }
function mailTime(ts){ if (!ts) return ""; const p = uk(ts), dd = delta(ts);
  if (dd === 0) return `${String(p.h).padStart(2, "0")}:${String(p.mi).padStart(2, "0")}`; if (dd === -1) return "Yesterday";
  if (dd > -7) return p.wd; return `${p.d} ${MON[p.mo - 1]}`; }
const localISO = ts => { const p = uk(ts), z = n => String(n).padStart(2, "0"); return `${p.y}-${z(p.mo)}-${z(p.d)}T${z(p.h)}:${z(p.mi)}`; };
function isoToTs(s){ // UK wall time -> epoch seconds
  const m = /^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)/.exec(s || ""); if (!m) return null;
  const guess = Date.UTC(+m[1], m[2] - 1, +m[3], +m[4], +m[5]) / 1000; const p = uk(guess);
  const off = Date.UTC(p.y, p.mo - 1, p.d, p.h, p.mi) / 1000 - guess; return guess - off; }
const REPEAT_LABEL = {daily: "Every day", weekdays: "Weekdays", weekly: "Every week"};

/* ================================================================ api */
async function api(path, opts = {}){
  let r;
  try { r = await fetch(path, {...opts, credentials: "same-origin", headers: {"Content-Type": "application/json"}}); }
  catch { globalThis.setOffline?.(true); throw new Error("Can't reach the assistant right now."); }
  globalThis.setOffline?.(false);
  const d = await r.json().catch(() => ({}));
  if (r.status === 401) { showLogin(); hideTabs(); throw new Error("Please sign in again."); }
  if (!r.ok) throw new Error(nice(d.error) || "Something went wrong.");
  return d;
}
const post = (p, b) => api(p, {method: "POST", body: JSON.stringify(b || {})});
function nice(m){ if (!m) return ""; if (/^Gmail error/.test(m)) return "Gmail didn't accept that just now.";
  m = cap1(String(m).split(". Pass the time")[0]); return /[.!?]$/.test(m) ? m : m + "."; }

/* ================================================================ chrome: toast, back, main button, dialogs */
const toast = t => globalThis.toast(t);
function fail(e){ hap.err(); toast(e?.message || String(e)); }
let backFn = null, mainFn = null;
function setBack(fn){ backFn = fn; $("#fakeBack").classList.toggle("on", !!fn); TV.classList.toggle("back", !!fn); }
$("#fakeBack").onclick = () => backFn && backFn();
function setMain(text, fn){ mainFn = fn; const b = $("#fakeMain"); b.textContent = text || ""; b.classList.toggle("on", !!text); b.onclick = () => mainFn && mainFn(); }
function mainBusy(on){ $("#fakeMain").disabled = on; }

function scrim(onTap){ const s = document.createElement("div"); s.className = "scrim"; LAYER.append(s);
  requestAnimationFrame(() => s.classList.add("on")); if (onTap) s.onclick = onTap; return s; }
function unmount(...els){ els.forEach(e => { e.classList.remove("on"); setTimeout(() => e.remove(), 360); }); }
function confirmBox(msg, okText = "OK", destructive = false){
  return new Promise(res => {
    const sc = scrim(), a = document.createElement("div"); a.className = "alert";
    a.innerHTML = `<p>${esc(msg)}</p><div class="ab"><button data-v="0">Cancel</button><button data-v="1" class="${destructive ? "red" : ""}">${esc(okText)}</button></div>`;
    LAYER.append(a); requestAnimationFrame(() => a.classList.add("on"));
    a.onclick = e => { const b = e.target.closest("button"); if (!b) return; unmount(a, sc); res(b.dataset.v === "1"); };
  });
}
function alertBox(msg){ return confirmBox(msg); }
function pickSheet(title, buttons){ // iOS action sheet; resolves to the chosen id or null
  return new Promise(res => {
    const sc = scrim(() => done(null)), a = document.createElement("div"); a.className = "asheet";
    a.innerHTML = `<div class="grp">${title ? `<div class="ttl">${esc(title)}</div>` : ""}${buttons.map(b => `<button data-id="${b.id}" class="${b.red ? "red" : ""}">${esc(b.text)}</button>`).join("")}</div>
      <div class="grp"><button class="b" data-id="">Cancel</button></div>`;
    LAYER.append(a); requestAnimationFrame(() => a.classList.add("on"));
    const prev = backFn; setBack(() => done(null));
    function done(v){ unmount(a, sc); setBack(prev); res(v); }
    a.onclick = e => { const b = e.target.closest("button"); if (b) done(b.dataset.id || null); };
  });
}
const openLink = u => window.open(u, "_blank", "noopener");

/* ================================================================ state + navigation */
let S = null, tab = "today", TODAY = null, TODAY_AT = 0;
const mailCache = {};
function paint(html, anim = "none"){
  const v = document.createElement("div"); v.className = "tvin"; put(v, html);
  TV.replaceChildren(v);
  if (anim !== "none") { void v.offsetWidth; v.classList.add("a-" + anim); }
}
function setPushed(on){ TV.classList.toggle("pushed", on); }
const isPushed = () => TV.classList.contains("pushed");
function setHash(t){ try { history.replaceState(null, "", "#" + t); } catch {} }
function markTab(t){ $$("#tabbar button").forEach(b => {
  const active = b.dataset.tab === t;
  b.classList.toggle("on", active);
  if (active) b.setAttribute("aria-current", "page");
  else b.removeAttribute("aria-current");
}); }
function go(t, anim = "fade", arg){ tab = t; setPushed(false); setBack(null); setMain(null); TV.scrollTop = 0;
  markTab(t); setHash(t);
  ({today: vToday, reminders: vReminders, places: vPlaces, mail: vMail})[t](anim, arg); }
async function load(){ S = await api("/api/state"); setTZ(S && S.tz); return S; }
async function refresh(){ // re-fetch and redraw the current root view in place
  if (!navigator.onLine) return;
  try { await load(); } catch (e) { return fail(e); }
  if (isPushed() || TV.hidden) return;
  const y = TV.scrollTop; ({today: vToday, reminders: vReminders, places: vPlaces, mail: () => vMail("none", curSeg)})[tab]("none"); TV.scrollTop = y;
}
/* ================================================================ reminder rows + sheet */
function remSub(r){
  if (r.kind === "time" && r.due_at) {
    const dd = delta(r.due_at), p = uk(r.due_at);
    const w = dd === 0 ? clock(p) : dd === 1 ? "Tomorrow, " + clock(p) : dd > 1 && dd < 7 ? clock(p) : shortTime(r.due_at);
    return `${ic(P[r.repeat ? "repeat" : "clock"], 13, 2)}<span>${esc(w)}${r.repeat ? " · " + REPEAT_LABEL[r.repeat] : ""}</span>`;
  }
  return `${ic(P[KIND_ICON[r.kind]] || P.clock, 13, 2)}<span>${esc(cap1(r.when || ""))}</span>`;
}
function remRow(r, ctx = ""){
  const sub = ctx === "today" && r.kind === "time" && r.due_at && delta(r.due_at) > 1 ? `${ic(P.clock, 13, 2)}<span>${esc(shortTime(r.due_at))}</span>` : remSub(r);
  return `<div class="row rem tap" data-rid="${r.id}"><button class="swdel" tabindex="-1" aria-hidden="true">Delete</button><div class="swc"><button class="chk" aria-label="Mark as done">${CHK}</button>
    <div class="grow"><div class="t">${esc(r.text)}</div><div class="s">${sub}</div></div>
    <button class="more" aria-label="More">${ic(P.more, 20)}</button></div></div>`;
}
/* iOS-style swipe left to reveal Delete (touch events; the "..." sheet stays as the fallback) */
let openSwipe = null;
function swipeRow(row, id){
  const c = row.querySelector(".swc"), W = 88; let x0 = 0, y0 = 0, base = 0, dx = 0, mode = "";
  const set = (x, snap) => { if (x) row.classList.add("sw"); else setTimeout(() => { if (!c.style.transform) row.classList.remove("sw"); }, 280); c.classList.toggle("snap", !!snap); c.style.transform = x ? `translateX(${x}px)` : ""; };
  row._close = () => { set(0, true); if (openSwipe === row) openSwipe = null; };
  c.addEventListener("touchstart", e => { const t = e.touches[0]; x0 = t.clientX; y0 = t.clientY; mode = ""; dx = 0;
    base = c.style.transform ? -W : 0; if (openSwipe && openSwipe !== row) openSwipe._close(); c.classList.remove("snap"); }, {passive: true});
  c.addEventListener("touchmove", e => { const t = e.touches[0], mx = t.clientX - x0, my = t.clientY - y0;
    if (!mode) { if (Math.abs(mx) < 8 && Math.abs(my) < 8) return; mode = Math.abs(mx) > Math.abs(my) * 1.3 ? "x" : "y"; }
    if (mode !== "x") return; row._moved = true; dx = Math.max(-W * 1.6, Math.min(0, base + mx)); set(dx); }, {passive: true});
  c.addEventListener("touchcancel", () => { row._moved = false; row._close(); });
  c.addEventListener("touchend", () => { if (mode !== "x") return; setTimeout(() => { row._moved = false; }, 350);
    if (dx < -W * 1.4) { set(-W * 1.6, true); removeRem(row, id); return; }
    if (dx < -W / 2) { set(-W, true); openSwipe = row; hap.tap(); } else row._close(); });
  row.querySelector(".swdel").onclick = e => { e.stopPropagation(); removeRem(row, id); };
}
function collapse(el){ el.style.height = el.offsetHeight + "px"; void el.offsetHeight; el.classList.add("gone"); el.style.height = "0px"; }
function bindRems(){
  $$("[data-rid]").forEach(row => {
    const id = +row.dataset.rid, r = () => S.reminders.find(x => x.id === id);
    row.querySelector(".chk").onclick = e => { e.stopPropagation(); complete(row, id); };
    row.querySelector(".more").onclick = async e => { e.stopPropagation(); const rr = r(); if (!rr) return;
      const v = await pickSheet(rr.text, [{id: "edit", text: "Edit"}, {id: "del", text: "Delete Reminder", red: true}]);
      if (v === "edit") remSheet({mode: "edit", r: rr}); else if (v === "del") removeRem(row, id); };
    swipeRow(row, id);
    row.onclick = () => { if (row._moved) { row._moved = false; return; } const rr = r(); if (rr) remSheet({mode: "edit", r: rr}); };
  });
}
async function complete(row, id){
  const btn = row.querySelector(".chk"); if (btn.classList.contains("on")) return;
  btn.classList.add("on"); hap.tap();
  const req = post(`/api/reminders/${id}`, {act: "done"});
  await sleep(520); collapse(row);
  try { const res = await req; hap.ok(); if (res.next) toast(res.toast || "Done"); await sleep(260); await refresh(); }
  catch (e) { fail(e); refresh(); }
}
async function removeRem(row, id){
  try { await post(`/api/reminders/${id}`, {act: "cancel"}); hap.warn(); collapse(row); toast("Deleted"); await sleep(300); await refresh(); }
  catch (e) { fail(e); }
}

/* natural-language bar */
const nlBar = id => `<form class="nl" id="${id}" autocomplete="off"><span class="lead-i">${ic(P.sparkle, 20)}</span>
  <input name="q" placeholder="Remind me to…" aria-label="Remind me to" enterkeyhint="send" autocapitalize="sentences" maxlength="300">
  <button class="tsend" type="submit" aria-label="Add">${ic(P.up, 30)}</button></form>`;
function bindNL(id){
  const f = $("#" + id), inp = f.q, btn = f.querySelector(".tsend");
  inp.oninput = () => f.classList.toggle("has", !!inp.value.trim());
  f.onsubmit = async e => { e.preventDefault(); const text = inp.value.trim(); if (!text || btn.disabled) return;
    btn.disabled = true; btn.innerHTML = `<span class="spin"></span>`; inp.blur(); hap.tap();
    try { const p = await post("/api/ai/parse", {text});
      remSheet({mode: "confirm", parsed: p, onAdded: () => { inp.value = ""; f.classList.remove("has"); }}); }
    catch (err) { fail(err); }
    finally { btn.disabled = false; btn.innerHTML = ic(P.up, 30); } };
}

function seg(id, opts, val){ const i = Math.max(0, opts.findIndex(o => o[0] === val));
  return `<div class="seg" id="${id}" data-st="--n:${opts.length};--i:${i}"><span class="thumb"></span>${opts.map(o => `<button type="button" data-v="${o[0]}" class="${o[0] === val ? "on" : ""}">${esc(o[1])}</button>`).join("")}</div>`; }
function bindSeg(el, fn){ el.querySelectorAll("button").forEach((b, i) => b.onclick = () => {
  el.style.setProperty("--i", i); el.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); hap.sel(); fn(b.dataset.v); }); }

function describe(m){
  const after = m.not_before && m.not_before > nowS() ? ` (after ${clock(uk(m.not_before))})` : "";
  if (m.kind === "time") { const ts = isoToTs(m.whenIso); if (!ts) return "Pick a time";
    const p = uk(ts); if (m.repeat === "daily") return `Every day at ${clock(p)}`; if (m.repeat === "weekdays") return `Weekdays at ${clock(p)}`;
    if (m.repeat === "weekly") return `Every ${p.wd} at ${clock(p)}`; return fmtWhen(ts); }
  if (m.kind === "arrive") return "When you get home" + after;
  if (m.kind === "leave") return "When you leave home" + after;
  const pl = m.place || "a place"; return (m.kind === "place_exit" ? `When you leave ${pl}` : `When you get to ${pl}`) + after;
}
function remSheet({mode, r, parsed, onAdded}){
  // mode: confirm (from the NL bar) | new (manual form) | edit
  const next = Math.ceil(nowS() / 3600) * 3600 + 3600;
  const src = parsed || r || {};
  const m = {text: src.text || "", kind: src.kind || "time", place: src.place || (S.places[0]?.name || ""), repeat: src.repeat || "",
    not_before: src.not_before || null, after: parsed?.not_before || null,
    whenIso: src.due_at ? localISO(src.due_at) : mode === "new" || (parsed && parsed.kind === "time") ? (parsed?.error ? "" : localISO(next)) : localISO(next)};
  if (mode === "new") m.whenIso = localISO(next);
  const err = parsed?.error, open = mode !== "confirm" || !!err;
  const placeKind = m.kind.startsWith("place") ? m.kind : "place_enter";
  const segKind = m.kind.startsWith("place") ? "place" : m.kind;
  const sc = scrim(() => close()), sh = document.createElement("div"); sh.className = "tsheet";
  sh.innerHTML = `<div class="grab"></div>
    <div class="shead"><button class="l" data-x>Cancel</button><div class="ttl">${mode === "edit" ? "Edit Reminder" : "New Reminder"}</div><button class="r" data-ok>${mode === "edit" ? "Save" : "Add"}</button></div>
    <div class="list mt8"><div class="pv"><div id="pvTile"></div><div class="grow"><div class="pt" id="pvT"></div><div class="pw" id="pvW"></div></div></div></div>
    <div id="pvNote"></div>
    <button class="disc ${open ? "hidden" : ""}" id="disc">Edit details ${ic(P.chev, 14, 2.2)}</button>
    <div id="form" class="${open ? "" : "hidden"}">
      <div class="cap">Reminder</div>
      <div class="list"><label class="field"><input id="fText" placeholder="Title" aria-label="Reminder title" value="${esc(m.text)}" autocapitalize="sentences"></label></div>
      <div class="cap">Remind me</div>
      <div class="segwrap pb10">${seg("fKind", [["time", "At a time"], ["arrive", "Home"], ["leave", "Leaving"], ["place", "Place"]], segKind)}</div>
      <div class="list" id="fTime"><label class="field"><span>Date</span><input id="fWhen" type="datetime-local" value="${esc(m.whenIso)}"></label>
        <label class="field"><span>Repeat</span><select id="fRep">${[["", "Never"], ["daily", "Every day"], ["weekdays", "Weekdays"], ["weekly", "Every week"]].map(o => `<option value="${o[0]}" ${o[0] === m.repeat ? "selected" : ""}>${o[1]}</option>`).join("")}</select></label></div>
      <div class="list" id="fPlace">${S.places.length ? `<label class="field"><span>Place</span><select id="fPl">${S.places.map(p => `<option ${p.name.toLowerCase() === (m.place || "").toLowerCase() ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select></label>
        <div class="field fpad">${seg("fPk", [["place_enter", "When I arrive"], ["place_exit", "When I leave"]], placeKind)}</div>`
        : `<div class="emp p16">No places yet. Add one in the Places tab.</div>`}</div>
    </div>
    ${mode === "edit" ? `<div class="list mt24"><button class="row act red" data-del>Delete Reminder</button></div>` : ""}`;
  LAYER.append(fx(sh)); requestAnimationFrame(() => sh.classList.add("on"));
  const prevBack = backFn; setBack(() => close());
  function close(){ unmount(sh, sc); setBack(prevBack); }
  const okBtn = sh.querySelector("[data-ok]");
  function draw(){
    const k = m.kind;
    put(sh.querySelector("#pvTile"), tile(KIND_ICON[k], KIND_COLOR[k], 24));
    sh.querySelector("#pvT").textContent = m.text || "New reminder";
    sh.querySelector("#pvW").textContent = describe(m);
    sh.querySelector("#fTime").classList.toggle("hidden", k !== "time");
    sh.querySelector("#fPlace").classList.toggle("hidden", !k.startsWith("place"));
    let note = "", warn = false;
    if (err && !m._touched) { note = err; warn = true; }
    else if (k === "time" && m.whenIso && isoToTs(m.whenIso) < nowS() - 60) { note = "That time has already passed."; warn = true; }
    else if (k === "arrive" && S.presence?.state === "home") note = "You're home now, so this is for the next time you get in.";
    else if (k.startsWith("place") && !S.live_on) note = "Place reminders work while your live location is shared in the chat.";
    put(sh.querySelector("#pvNote"), note ? `<div class="note ${warn ? "warn" : ""}">${esc(note)}</div>` : "");
    const valid = m.text.trim() && (k !== "time" || (m.whenIso && isoToTs(m.whenIso) > nowS() - 60)) && (!k.startsWith("place") || S.places.length);
    okBtn.disabled = !valid;
  }
  const touch = () => { m._touched = true; draw(); };
  sh.querySelector("#fText").oninput = e => { m.text = e.target.value; touch(); };
  sh.querySelector("#fWhen").onchange = e => { m.whenIso = e.target.value; touch(); };
  sh.querySelector("#fRep").onchange = e => { m.repeat = e.target.value; touch(); };
  sh.querySelector("#fPl")?.addEventListener("change", e => { m.place = e.target.value; touch(); });
  bindSeg(sh.querySelector("#fKind"), v => { m.kind = v === "place" ? (sh.querySelector("#fPk .on")?.dataset.v || "place_enter") : v;
    if (v === "place" && !m.place) m.place = S.places[0]?.name || ""; if (m.kind === "time" && !m.whenIso) m.whenIso = localISO(next); touch(); });
  const pk = sh.querySelector("#fPk"); if (pk) bindSeg(pk, v => { m.kind = v; touch(); });
  if (m.kind.startsWith("place") && !S.places.some(p => p.name.toLowerCase() === (m.place || "").toLowerCase())) m.place = S.places[0]?.name || "";
  sh.querySelector("#disc").onclick = () => { sh.querySelector("#form").classList.remove("hidden"); sh.querySelector("#disc").classList.add("hidden"); hap.sel(); };
  sh.querySelector("[data-x]").onclick = close;
  sh.querySelector("[data-del]")?.addEventListener("click", async () => { close(); const row = $(`[data-rid="${r.id}"]`);
    if (row) removeRem(row, r.id); else { await post(`/api/reminders/${r.id}`, {act: "cancel"}).catch(fail); refresh(); } });
  okBtn.onclick = async () => {
    const k = m.kind, body = {text: m.text.trim(), kind: k, place: k.startsWith("place") ? m.place : null,
      when: k === "time" ? m.whenIso : null, repeat: k === "time" ? (m.repeat || null) : null, after: k !== "time" ? m.after : null};
    okBtn.disabled = true;
    try {
      if (mode === "edit") await post(`/api/reminders/${r.id}`, {act: "edit", ...body});
      else await post("/api/reminders", body);
      hap.ok(); close(); onAdded?.(); toast(mode === "edit" ? "Saved" : "Reminder set"); await refresh();
    } catch (e) { fail(e); okBtn.disabled = false; }
  };
  draw();
  if (mode === "new") setTimeout(() => sh.querySelector("#fText").focus(), 380);
}
/* ================================================================ Today */
function greeting(){ const h = uk(nowS()).h; return `Good ${h >= 5 && h < 12 ? "morning" : h >= 12 && h < 17 ? "afternoon" : "evening"}${S.owner ? ", " + S.owner : ""}`; }
function dateLine(){ const p = uk(nowS()); return `${p.wd} ${p.d} ${MONTHS[p.mo - 1]}`; }
const skRows = (n, av) => Array.from({length: n}, () => `<div class="sk-row">${av ? `<div class="sk" data-st="width:${av}px;height:${av}px;border-radius:${av > 30 ? "50%" : "7px"}"></div>` : ""}<div class="grow"><div class="sk" data-st="width:55%;margin-bottom:8px"></div><div class="sk" data-st="width:80%"></div></div></div>`).join("");
function vToday(anim = "fade"){
  const p = S.presence || {}, now = nowS();
  const soon = S.reminders.filter(r => r.kind !== "time" || (r.due_at || 0) < now + 36 * 3600);
  const more = S.reminders.length - Math.min(soon.length, 6);
  let pres = "";
  if (p.state === "home") pres = `<span class="tchip blue">${ic(P.house, 16, 2)}<span class="txt">Home${p.since ? " · since " + clock(uk(p.since)) : ""}</span></span>`;
  else if (p.state === "away") pres = `<span class="tchip">${ic(P.loc, 15, 2, 'data-st="color:var(--indigo)"')}<span>${esc(S.where ? cap1(S.where) : "Out")}</span></span>`;
  paint(`
    <header class="lt"><div class="grow"><div class="eyebrow">${esc(dateLine())}</div><h1 class="greet">${esc(greeting())}</h1></div></header>
    <div class="tchips">${pres}
      <button class="tchip ${S.live_on ? "" : "off"}" id="liveChip">${ic(P.loc, 14, 2, `data-st="color:${S.live_on ? "var(--green)" : "var(--hint)"}"`)}<span>Live location ${S.live_on ? "on" : "off"}</span></button>
      ${S.drafts.length ? `<button class="tchip" id="draftChip">${ic(P.doc, 16, 2, 'data-st="color:var(--accent)"')}<span>${S.drafts.length} draft${S.drafts.length > 1 ? "s" : ""}</span></button>` : ""}</div>
    ${nlBar("nlT")}
    <div class="cap">Coming up</div>
    <div class="list rems">${soon.length ? soon.slice(0, 6).map(r => remRow(r, "today")).join("")
      : `<div class="emp">${ic(P.check, 34, 1.6)}<b>You're all clear</b>Nothing in the next day and a half. Tell me what to remember above.</div>`}</div>
    ${more > 0 ? `<div class="list mt8"><button class="row" data-go="reminders"><div class="grow accent">${more} more later</div><span class="chev">${ic(P.chev, 15, 2.2)}</span></button></div>` : ""}
    ${S.email ? `<div class="cap">Inbox</div><div class="list tiles" id="tInbox">${skRows(1, 29)}</div>` : ""}
    <div class="cap">Business</div><div class="list tiles" id="tBiz">${skRows(2, 29)}</div>`, anim);
  bindRems(); bindNL("nlT");
  $("[data-go]")?.addEventListener("click", () => go("reminders"));
  $("#draftChip")?.addEventListener("click", () => go("mail", "fade", "drafts"));
  $("#liveChip").onclick = () => S.live_on ? toast("Place reminders are active") : alertBox("To switch on place reminders, share your live location in the chat: paperclip, Location, Share My Live Location, Until I turn it off.");
  if (TODAY && nowS() - TODAY_AT < 90) fillToday(TODAY);
  if (!navigator.onLine && TODAY) { fillToday(TODAY); return; }
  api("/api/today").then(d => { TODAY = d; TODAY_AT = nowS(); if (tab === "today" && !isPushed()) fillToday(d); })
    .catch(() => { const b = $("#tBiz"); if (b) put(b, `<div class="emp p16">Couldn't load the figures just now.</div>`); });
}
function fillToday(d){
  const ib = $("#tInbox");
  if (ib) {
    let t, s = "";
    if (d.unread) { const n = d.unread.length; t = n ? `${n}${n >= 8 ? "+" : ""} unread` : "Nothing unread";
      s = [...new Set(d.unread.map(m => m.from))].slice(0, 3).join(", "); }
    else t = d.unread_error ? "Couldn't check just now" : "Inbox";
    put(ib, `<button class="row" id="tInboxRow">${tile("env", "var(--blue)")}<div class="grow"><div class="t1">${esc(t)}</div>${s ? `<div class="s"><span>${esc(s)}</span></div>` : ""}</div><span class="chev">${ic(P.chev, 15, 2.2)}</span></button>`);
    $("#tInboxRow").onclick = () => go("mail", "fade", d.unread?.length ? "unread" : "inbox");
  }
  const bz = $("#tBiz"), lines = d.business || [];
  if (bz) put(bz, lines.length ? lines.map(l => { const m = /^([^:]{1,24}):\s*(.+)$/.exec(l), label = m ? m[1] : "", val = m ? m[2] : l;
      const k = /tiktok/i.test(label) ? ["play", "#111"] : /shop|store|sales/i.test(label) ? ["bag", "var(--green)"] : ["chart", "var(--indigo)"];
      return `<div class="row">${tile(k[0], k[1])}<div class="grow"><div class="t">${esc(val)}</div>${label ? `<div class="s"><span>${esc(label)}</span></div>` : ""}</div></div>`; }).join("")
    : `<div class="emp p16">No figures for today yet.</div>`);
}
function groups(){
  const out = [], by = {}, trig = [];
  for (const r of S.reminders) {
    if (r.kind !== "time" || !r.due_at) { trig.push(r); continue; }
    const dd = delta(r.due_at), label = dd <= 0 ? "Today" : dd === 1 ? "Tomorrow" : dd < 7 ? uk(r.due_at).wd : "Later";
    (by[label] ||= (out.push({label, items: []}), out[out.length - 1].items)).push(r);
  }
  if (trig.length) out.push({label: "When you…", items: trig});
  return out;
}
function vReminders(anim = "fade"){
  const g = groups();
  paint(`
    <header class="lt"><div class="grow"><h1>Reminders</h1></div><button class="ibtn" id="rNew" aria-label="New reminder">${ic(P.plus, 20, 2.2)}</button></header>
    ${nlBar("nlR")}
    ${g.length ? g.map(x => `<div class="cap">${esc(x.label)}</div><div class="list rems">${x.items.map(r => remRow(r)).join("")}</div>`).join("")
      : `<div class="list mt24"><div class="emp">${ic(P.list, 40, 1.5)}<b>All clear</b>Nothing to remember. Type above and I'll take care of it.</div></div>`}
    <p class="foot mt14">Tap a reminder to edit it. Ticked-off repeating reminders move to their next date.</p>`, anim);
  bindRems(); bindNL("nlR");
  $("#rNew").onclick = () => { hap.tap(); remSheet({mode: "new"}); };
}
/* ================================================================ Places (Leaflet map from vendor/, tiles allowed by img-src in the CSP) */
let map = null, placeLayer = null;
function vPlaces(anim = "fade"){
  if (map) { map.remove(); map = null; }
  const ev = (S.events || []).slice(0, 5);
  const EVT = {arrive: ["house", "var(--blue)", () => "Got home"], leave: ["leave", "var(--indigo)", () => "Left home"],
    place_enter: ["pin", "var(--orange)", d => "Arrived at " + d], place_exit: ["pin", "var(--gray)", d => "Left " + d]};
  paint(`
    <header class="lt"><div class="grow"><h1>Places</h1></div></header>
    <div class="list tiles mt12"><button class="row" id="liveRow">${tile("loc", S.live_on ? "var(--green)" : "var(--gray)", 16)}
      <div class="grow"><div class="t">Live location ${S.live_on ? "on" : "off"}</div><div class="s"><span>${S.live_on ? "Place reminders are active." : "Share it in the chat to switch on place reminders."}</span></div></div></button></div>
    <div class="pad"><button class="btn" id="pHere">${ic(P.loc, 17)}Save current location</button></div>
    <p class="foot mt0">Saves wherever you are right now as a place.</p>
    <div class="mapw"><div id="map"></div></div>
    <p class="foot">Touch and hold the map to add a place.</p>
    <div class="cap">Saved</div>
    <div class="list tiles" id="plist">${S.places.length ? S.places.map(p => `<button class="row" data-pl="${esc(p.name)}">${tile(p.name.toLowerCase() === "home" ? "house" : "pin", p.name.toLowerCase() === "home" ? "var(--blue)" : "var(--red)")}
      <div class="grow"><div class="t">${esc(p.name)}</div><div class="s"><span>${Math.round(p.radius_m)} m${p.pending ? ` · ${p.pending} reminder${p.pending > 1 ? "s" : ""}` : ""}</span></div></div><span class="chev">${ic(P.chev, 15, 2.2)}</span></button>`).join("")
      : `<div class="emp">${ic(P.pin, 36, 1.5)}<b>No places yet</b>Tap Save current location when you're somewhere you want to remember.</div>`}</div>
    ${ev.length ? `<div class="cap">Recent</div><div class="list tiles">${ev.map(e => { const x = EVT[e.kind]; return x ? `<div class="row">${tile(x[0], x[1], 16)}<div class="grow t1">${esc(x[2](e.detail))}</div><span class="v fs15">${esc(ago(e.ts))}</span></div>` : ""; }).join("")}</div>` : ""}`, anim);
  $("#liveRow").onclick = () => S.live_on ? toast("Place reminders are active") : alertBox("In the chat, tap the paperclip, then Location, then Share My Live Location, and choose Until I turn it off.");
  $$("[data-pl]").forEach(b => b.onclick = () => placeSheet(S.places.find(p => p.name === b.dataset.pl)));
  $("#pHere").onclick = () => {
    if (!navigator.geolocation) return toast("Location isn't available on this device.");
    const b = $("#pHere"); b.disabled = true;
    navigator.geolocation.getCurrentPosition(
      pos => { b.disabled = false; placeSheet(null, {lat: pos.coords.latitude, lng: pos.coords.longitude}); },
      err => { b.disabled = false; toast(err.code === 1 ? "Location is switched off for this app. Allow it in Settings, then try again." : "Couldn't get your location just now."); },
      {enableHighAccuracy: true, timeout: 12000, maximumAge: 30000});
  };
  initMap();
}
function initMap(){
  if (!window.L) return;
  const el = $("#map"); if (!el) return;
  const last = S.last_location, first = S.places[0], c = last ? [last.lat, last.lon] : first ? [first.lat, first.lon] : [48.8584, 2.2945];
  const ios = /iP(hone|ad|od)/.test(navigator.userAgent) || window.Telegram?.WebApp?.platform === "ios";
  map = L.map(el, {zoomControl: false, attributionControl: true, tapHold: ios || undefined}).setView(c, 14);
  map.attributionControl.setPrefix(false);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {maxZoom: 19, attribution: "© OpenStreetMap"}).addTo(map);
  placeLayer = L.layerGroup().addTo(map);
  const col = getComputedStyle(TV).getPropertyValue("--accent").trim() || "#007aff";
  S.places.forEach(p => {
    const label = document.createElement("span");
    label.textContent = p.name;
    L.circle([p.lat, p.lon], {radius: p.radius_m, color: col, weight: 1.5, fillOpacity: .14})
      .addTo(placeLayer).bindTooltip(label, {permanent: true, direction: "top", offset: [0, -4]});
  });
  if (last) L.circleMarker([last.lat, last.lon], {radius: 7, color: "#fff", weight: 2.5, fillColor: "#0a84ff", fillOpacity: 1}).addTo(map);
  map.on("contextmenu", e => { hap.tap(); placeSheet(null, e.latlng); });
}
function placeSheet(p, latlng){
  const isNew = !p, col = getComputedStyle(TV).getPropertyValue("--accent").trim() || "#007aff";
  let radius = p ? Math.round(p.radius_m) : 150, preview = null;
  if (isNew && map && latlng) { preview = L.circle([latlng.lat, latlng.lng], {radius, color: col, weight: 2, dashArray: "4 4", fillOpacity: .12}).addTo(map); map.panTo([latlng.lat, latlng.lng]); }
  if (!isNew && map) map.flyTo([p.lat, p.lon], 15, {duration: .6});
  const radii = [["100", "100 m"], ["150", "150 m"], ["300", "300 m"], ["600", "600 m"]];
  const quick = ["Home", "Work", "Gym", "Shop"].filter(n => !S.places.some(x => x.name.toLowerCase() === n.toLowerCase()));
  const sc = scrim(() => close()), sh = document.createElement("div"); sh.className = "tsheet";
  sh.innerHTML = `<div class="grab"></div>
    <div class="shead"><button data-x>Cancel</button><div class="ttl">${isNew ? "New Place" : esc(p.name)}</div><button class="r" data-ok>${isNew ? "Save" : "Done"}</button></div>
    ${isNew ? `<div class="list mt8"><label class="field"><input id="pName" placeholder="Name, e.g. Gym" aria-label="Place name" maxlength="60"></label></div>
      ${quick.length ? `<div class="tones">${quick.map(n => `<button class="tone" data-q="${n}">${n}</button>`).join("")}</div>` : ""}` :
      `<p class="foot mt4">${p.pending ? `${p.pending} reminder${p.pending > 1 ? "s" : ""} waiting here.` : "No reminders here yet."}</p>`}
    <div class="cap">Radius</div><div class="segwrap pt0">${seg("pRad", radii, String([100, 150, 300, 600].includes(radius) ? radius : 150))}</div>
    ${isNew ? "" : `<div class="list mt24"><button class="row act red" data-del>Delete Place</button></div>`}`;
  LAYER.append(fx(sh)); requestAnimationFrame(() => sh.classList.add("on"));
  const prevBack = backFn; setBack(() => close());
  function close(){ unmount(sh, sc); setBack(prevBack); preview?.remove(); }
  bindSeg(sh.querySelector("#pRad"), v => { radius = +v; preview?.setRadius(radius); });
  sh.querySelectorAll("[data-q]").forEach(b => b.onclick = () => { sh.querySelector("#pName").value = b.dataset.q; hap.sel(); });
  sh.querySelector("[data-x]").onclick = close;
  sh.querySelector("[data-ok]").onclick = async () => {
    const name = isNew ? sh.querySelector("#pName").value.trim() : p.name;
    if (!name) { hap.warn(); return sh.querySelector("#pName").focus(); }
    if (!isNew && radius === Math.round(p.radius_m)) return close();
    try { await post("/api/places", {name, lat: isNew ? latlng.lat : p.lat, lon: isNew ? latlng.lng : p.lon, radius_m: radius});
      hap.ok(); close(); toast(isNew ? `Saved ${name}` : "Updated"); await refresh(); } catch (e) { fail(e); }
  };
  sh.querySelector("[data-del]")?.addEventListener("click", async () => {
    const msg = p.pending ? `Delete ${p.name}? Its ${p.pending} reminder${p.pending > 1 ? "s are" : " is"} cancelled too.` : `Delete ${p.name}?`;
    if (!(await confirmBox(msg, "Delete", true))) return;
    try { await api(`/api/places/${encodeURIComponent(p.name)}`, {method: "DELETE"}); hap.warn(); close(); toast("Deleted"); await refresh(); } catch (e) { fail(e); }
  });
  if (isNew) setTimeout(() => sh.querySelector("#pName").focus(), 380);
}

let curSeg = "inbox";
const avColor = s => { let h = 0; for (const c of s || "?") h = (h * 31 + c.charCodeAt(0)) % 360; return `linear-gradient(180deg,hsl(${h} 60% 62%),hsl(${h} 55% 48%))`; };
const avatar = (name, size = 40) => `<div class="av" data-st="background:${avColor(name)};width:${size}px;height:${size}px">${esc(((name || "?").trim()[0] || "?").toUpperCase())}</div>`;
function mailRow(m){
  return `<button class="row mrow ${m.unread ? "unread" : ""}" data-uid="${esc(m.id)}"><span class="ud"></span>${avatar(m.from)}
    <div class="grow"><div class="top"><span class="from">${esc(m.from)}</span><span class="when">${esc(mailTime(m.date))}</span></div>
    <div class="subj">${esc(m.subject)}</div><div class="snip">${esc(m.snippet)}</div></div></button>`;
}
function draftRow(d){
  return `<button class="row mrow" data-did="${d.id}"><span class="ud"></span>${avatar(d.to_addr)}
    <div class="grow"><div class="top"><span class="from">${esc(d.to_addr)}</span><span class="when">${esc(mailTime(d.updated_at))}</span></div>
    <div class="subj">${esc(d.subject)}</div><div class="snip">${esc((d.body || "").slice(0, 160))}</div></div></button>`;
}
function vMail(anim = "fade", segv){
  curSeg = segv || curSeg || "inbox";
  if (!S.email) return paint(`<header class="lt"><div class="grow"><h1>Mail</h1></div></header>
    <div class="list mt16"><div class="emp">${ic(P.env, 40, 1.5)}<b>Email isn't connected yet</b>Connect Gmail to read and draft emails.</div></div>`, anim);
  paint(`<header class="lt"><div class="grow"><h1>Mail</h1></div><button class="ibtn" id="mNew" aria-label="New email">${ic(P.compose, 19, 2)}</button></header>
    <div class="segwrap segm">${seg("mSeg", [["inbox", "Inbox"], ["unread", "Unread"], ["drafts", "Drafts" + (S.drafts.length ? " · " + S.drafts.length : "")]], curSeg)}</div>
    <div class="list avs mt12" id="mList"></div>`, anim);
  $("#mNew").onclick = () => { hap.tap(); vCompose({}); };
  bindSeg($("#mSeg"), v => { curSeg = v; showList(); });
  showList();
}
async function showList(){
  const box = $("#mList"), v = curSeg;
  if (v === "drafts") {
    put(box, S.drafts.length ? S.drafts.map(draftRow).join("") : `<div class="emp">${ic(P.doc, 36, 1.5)}<b>No drafts</b>Replies you draft here, or ask me for in the chat, wait here.</div>`);
    return box.querySelectorAll("[data-did]").forEach(r => r.onclick = () => vCompose(S.drafts.find(d => d.id == r.dataset.did)));
  }
  const draw = list => { if (curSeg !== v || !$("#mList")) return;
    put(box, list.length ? list.map(mailRow).join("") : `<div class="emp">${ic(P.tray, 36, 1.5)}<b>${v === "unread" ? "Nothing unread" : "Inbox empty"}</b>You're all caught up.</div>`);
    box.querySelectorAll("[data-uid]").forEach(r => r.onclick = () => vReader(r.dataset.uid)); };
  if (mailCache[v]) draw(mailCache[v]); else put(box, skRows(5, 40));
  try { const list = await api(`/api/mail?limit=20${v === "unread" ? "&unread=1" : ""}`); mailCache[v] = list; draw(list); }
  catch (e) { if (!mailCache[v] && curSeg === v) put(box, `<div class="emp">${esc(e.message)}</div>`); }
}
function linkify(t){ return esc(t).replace(/\bhttps?:\/\/[^\s<>"']+[^\s<>"'.,;:!?)]/g, u => `<a href="#" data-href="${u}">${u.length > 60 ? u.slice(0, 57) + "…" : u}</a>`); }
async function vReader(uid){
  setPushed(true); setMain(null); TV.scrollTop = 0;
  setBack(() => go("mail", "pop"));
  paint(`<div class="rdbody"><div class="sk" data-st="width:70%;height:22px;margin-bottom:18px"></div></div><div class="list">${skRows(1, 40)}</div>
    <div class="list mt12 p16">${[90, 96, 80, 92, 60].map(w => `<div class="sk" data-st="width:${w}%;margin:10px 0"></div>`).join("")}</div>`, "push");
  const view = TV.firstElementChild;
  let m;
  try { m = await api(`/api/mail/${encodeURIComponent(uid)}`); }
  catch (e) {
    if (!TV.hidden && TV.firstElementChild === view) paint(`<div class="list mt16"><div class="emp"><b>Couldn't open that email</b>${esc(e.message)}</div></div>`);
    return;
  }
  if (TV.hidden || TV.firstElementChild !== view) return;
  const tones = ["Friendly", "Formal", "Short", "Warm"];
  const when = m.date ? `${dayWord(m.date)} at ${clock(uk(m.date))}` : "";
  paint(`<div class="msubj">${esc(m.subject)}</div>
    <div class="mfrom">${avatar(m.from, 40)}<div class="grow"><div class="t1 fw6">${esc(m.from)}</div><div class="s"><span>${esc(m.from_addr)}${when ? " · " + esc(when) : ""}</span></div></div></div>
    <div class="list"><div class="mbody">${linkify(m.body || "")}</div></div>
    <div class="cap">Reply</div>
    <div class="list"><div class="tones" id="rTones">${tones.map((t, i) => `<button class="tone ${i ? "" : "on"}" data-t="${t}">${t}</button>`).join("")}</div>
      <label class="field"><input id="rIns" placeholder="What should it say? e.g. yes, Thursday works" enterkeyhint="go"></label></div>
    <div class="pad grid10"><button class="btn" id="rAI">${ic(P.sparkle, 18)}Draft a reply</button>
      <button class="btn tinted" id="rSelf">${ic(P.reply, 18, 2)}Write it myself</button></div>
    <p class="foot mt0">Drafts are never sent until you tap Send and confirm.</p>`);
  $$(".mbody a[data-href]").forEach(a => a.onclick = e => { e.preventDefault(); openLink(a.dataset.href); });
  let tone = "Friendly";
  $$("#rTones .tone").forEach(c => c.onclick = () => { tone = c.dataset.t; hap.sel(); $$("#rTones .tone").forEach(x => x.classList.toggle("on", x === c)); });
  $("#rIns").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); $("#rAI").click(); } };
  $("#rAI").onclick = async () => { const b = $("#rAI"); b.disabled = true; b.innerHTML = `<span class="spin"></span>Writing…`; hap.tap();
    try { const g = await post("/api/ai/draft", {instruction: $("#rIns").value, tone, reply_to_id: uid});
      const d = await post("/api/drafts", {to: m.from_addr, subject: g.subject, body: g.body, reply_to_id: uid});
      S.drafts.unshift(d); hap.ok(); vCompose(d); }
    catch (e) { fail(e); b.disabled = false; b.innerHTML = `${ic(P.sparkle, 18)}Draft a reply`; } };
  $("#rSelf").onclick = () => vCompose({to_addr: m.from_addr, reply_uid: uid,
    subject: /^re:/i.test(m.subject) ? m.subject : `Re: ${m.subject}`});
}
function vCompose(d0){
  let d = {...d0};
  setPushed(true); TV.scrollTop = 0;
  const tones = ["Friendly", "Formal", "Short", "Warm", "Fix grammar"];
  paint(`<header class="lt"><div class="grow"><h1 class="md">${d.id ? (d.in_reply_to ? "Reply" : "Draft") : "New Message"}</h1></div></header>
    <div class="list mt12">
      <label class="field"><span>To</span><input id="cTo" type="email" inputmode="email" autocapitalize="off" autocorrect="off" value="${esc(d.to_addr || "")}" placeholder="name@example.com"></label>
      <label class="field"><span>Cc</span><input id="cCc" type="email" inputmode="email" autocapitalize="off" autocorrect="off" value="${esc(d.cc || "")}"></label>
      <label class="field"><span>Subject</span><input id="cSub" value="${esc(d.subject || "")}"></label>
      <div class="bodyw"><textarea id="cBody" aria-label="Email message" placeholder="Write your message, or describe it below and let me draft it.">${esc(d.body || "")}</textarea></div></div>
    <div class="cap">Ask AI</div>
    <div class="list"><div class="tones" id="cTones">${tones.map(t => `<button class="tone" data-t="${t}">${t}</button>`).join("")}</div>
      <div class="field"><input id="cIns" placeholder="e.g. ask for a refund, polite but firm" enterkeyhint="go"><button class="go" id="cGo" aria-label="Rewrite">${ic(P.sparkle, 18)}</button></div></div>
    ${d.id ? `<div class="list mt24"><button class="row act" id="cSave">Save to Gmail Drafts</button><button class="row act red" id="cDisc">Discard Draft</button></div>` : ""}
    <p class="foot">Nothing is sent until you tap Send and confirm.</p>`, "push");
  const auto = () => { const t = $("#cBody"); t.style.height = "auto"; t.style.height = Math.max(220, t.scrollHeight) + "px"; };
  $("#cBody").oninput = auto; auto();
  const fields = () => ({to: $("#cTo").value.trim(), cc: $("#cCc").value.trim(), subject: $("#cSub").value.trim(), body: $("#cBody").value});
  const snap = JSON.stringify(fields());
  const persist = async (f = fields()) => {
    if (d.reply_uid) f = {...f, reply_to_id: d.reply_uid};
    if (!d.id) { d = await post("/api/drafts", f); S.drafts.unshift(d); }
    else { d = await post(`/api/drafts/${d.id}`, f); S.drafts = S.drafts.map(x => x.id === d.id ? d : x); }
    if (d.status !== "draft") throw new Error("That draft is no longer editable.");
    return d; };
  const leave = async () => { // keep edits to an existing draft; a new message with a recipient and text becomes a draft
    const f = fields(), changed = JSON.stringify(f) !== snap;
    if (changed && f.to.includes("@") && (d.id || f.body.trim())) { try { await persist(); toast("Saved to drafts"); } catch {} }
    go("mail", "pop", "drafts"); };
  setBack(leave);
  const rewrite = async (instruction, tone) => { const b = $("#cGo"); b.disabled = true; b.innerHTML = `<span class="spin"></span>`;
    try { if (!d.id && !$("#cBody").value.trim() && !instruction) return toast("Describe the email first");
      const canSave = () => fields().to.includes("@");
      if (d.id && canSave()) await persist();
      const cur = d.id ? null : {subject: $("#cSub").value, body: $("#cBody").value};
      const g = await post("/api/ai/draft", {instruction, tone, draft_id: d.id || null, reply_to_id: d.reply_uid || null, current: cur});
      $("#cSub").value = $("#cSub").value || g.subject; $("#cBody").value = g.body; auto(); if (canSave()) await persist(); hap.ok(); toast("Updated");
    } catch (e) { fail(e); } finally { b.disabled = false; b.innerHTML = ic(P.sparkle, 18); } };
  $$("#cTones .tone").forEach(c => c.onclick = () => { hap.tap(); rewrite(c.dataset.t === "Fix grammar" ? "Fix spelling and grammar only, keep wording" : "Rewrite in this tone", c.dataset.t); });
  $("#cGo").onclick = () => rewrite($("#cIns").value, "natural");
  $("#cIns").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); $("#cGo").click(); } };
  if (d.id) {
    $("#cSave").onclick = async () => { try { await persist(); await post(`/api/drafts/${d.id}/save`); hap.ok(); toast("Saved to Gmail drafts"); } catch (e) { fail(e); } };
    $("#cDisc").onclick = async () => { if (!(await confirmBox("Discard this draft?", "Discard", true))) return;
      try { await post(`/api/drafts/${d.id}/discard`); S.drafts = S.drafts.filter(x => x.id !== d.id); hap.warn(); toast("Discarded"); go("mail", "pop", "drafts"); } catch (e) { fail(e); } };
  }
  // Sending: only ever from the Send button, and only after the native confirm dialog.
  const view = TV.firstElementChild;
  setMain("Send", async () => {
    const f = fields();
    if (!f.to || !f.subject) { hap.warn(); return toast("Add a recipient and subject"); }
    mainBusy(true);
    try {
      const saved = await persist(f);
      if (TV.hidden || TV.firstElementChild !== view) return;
      if (saved.to_addr !== f.to) {
        toast("Check the updated recipient and tap Send again.");
        $("#cTo").value = saved.to_addr;
        return;
      }
      if (!(await confirmBox(`Send to ${f.to}?`, "Send")) || TV.hidden || TV.firstElementChild !== view) return;
      const confirmed = {to_addr: f.to, cc: f.cc, subject: f.subject, body: f.body};
      await post(`/api/drafts/${saved.id}/send`, {confirmed, version: saved.version});
      S.drafts = S.drafts.filter(x => x.id !== saved.id);
      hap.ok(); toast("Sent");
      if (!TV.hidden && TV.firstElementChild === view) go("mail", "pop");
    } catch (e) { fail(e); } finally { mainBusy(false); }
  });
}

/* ================================================================ tab bar, routing, deep links */
let ready = false;
function hideTabs(){ TV.hidden = true; BAR.hidden = true; APP.classList.remove("has-tabbar"); S = null; TODAY = null;
  Object.keys(mailCache).forEach(k => { mailCache[k] = undefined; }); setBack(null); setMain(null); }
function loadingView(){ paint(`<header class="lt"><div class="grow"><div class="sk" data-st="width:40%;margin:8px 0 12px"></div><div class="sk" data-st="width:75%;height:30px"></div></div></header>
    <div class="cap"><div class="sk" data-st="width:30%"></div></div><div class="list">${skRows(3, 24)}</div>`); }
let tabSeq = 0;
async function showTab(t, opts = {}){
  if (!ready) return;
  const seq = ++tabSeq;
  markTab(t); BAR.hidden = false; APP.classList.add("has-tabbar");
  if (t === "chat") {
    CHAT.hidden = false; TV.hidden = true; setBack(null); setMain(null); setPushed(false); setHash("chat"); return;
  }
  CHAT.hidden = true; TV.hidden = false;
  if (!S) {
    tab = t; setPushed(false); loadingView();
    try { await load(); } catch (e) { if (seq === tabSeq) paint(`<div class="list mt40"><div class="emp">${ic(P.list, 40, 1.5)}<b>Couldn't load</b>${esc(e.message)}</div></div>`); return; }
    if (seq !== tabSeq) return;
    go(t, "fade"); return;
  }
  if (opts.fresh) { try { await load(); } catch {} if (seq !== tabSeq) return; }
  go(t, "none");
  if (!opts.fresh) refresh();
}
async function route(){
  let h;
  try { h = decodeURIComponent(location.hash.slice(1)); }
  catch { return showTab("chat"); }
  const m = /^(m|draft|reminder)=(.+)$/.exec(h);
  if (!m) return showTab(TABS.includes(h) ? h : "chat");
  const [, k, v] = m;
  const seq = tabSeq + 1;
  if (k === "m") { await showTab("mail", {fresh: true}); if (S && !TV.hidden && seq === tabSeq) vReader(v); }
  else if (k === "draft") {
    await showTab("mail", {fresh: true}); if (!S || TV.hidden || seq !== tabSeq) return;
    const d = S.drafts.find(x => String(x.id) === v);
    go("mail", "none", "drafts");
    if (d) vCompose(d); else toast("That draft's already been sent or discarded.");
    if (!d) setHash("mail");
  } else {
    await showTab("reminders", {fresh: true});
    if (!S || TV.hidden || seq !== tabSeq || !/^[1-9]\d{0,18}$/.test(v)) return;
    const row = $(`[data-rid="${v}"]`);
    if (row) { row.scrollIntoView({block: "center"}); return; }
    try {
      const reminder = await api(`/api/reminders/${v}`);
      if (seq !== tabSeq) return;
      const act = async (action, extra = {}) => {
        const result = await post(`/api/reminders/${v}`, {act: action, ...extra});
        toast(result.toast);
        await refresh();
      };
      globalThis.actionSheet({title: "Reminder", message: reminder.text, actions: [
        {label: "Done", style: "primary", run: () => act("done")},
        {label: "Snooze for 1 hour", run: () => act("snz", {mins: 60})},
      ]});
    } catch (e) { if (seq === tabSeq) fail(e); }
  }
}
$$("#tabbar button").forEach(b => b.onclick = () => showTab(b.dataset.tab));
window.addEventListener("hashchange", () => { if (ready) route(); });
window.tabsReady = () => { ready = true; route(); };
window.tabsLocked = () => { ready = false; tabSeq++; hideTabs(); };
window.tabsOnline = () => { if (ready && !TV.hidden && !isPushed()) refresh(); };
})();
