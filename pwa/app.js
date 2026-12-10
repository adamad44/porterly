/* Assistant PWA — chat screen (WEBAPP-PLAN Phase 2). Vanilla JS, no build step.
   Server contract: WEBAPP-PLAN.md §10 "Chat proxy". Never shows tool names, ids or stack traces. */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const app = $("#app");
const el = {
  login: $("#login"), loginForm: $("#login-form"), loginCode: $("#login-code"), loginErr: $("#login-error"),
  chat: $("#chat"), scroller: $("#scroller"), thread: $("#thread"), empty: $("#empty"), greeting: $("#greeting"),
  topbar: $(".topbar"), dock: $(".dock"), chips: $("#chips"), composer: $("#composer"), input: $("#input"),
  send: $("#btn-send"), down: $("#btn-down"), sheet: $("#sheet-threads"), list: $("#thread-list"), toast: $("#toast"),
};

const S = {
  threadId: localStorage.getItem("thread") || null,
  run: null,        // {id, threadId, text, botEl, buf, lastId, done, ctrl, retries}
  stick: true,      // auto-scroll while at the bottom
};

const NET_ERR = "Couldn't reach your assistant. Check your connection and try again.";
const FAILED = "Something went wrong there. Please try again.";
const offlineBanner = $("#offline-banner");
function setOffline(offline) {
  offlineBanner.hidden = !offline;
  app.classList.toggle("offline", offline);
  if (!offline) setOfflineHeight();
  window.voiceUI?.update();
}
function setOfflineHeight() {
  app.style.setProperty("--offline-h", offlineBanner.offsetHeight + "px");
}
new ResizeObserver(setOfflineHeight).observe(offlineBanner);
window.addEventListener("offline", () => setOffline(true));
window.addEventListener("online", () => {
  setOffline(false);
  if (!el.login.hidden) void loadAuthConfig();
  else if (!S.run && !el.chat.hidden) void reloadThread();
  window.tabsOnline?.();
});

/* ------------------------------------------------------------------ helpers */
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function h(html) { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; }
function toMs(v) {
  if (v == null || v === "") return 0;
  if (typeof v === "number") return v < 1e12 ? v * 1000 : v;
  const n = Number(v);
  if (!Number.isNaN(n)) return n < 1e12 ? n * 1000 : n;
  const p = Date.parse(v);
  return Number.isNaN(p) ? 0 : p;
}
function greeting() {
  const hr = new Date().getHours();
  return hr < 5 ? "Good evening." : hr < 12 ? "Good morning." : hr < 18 ? "Good afternoon." : "Good evening.";
}
function relDate(v) {
  const t = toMs(v); if (!t) return "";
  const d = new Date(t), now = new Date();
  const day = x => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(now) - day(d)) / 864e5);
  if (diff === 0) return d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  if (diff === 1) return "Yesterday";
  if (diff < 7) return d.toLocaleDateString("en-GB", { weekday: "long" });
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: d.getFullYear() === now.getFullYear() ? undefined : "numeric" });
}
let toastTimer;
function toast(msg) {
  el.toast.textContent = msg; el.toast.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { el.toast.hidden = true; }, 2600);
}

class ApiError extends Error { constructor(status, message) { super(message); this.status = status; } }
async function api(path, { method = "GET", body, promptLogin = true } = {}) {
  let r;
  try {
    r = await fetch(path, {
      method, credentials: "same-origin",
      headers: body !== undefined ? { "Content-Type": "application/json" } : {},
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch { setOffline(true); throw new ApiError(0, NET_ERR); }
  setOffline(false);
  let data = null;
  try { data = await r.json(); } catch { /* empty body */ }
  if (r.status === 401 && promptLogin) { showLogin(); throw new ApiError(401, "Please sign in again."); }
  if (!r.ok) {
    const msg = data && typeof data.error === "string" && data.error !== "unauthorized" && data.error.length < 160 && !/[{}<>]|Traceback/.test(data.error)
      ? data.error : r.status >= 500 ? "Your assistant is unavailable right now. Please try again in a moment." : FAILED;
    throw new ApiError(r.status, msg);
  }
  return data || {};
}

/* ------------------------------------------------------------------ markdown-light (escaped by default) */
function inline(s) {
  const keep = [];
  const stash = html => `\u0000${keep.push(html) - 1}\u0000`;
  s = esc(s);
  s = s.replace(/`([^`\n]+)`/g, (_, c) => stash(`<code>${c}</code>`));
  s = s.replace(/\[([^\]\n]+)\]\(((?:https?:\/\/|mailto:)[^\s)]+)\)/g, (_, t, u) =>
    stash(`<a href="${u}" target="_blank" rel="noopener noreferrer">${t}</a>`));
  s = s.replace(/(^|[\s(])((?:https?:\/\/)[^\s<)]+[^\s<).,;:!?'"])/g, (_, pre, u) =>
    pre + stash(`<a href="${u}" target="_blank" rel="noopener noreferrer">${u.replace(/^https?:\/\/(www\.)?/, "")}</a>`));
  s = s.replace(/\*\*([^*\n]+)\*\*|__([^_\n]+)__/g, (_, a, b) => `<strong>${a || b}</strong>`);
  s = s.replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<em>$2</em>").replace(/(^|[\s(])_([^_\n]+)_(?=[\s.,;:!?)]|$)/g, "$1<em>$2</em>");
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => keep[+i]);
}
function md(src) {
  const out = [];
  const lines = String(src || "").replace(/\r/g, "").split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (/^\s*```/.test(line)) {
      const code = []; i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i++]);
      i++; out.push(`<pre><code>${esc(code.join("\n"))}</code></pre>`); continue;
    }
    if (!line.trim()) { i++; continue; }
    if (/^#{1,6}\s+/.test(line)) { out.push(`<h4>${inline(line.replace(/^#{1,6}\s+/, ""))}</h4>`); i++; continue; }
    if (/^\s*([-*•]|\d+[.)])\s+/.test(line)) {
      const ordered = /^\s*\d/.test(line), items = [];
      while (i < lines.length && /^\s*([-*•]|\d+[.)])\s+/.test(lines[i])) {
        let item = lines[i++].replace(/^\s*([-*•]|\d+[.)])\s+/, "");
        while (i < lines.length && /^\s{2,}\S/.test(lines[i]) && !/^\s*([-*•]|\d+[.)])\s+/.test(lines[i])) item += " " + lines[i++].trim();
        items.push(`<li>${inline(item)}</li>`);
      }
      out.push(ordered ? `<ol>${items.join("")}</ol>` : `<ul>${items.join("")}</ul>`); continue;
    }
    if (/^>\s?/.test(line)) {
      const q = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) q.push(inline(lines[i++].replace(/^>\s?/, "")));
      out.push(`<blockquote>${q.join("<br>")}</blockquote>`); continue;
    }
    const para = [];
    while (i < lines.length && lines[i].trim() && !/^\s*(```|#{1,6}\s|[-*•]\s|\d+[.)]\s|>)/.test(lines[i])) para.push(inline(lines[i++]));
    if (!para.length) para.push(inline(lines[i++]));
    out.push(`<p>${para.join("<br>")}</p>`);
  }
  return out.join("");
}

/* ------------------------------------------------------------------ cards (actions: Phase 3.1) */
const ICONS = {
  bell: '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15zM10 20.5a2 2 0 0 0 4 0"/>',
  list: '<path d="M9 6.5h11M9 12h11M9 17.5h11"/><circle cx="4.5" cy="6.5" r=".6"/><circle cx="4.5" cy="12" r=".6"/><circle cx="4.5" cy="17.5" r=".6"/>',
  x: '<path d="M7 7l10 10M17 7 7 17"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>',
  mail: '<rect x="3.5" y="5.5" width="17" height="13" rx="2.5"/><path d="m4.5 7 7.5 6 7.5-6"/>',
  pin: '<path d="M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 0 1 13 0c0 5.4-6.5 11-6.5 11z"/><circle cx="12" cy="10" r="2.3"/>',
};
function cardShell(icon, color, kicker, body) {
  return h(`<div class="card"><div class="card-head"><span class="card-ico ${color}"><svg viewBox="0 0 24 24">${ICONS[icon]}</svg></span>
    <span class="card-kicker">${esc(kicker)}</span></div><div class="card-body">${body}</div></div>`);
}
function remRows(rs, live = false) {
  return `<ul class="card-list">${rs.map(r => live && r.id != null
    ? `<li class="rrow" data-rid="${esc(r.id)}"><button class="ring" data-act="rdone" aria-label="Mark done"></button>
        <button class="rtext" data-act="redit"><span>${esc(r.text)}</span><span class="when">${esc(r.when || "")}</span></button></li>`
    : `<li><span class="ring"></span><span>${esc(r.text)}</span><span class="when">${esc(r.when || "")}</span></li>`).join("")}</ul>`;
}
function actRow(btns) {
  return `<div class="card-acts">${btns.map(([act, label, cls]) =>
    `<button class="cbtn ${cls || ""}" data-act="${act}">${esc(label)}</button>`).join("")}</div>`;
}
function draftView(m) {
  // Accepts both the card shape (`to`) and a drafts row from /api/drafts* (`to_addr`).
  return { id: m.id, to: m.to ?? m.to_addr ?? "", cc: m.cc || "", subject: m.subject || "", body: m.body || "",
           status: m.status || "draft", version: m.version, source: m.source || "", source_label: m.source_label || "" };
}
function renderCard(c) {
  const d = c.data || {};
  let n = null;
  try {
    switch (c.kind) {
      case "reminder_set": {
        const r = d.reminder || {};
        const st = d._state || (r.status === "pending" || !r.status ? "live" : r.status);
        const kicker = st === "cancelled" ? "Reminder cancelled" : st === "done" ? "Reminder done"
          : st === "gone" ? "Reminder" : d.edited ? "Reminder updated" : "Reminder";
        n = cardShell(st === "cancelled" || st === "done" ? "x" : "bell", st === "live" ? "orange" : "gray", kicker,
          `<div class="card-title${st === "cancelled" ? " struck" : ""}">${esc(r.text)}</div>
           <div class="card-sub">${esc(st === "gone" ? "No longer pending." : r.when || "")}</div>
           ${st === "live" && r.id != null ? actRow([["redit", "Edit"], ["rundo", "Undo"]]) : ""}`);
        break;
      }
      case "reminder_list": {
        const rs = d.reminders || [];
        n = cardShell("list", "orange", "Reminders", rs.length ? remRows(rs, true) : `<div class="card-sub">Nothing pending.</div>`);
        break;
      }
      case "reminder_cancelled":
        n = cardShell("x", "gray", "Reminder cancelled", `<div class="card-title struck">${esc((d.reminder || {}).text)}</div>`);
        break;
      case "today": {
        let b = `<div class="card-title">${esc(d.date || "Today")}</div>${d.presence ? `<div class="card-sub">${esc(d.presence)}</div>` : ""}`;
        const up = d.coming_up || [];
        b += `<div class="card-sec">Coming up</div>` + (up.length ? remRows(up) : `<div class="card-sub">Nothing in the next day and a half.</div>`);
        if (d.later_count) b += `<div class="card-sub">…and ${esc(d.later_count)} later</div>`;
        if (Array.isArray(d.unread) && d.unread.length) {
          b += `<div class="card-sec">Inbox</div><ul class="card-list">${d.unread.slice(0, 5).map(m =>
            `<li><span><strong>${esc(m.from)}</strong><br><span class="card-sub">${esc(m.subject)}</span></span></li>`).join("")}</ul>`;
        }
        const biz = (d.business || []).map(x => typeof x === "string" ? x : x && (x.text || x.line)).filter(Boolean);
        if (biz.length) b += `<div class="card-sec">Business</div><ul class="card-list">${biz.map(x => `<li><span>${esc(x)}</span></li>`).join("")}</ul>`;
        n = cardShell("sun", "blue", "Today", b);
        break;
      }
      case "email_draft": {
        const m = draftView(d.draft || {});
        const st = m.status;
        const kicker = st === "sent" ? "Email sent" : st === "discarded" ? "Draft discarded" : st === "gone" ? "Draft email" : "Draft email";
        n = cardShell(st === "discarded" ? "x" : "mail", st === "draft" ? "indigo" : st === "sent" ? "green" : "gray", kicker,
          `${st === "sent" ? `<div class="card-ok">✓ Sent to ${esc(m.to)}</div>` : ""}
           ${st === "gone" ? `<div class="card-sub">Already sent or discarded.</div>` : ""}
           <div class="card-mail${st === "draft" || st === "sent" ? "" : " dim"}"><div class="mhead"><b>To</b><span>${esc(m.to)}</span>${m.cc ? `<b>Cc</b><span>${esc(m.cc)}</span>` : ""}
           <b>Subject</b><span>${esc(m.subject)}</span></div><div class="mbody">${esc(m.body)}</div>
           ${m.source_label ? `<div class="msrc">Address from ${esc(m.source_label)}</div>` : ""}</div>
           ${st === "draft" && m.id != null ? actRow([["dsend", "Send", "primary"], ["dedit", "Edit"], ["dmore", "More"]]) : ""}`);
        break;
      }
      case "places": {
        const ps = d.places || [];
        n = cardShell("pin", "green", "Places", ps.length
          ? `<ul class="card-list">${ps.map(p => `<li><span>${esc(p.name)}</span><span class="when">${p.reminders ? esc(p.reminders) + " reminder" + (p.reminders == 1 ? "" : "s") : ""}</span></li>`).join("")}</ul>`
          : `<div class="card-sub">No saved places yet.</div>`);
        break;
      }
    }
  } catch { n = null; }
  if (n) { n._card = c; n.dataset.kind = c.kind; }
  return n;
}
function rerender(node, data) {
  const c = { ...node._card, data };
  const fresh = renderCard(c);
  if (fresh) { fresh.style.animation = "none"; node.replaceWith(fresh); }
  return fresh;
}

/* ------------------------------------------------------------------ action sheet (confirms + edit forms) */
// actionSheet({title, message, fields:[{name,label,value,type,placeholder}], actions:[{label, style, run(values)}]})
// `run` may return false to keep the sheet open; a thrown ApiError shows its message in the sheet.
function actionSheet({ title, message = "", fields = [], actions = [] }) {
  const w = $("#sheet-act");
  const box = $("#sheet-act-body", w);
  $("#sheet-act-title", w).textContent = title;
  box.textContent = "";
  if (message) box.append(h(`<p class="act-msg">${esc(message)}</p>`));
  const form = h(`<form class="act-form" novalidate></form>`);
  fields.forEach(f => {
    const id = "af-" + f.name;
    const input = f.type === "textarea"
      ? `<textarea id="${id}" name="${esc(f.name)}" rows="7" placeholder="${esc(f.placeholder || "")}"></textarea>`
      : `<input id="${id}" name="${esc(f.name)}" type="${f.type || "text"}" autocomplete="off" placeholder="${esc(f.placeholder || "")}">`;
    const row = h(`<label class="act-field" for="${id}"><span>${esc(f.label)}</span>${input}</label>`);
    row.querySelector("input,textarea").value = f.value ?? "";
    form.append(row);
  });
  if (fields.length) box.append(form);
  const err = h(`<p class="act-err" role="alert"></p>`);
  box.append(err);
  const btns = h(`<div class="act-btns"></div>`);
  const all = [];
  actions.forEach(a => {
    const b = h(`<button type="button" class="abtn ${a.style || ""}">${esc(a.label)}</button>`);
    b.addEventListener("click", async () => {
      if (!a.run) return closeSheet(w);
      const vals = Object.fromEntries(new FormData(form).entries());
      err.textContent = ""; all.forEach(x => { x.disabled = true; }); b.classList.add("busy");
      try {
        if ((await a.run(vals)) !== false) closeSheet(w);
      } catch (e) { err.textContent = e.message || FAILED; }
      finally { all.forEach(x => { x.disabled = false; }); b.classList.remove("busy"); }
    });
    all.push(b); btns.append(b);
  });
  btns.append(h(`<button type="button" class="abtn cancel" data-close>Cancel</button>`));
  box.append(btns);
  form.addEventListener("submit", e => { e.preventDefault(); all[0] && all[0].click(); });
  openSheet(w);
  const first = form.querySelector("input,textarea");
  if (first && matchMedia("(pointer: fine)").matches) setTimeout(() => first.focus(), 300);
}

/* ------------------------------------------------------------------ card actions (call the existing routes) */
const remAct = (id, body) => api(`/api/reminders/${encodeURIComponent(id)}`, { method: "POST", body });
const draftOp = (id, op, body = {}) => api(`/api/drafts/${encodeURIComponent(id)}/${op}`, { method: "POST", body });

function editReminder(r, onSaved) {
  const timed = !r.kind || r.kind === "time";
  actionSheet({
    title: "Edit reminder",
    fields: [
      { name: "text", label: "Reminder", value: r.text },
      { name: "when", label: "When", value: "", placeholder: r.when ? `${r.when}${timed ? "" : " (leave blank to keep)"}` : "e.g. tomorrow 9am" },
    ],
    actions: [{ label: "Save", style: "primary", run: async v => {
      const text = (v.text || "").trim(), when = (v.when || "").trim();
      if (!text) throw new Error("The reminder needs some words.");
      const body = { act: "edit", text };
      if (when) body.when = when;
      const res = await remAct(r.id, body);
      onSaved(res && res.id != null ? res : { ...r, text });
      toast("Reminder updated.");
    } }],
  });
}

async function onCardAction(btn) {
  const node = btn.closest(".card");
  if (!node || !node._card || btn.disabled) return;
  const act = btn.dataset.act;
  const d = node._card.data || {};
  const lock = async fn => {
    btn.disabled = true;
    try { await fn(); } catch (e) { toast(e.message || FAILED); } finally { btn.disabled = false; }
  };
  switch (act) {
    /* reminder_set */
    case "rundo": return lock(async () => {
      const r = d.reminder;
      const res = await remAct(r.id, { act: "cancel" });
      rerender(node, { ...d, _state: res && res.ok === false ? "gone" : "cancelled" });
      toast(res && res.ok === false ? "That reminder was already finished." : "Reminder cancelled.");
    });
    case "redit": {
      const li = btn.closest(".rrow");
      if (li) {   // a row in a reminder_list card
        const i = [...li.parentNode.children].indexOf(li);
        const r = (d.reminders || [])[i];
        if (r) editReminder(r, nr => { const rs = [...d.reminders]; rs[i] = nr; rerender(node, { ...d, reminders: rs }); });
        return;
      }
      return editReminder(d.reminder, nr => rerender(node, { ...d, reminder: nr, edited: true }));
    }
    case "rdone": return lock(async () => {
      const li = btn.closest(".rrow");
      const i = [...li.parentNode.children].indexOf(li);
      const r = (d.reminders || [])[i];
      if (!r) return;
      li.classList.add("checked");
      try {
        const res = await remAct(r.id, { act: "done" });
        if (res && res.next) {   // repeating: moved to the next occurrence
          toast(res.toast || "Done.");
          setTimeout(() => li.classList.remove("checked"), 700);
          return;
        }
        toast("Done.");
        setTimeout(() => {
          const rs = d.reminders.filter((_, k) => k !== i);
          rerender(node, { ...d, reminders: rs });
        }, 650);
      } catch (e) { li.classList.remove("checked"); throw e; }
    });
    /* email_draft */
    case "dsend": return lock(async () => {
      const m = draftView(d.draft);
      // History may contain cards from before draft revisions. Resolve their version before asking for approval.
      const version = m.version?.includes(":") ? m.version
        : (await api("/api/state")).drafts.find(draft => draft.id === m.id)?.version;
      if (!version) throw new Error("That draft is no longer editable.");
      if (!node.isConnected) return;
      return actionSheet({
        title: "Send this email?",
        message: `To ${m.to}${m.cc ? `, cc ${m.cc}` : ""}. “${m.subject || "(no subject)"}”`,
        actions: [{ label: "Send now", style: "primary", run: async () => {
          const row = await draftOp(m.id, "send", {version, confirmed: {
            to_addr: m.to, cc: m.cc, subject: m.subject, body: m.body,
          }});
          rerender(node, { ...d, draft: { ...m, ...draftView(row || {}), source_label: m.source_label, status: (row && row.status) || "sent" } });
          toast(`Sent to ${m.to}.`);
        } }],
      });
    });
    case "dedit": {
      const m = draftView(d.draft);
      return actionSheet({
        title: "Edit draft",
        fields: [
          { name: "to", label: "To", value: m.to, type: "email" },
          { name: "cc", label: "Cc", value: m.cc, type: "email" },
          { name: "subject", label: "Subject", value: m.subject },
          { name: "body", label: "Message", value: m.body, type: "textarea" },
        ],
        actions: [{ label: "Save", style: "primary", run: async v => {
          if (!(v.to || "").trim()) throw new Error("Add who it's going to.");
          const row = await api(`/api/drafts/${encodeURIComponent(m.id)}`, { method: "POST",
            body: { to: v.to.trim(), cc: (v.cc || "").trim(), subject: v.subject || "", body: v.body || "" } });
          if (!row || row.status !== "draft") throw new Error("That draft has already been sent or discarded.");
          rerender(node, { ...d, draft: { ...draftView(row), source: m.source, source_label: m.source_label } });
          toast("Draft saved.");
        } }],
      });
    }
    case "dmore": {
      const m = draftView(d.draft);
      return actionSheet({
        title: "Draft",
        actions: [
          { label: "Save to Gmail drafts", run: async () => {
            const row = await draftOp(m.id, "save");
            if (row && row.status && row.status !== "draft") throw new Error("That draft has already been sent or discarded.");
            toast("Saved to your Gmail drafts.");
          } },
          { label: "Discard draft", style: "danger", run: async () => {
            const row = await draftOp(m.id, "discard");
            rerender(node, { ...d, draft: { ...m, status: (row && row.status) || "discarded" } });
            toast("Draft discarded.");
          } },
        ],
      });
    }
  }
}
el.thread.addEventListener("click", e => {
  const b = e.target.closest("[data-act]");
  if (b && el.thread.contains(b)) onCardAction(b);
});

// History cards are snapshots: mark reminders/drafts that have since been finished elsewhere.
async function refreshCardStates() {
  const nodes = [...el.thread.querySelectorAll(".card")].filter(n => n._card &&
    ["reminder_set", "reminder_list", "email_draft"].includes(n._card.kind));
  if (!nodes.length) return;
  let st;
  try { st = await api("/api/state"); } catch { return; }
  const pend = new Map((st.reminders || []).map(r => [String(r.id), r]));
  const drafts = new Map((st.drafts || []).map(x => [String(x.id), x]));
  nodes.forEach(n => {
    if (!n.isConnected) return;
    const d = n._card.data || {};
    if (n._card.kind === "reminder_set") {
      const r = d.reminder || {};
      if (d._state || r.id == null) return;
      const cur = pend.get(String(r.id));
      if (cur) { if (cur.text !== r.text || cur.when !== r.when) rerender(n, { ...d, reminder: cur }); }
      else rerender(n, { ...d, _state: "gone" });
    } else if (n._card.kind === "reminder_list") {
      const rs = (d.reminders || []).filter(r => pend.has(String(r.id))).map(r => pend.get(String(r.id)));
      if (rs.length !== (d.reminders || []).length) rerender(n, { ...d, reminders: rs });
    } else {
      const m = draftView(d.draft || {});
      if (m.status !== "draft" || m.id == null) return;
      const cur = drafts.get(String(m.id));
      rerender(n, { ...d, draft: cur ? { ...draftView(cur), source: m.source, source_label: m.source_label } : { ...m, status: "gone" } });
    }
  });
}

/* ------------------------------------------------------------------ thread rendering */
function setEmpty() {
  const empty = !el.thread.children.length;
  el.empty.hidden = !empty;
  if (empty) el.greeting.textContent = greeting();
}
function userEl(text, animate, voice) {
  const n = h(`<div class="msg user"><div class="bubble"></div></div>`);
  if (voice && window.voiceUI) window.voiceUI.bubble(n.firstChild, text, voice);
  else n.firstChild.textContent = text;
  if (animate) n.classList.add("new");
  return n;
}
function botEl(text, animate) {
  const n = h(`<div class="msg bot"><div class="md"></div></div>`);
  n.firstChild.innerHTML = md(text);
  window.voiceUI?.reply(n);
  if (animate) n.classList.add("new");
  return n;
}
function renderHistory(data) {
  el.thread.textContent = "";
  const msgs = (data.messages || []).map(m => ({ ...m, t: toMs(m.ts) }));
  const cards = (data.cards || []).map(c => ({ ...c, t: toMs(c.created_at) }));
  // A card belongs to the turn of the last user message sent before it: show it after that turn's reply.
  const after = new Map();
  for (const c of cards) {
    let u = -1;
    msgs.forEach((m, i) => { if (m.role === "user" && m.t && m.t <= c.t) u = i; });
    let at = msgs.length;
    for (let i = u + 1; i < msgs.length; i++) if (msgs[i].role === "user") { at = i; break; }
    if (!after.has(at)) after.set(at, []);
    after.get(at).push(c);
  }
  const frag = document.createDocumentFragment();
  msgs.forEach((m, i) => {
    (after.get(i) || []).forEach(c => { const n = renderCard(c); if (n) frag.append(n); });
    frag.append(m.role === "user" ? userEl(m.text, false, m.voice) : botEl(m.text));
  });
  (after.get(msgs.length) || []).forEach(c => { const n = renderCard(c); if (n) frag.append(n); });
  el.thread.append(frag);
  el.thread.querySelectorAll(".card").forEach(n => { n.style.animation = "none"; });
  setEmpty();
  scrollToEnd(false);
}

/* ------------------------------------------------------------------ scrolling */
function atBottom() { const s = el.scroller; return s.scrollHeight - s.scrollTop - s.clientHeight < 64; }
function scrollToEnd(smooth = true) {
  S.stick = true;
  el.scroller.scrollTo({ top: el.scroller.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  el.down.hidden = true;
}
function follow() { if (S.stick) el.scroller.scrollTop = el.scroller.scrollHeight; }
let lastTop = 0;
el.scroller.addEventListener("scroll", () => {
  const top = el.scroller.scrollTop;
  el.topbar.classList.toggle("scrolled", top > 4);
  const bottom = atBottom();
  if (bottom) S.stick = true;
  else if (top < lastTop - 2) S.stick = false;   // the user scrolled up: stop following
  lastTop = top;
  el.down.hidden = bottom || !el.thread.children.length;
}, { passive: true });
el.down.addEventListener("click", () => scrollToEnd(true));

/* ------------------------------------------------------------------ composer */
function setRunning(on) {
  el.composer.classList.toggle("running", on);
  el.send.setAttribute("aria-label", on ? "Stop" : "Send");
  updateComposer();
}
function updateComposer() {
  const has = el.input.value.trim().length > 0;
  el.send.disabled = !S.run && (!has || !!window.voiceUI?.busy());
  el.chips.classList.toggle("off", has || !!S.run);
  el.input.style.height = "auto";
  el.input.style.height = Math.min(el.input.scrollHeight, 160) + "px";
  window.voiceUI?.update();
}
el.input.addEventListener("input", updateComposer);
el.input.addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing && matchMedia("(pointer: fine)").matches) {
    e.preventDefault(); el.composer.requestSubmit();
  }
});
el.composer.addEventListener("submit", e => {
  e.preventDefault();
  if (S.run) { stopRun(); return; }
  if (window.voiceUI?.busy()) return;
  const text = el.input.value.trim();
  if (!text) return;
  el.input.value = ""; updateComposer();
  send(text);
});
el.chips.addEventListener("click", e => {
  const b = e.target.closest(".chip"); if (!b || S.run || window.voiceUI?.busy()) return;
  if (b.dataset.send) { send(b.dataset.send); return; }
  el.input.value = b.dataset.fill || ""; updateComposer(); el.input.focus();
  el.input.setSelectionRange(el.input.value.length, el.input.value.length);
});

/* ------------------------------------------------------------------ errors */
function clearErrors() { el.thread.querySelectorAll(".err").forEach(n => n.remove()); }
function showError(message, retryText, voice) {
  clearErrors();
  const n = h(`<div class="err" role="alert"><span></span>${retryText ? "<button type=\"button\">Retry</button>" : ""}</div>`);
  n.firstChild.textContent = message;
  if (retryText) n.querySelector("button").addEventListener("click", () => {
    if (S.run || window.voiceUI?.busy()) return;
    n.remove(); send(retryText, { retry: true, voice });
  });
  el.thread.append(n); setEmpty(); follow();
}

/* ------------------------------------------------------------------ sending + streaming */
async function send(text, { retry = false, voice = null } = {}) {
  if (S.run) return;
  clearErrors();
  if (!retry) { el.thread.append(userEl(text, true, voice)); setEmpty(); }
  scrollToEnd(true);
  const bot = h(`<div class="msg bot new streaming"><div class="md"></div><div class="typing" aria-label="Thinking"><i></i><i></i><i></i></div></div>`);
  el.thread.append(bot); follow();
  const run = { id: null, text, voice, botEl: bot, buf: "", shown: 0, lastId: null, done: false, ctrl: null, retries: 0 };
  S.run = run;
  setRunning(true);
  try {
    if (!S.threadId) {
      const t = await api("/api/chat/threads", { method: "POST" });
      if (run.done) return;
      setThread(t.thread.id);
    }
    const r = await api("/api/chat/send", { method: "POST", body: { text, thread_id: S.threadId, voice_id: voice?.id } });
    if (run.done) {
      if (run.stopRequested) await api(`/api/chat/stop/${encodeURIComponent(r.run_id)}`, { method: "POST" }).catch(() => {});
      return;
    }
    if (r.thread_id && r.thread_id !== S.threadId) setThread(r.thread_id);
    run.id = r.run_id;
    sessionStorage.setItem("run", JSON.stringify({ id: r.run_id, thread: S.threadId }));
    await streamRun(run);
  } catch (e) {
    if (run.done) return;
    if (e.status === 404 && S.threadId) { setThread(null); }   // the conversation was removed: start afresh next time
    finishRun(run, { error: e.message || FAILED, retryText: e.status === 401 || (voice && e.status === 404) ? null : text });
  }
}

function setThread(id) {
  S.threadId = id;
  if (id) localStorage.setItem("thread", id); else localStorage.removeItem("thread");
}

// Upstream sends text in a few large chunks, so reveal it smoothly: faster when more is waiting
// (a 600-character chunk takes about half a second). finishRun() flushes whatever is left.
let raf = 0;
function paint(run) {
  if (raf) return;
  const tick = () => {
    raf = 0;
    if (!run.botEl.isConnected || run.done) return;
    const backlog = run.buf.length - run.shown;
    if (backlog <= 0) return;
    run.shown += Math.max(2, Math.ceil(backlog / 14));
    let upto = run.shown;
    while (upto < run.buf.length && /\S/.test(run.buf[upto]) && upto - run.shown < 12) upto++;  // don't split a word
    run.shown = upto;
    run.botEl.querySelector(".md").innerHTML = md(run.buf.slice(0, run.shown));
    follow();
    if (run.shown < run.buf.length) raf = requestAnimationFrame(tick);
  };
  raf = requestAnimationFrame(tick);
}
function setIndicator(run, kind) {
  const old = run.botEl.querySelector(".typing, .working"); if (old) old.remove();
  if (kind === "typing") run.botEl.append(h(`<div class="typing" aria-label="Thinking"><i></i><i></i><i></i></div>`));
  if (kind === "working") run.botEl.append(h(`<div class="working">Working on it…</div>`));
  follow();
}

function handleEvent(run, ev, data) {
  if (S.run !== run) return;
  switch (ev) {
    case "delta":
      if (typeof data.text === "string" && data.text) {
        if (!run.buf) setIndicator(run, null);
        else if (run.botEl.querySelector(".working")) setIndicator(run, null);
        run.buf += data.text; paint(run);
      }
      break;
    case "status":
      if (data.state === "working") setIndicator(run, "working");
      break;
    case "card": {
      if (el.thread.querySelector(`.card[data-id="${CSS.escape(String(data.id))}"]`)) break;
      const n = renderCard(data);
      if (n) { n.dataset.id = data.id; el.thread.append(n); follow(); }
      break;
    }
    case "done": run.ended = true; drainThenFinish(run); break;
    case "stopped": finishRun(run, { stopped: true }); break;
    case "error": finishRun(run, { error: data.message || FAILED, retryText: run.text }); break;
  }
}

async function streamRun(run) {
  while (!run.done && !run.ended && S.run === run) {
    run.ctrl = new AbortController();
    let resp;
    try {
      const headers = { Accept: "text/event-stream" };
      if (run.lastId != null) headers["Last-Event-ID"] = String(run.lastId);
      resp = await fetch(`/api/chat/stream/${encodeURIComponent(run.id)}`, { headers, credentials: "same-origin", signal: run.ctrl.signal, cache: "no-store" });
    } catch (e) {
      if (run.done || run.ended || S.run !== run) return;
      if (++run.retries > 6) throw new ApiError(0, NET_ERR);
      await sleep(Math.min(800 * run.retries, 4000)); continue;
    }
    if (resp.status === 401) { showLogin(); throw new ApiError(401, "Please sign in again."); }
    if (resp.status === 404) {
      // The server no longer knows this run (e.g. it restarted). Show whatever was saved.
      finishRun(run, {}); await reloadThread(); return;
    }
    if (!resp.ok || !resp.body) {
      if (++run.retries > 6) throw new ApiError(resp.status, FAILED);
      await sleep(Math.min(800 * run.retries, 4000)); continue;
    }
    try {
      await readSSE(resp.body, (ev, data, id) => {
        if (id != null) run.lastId = id;
        run.retries = 0;
        handleEvent(run, ev, data);
      });
    } catch (e) {
      if (run.done || run.ended || S.run !== run) return;
    }
    if (run.done || run.ended || S.run !== run) return;
    // Closed without done/error/stopped: the run may still be going. Reconnect where we left off.
    if (++run.retries > 6) throw new ApiError(0, NET_ERR);
    await sleep(Math.min(500 * run.retries, 3000));
  }
}

async function readSSE(body, onEvent) {
  const reader = body.getReader(), dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let cut;
    while ((cut = buf.search(/\r?\n\r?\n/)) >= 0) {
      const frame = buf.slice(0, cut); buf = buf.slice(cut).replace(/^\r?\n\r?\n/, "");
      let ev = "message", id = null; const data = [];
      for (const line of frame.split(/\r?\n/)) {
        if (!line || line.startsWith(":")) continue;
        const k = line.indexOf(":"); const f = k < 0 ? line : line.slice(0, k);
        let v = k < 0 ? "" : line.slice(k + 1); if (v.startsWith(" ")) v = v.slice(1);
        if (f === "event") ev = v; else if (f === "data") data.push(v); else if (f === "id") id = v;
      }
      if (!data.length) continue;
      let parsed; try { parsed = JSON.parse(data.join("\n")); } catch { continue; }
      onEvent(ev, parsed || {}, id);
    }
  }
}
const sleep = ms => new Promise(r => setTimeout(r, ms));

// Let the smooth reveal catch up (at most ~1.5 s) before closing the reply.
function drainThenFinish(run) {
  const t0 = performance.now();
  const step = () => {
    if (run.done) return;
    if (run.shown >= run.buf.length || performance.now() - t0 > 1500) { finishRun(run, {}); return; }
    paint(run); requestAnimationFrame(step);
  };
  step();
}

function finishRun(run, { stopped = false, error = null, retryText = null } = {}) {
  if (!run || run.done) return;
  run.done = true;
  try { run.ctrl && run.ctrl.abort(); } catch { /* ignore */ }
  sessionStorage.removeItem("run");
  if (raf) { cancelAnimationFrame(raf); raf = 0; }
  const b = run.botEl;
  b.classList.remove("streaming");
  setIndicator(run, null);
  if (run.buf) b.querySelector(".md").innerHTML = md(run.buf);
  if (run.buf) window.voiceUI?.reply(b);
  if (stopped) b.append(h(`<div class="stopped-note">Stopped</div>`));
  if (!run.buf && !stopped) b.remove();
  if (S.run === run) { S.run = null; setRunning(false); }
  if (error) showError(error, retryText, run.voice);
  setEmpty(); follow();
}

async function stopRun() {
  const run = S.run; if (!run) return;
  if (!run.id) { run.stopRequested = true; finishRun(run, { stopped: true }); return; }
  el.send.disabled = true;
  try { await api(`/api/chat/stop/${encodeURIComponent(run.id)}`, { method: "POST" }); }
  catch { /* fall through: stop locally */ }
  setTimeout(() => { if (S.run === run) finishRun(run, { stopped: true }); }, 2500);  // the stream should say "stopped" first
}

/* ------------------------------------------------------------------ threads */
async function reloadThread() {
  const id = S.threadId;
  if (!id) { el.thread.textContent = ""; setEmpty(); return; }
  try {
    const data = await api(`/api/chat/threads/${encodeURIComponent(id)}`);
    if (S.threadId !== id) return;   // the user moved to another chat meanwhile
    if (!S.run) { renderHistory(data); refreshCardStates(); }
  } catch (e) {
    if (S.threadId !== id) return;
    if (e.status === 404) { setThread(null); el.thread.textContent = ""; setEmpty(); }
    else if (e.status !== 401) toast(e.message);
  }
}
async function openThreads() {
  el.list.innerHTML = `<li class="t-empty">Loading…</li>`;
  openSheet(el.sheet);
  try {
    const { threads = [] } = await api("/api/chat/threads");
    el.list.textContent = "";
    if (!threads.length) { el.list.innerHTML = `<li class="t-empty">No conversations yet.</li>`; return; }
    for (const t of threads) {
      const li = h(`<li><button type="button"><span class="t-main"><span class="t-title"></span><span class="t-date"></span></span>
        <svg class="t-check" viewBox="0 0 24 24"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg></button></li>`);
      li.querySelector(".t-title").textContent = t.title || "New chat";
      li.querySelector(".t-date").textContent = relDate(t.updated_at || t.created_at);
      if (t.id === S.threadId) li.classList.add("current");
      li.firstChild.addEventListener("click", () => {
        closeSheet(el.sheet);
        if (t.id === S.threadId) return;
        if (S.run) finishRun(S.run, {});
        window.voiceUI?.cancel();
        setThread(t.id); reloadThread();
      });
      el.list.append(li);
    }
  } catch (e) { el.list.innerHTML = `<li class="t-empty">${esc(e.message)}</li>`; }
}
function newChat() {
  if (S.run) finishRun(S.run, {});
  window.voiceUI?.cancel();
  setThread(null);
  el.thread.textContent = ""; setEmpty(); updateComposer();
  el.input.focus({ preventScroll: true });
}
$("#btn-threads").addEventListener("click", openThreads);
$("#btn-new").addEventListener("click", newChat);
$("#sheet-new").addEventListener("click", () => { closeSheet(el.sheet); newChat(); });

/* ------------------------------------------------------------------ sheets */
function openSheet(w) { w.classList.remove("closing"); w.hidden = false; }
function closeSheet(w) {
  if (w.hidden || w.classList.contains("closing")) return;
  w.classList.add("closing");
  setTimeout(() => { w.hidden = true; w.classList.remove("closing"); }, 260);
}
document.querySelectorAll(".sheet-wrap").forEach(w => {
  w.addEventListener("click", e => { if (e.target.closest("[data-close]")) closeSheet(w); });
  // Swipe down on the sheet's header to dismiss.
  const sheet = w.querySelector(".sheet"); let y0 = null, dy = 0;
  sheet.addEventListener("touchstart", e => { if (e.target.closest(".thread-list, .act-form")) return; y0 = e.touches[0].clientY; dy = 0; sheet.style.transition = "none"; }, { passive: true });
  sheet.addEventListener("touchmove", e => { if (y0 == null) return; dy = Math.max(0, e.touches[0].clientY - y0); sheet.style.transform = `translateY(${dy}px)`; }, { passive: true });
  sheet.addEventListener("touchend", () => {
    if (y0 == null) return; y0 = null;
    sheet.style.transition = "transform .25s cubic-bezier(.2,.9,.25,1)"; sheet.style.transform = "";
    if (dy > 90) closeSheet(w);
  });
});
document.addEventListener("keydown", e => { if (e.key === "Escape") document.querySelectorAll(".sheet-wrap:not([hidden])").forEach(closeSheet); });

/* ------------------------------------------------------------------ sign in */
const passkeyLogin = $("#passkey-login");
const enrolPasskey = $("#enrol-passkey");
const enrolForm = $("#enrol-form");
const enrolCode = $("#enrol-code");
const recoveryResult = $("#recovery-result");
const recoveryCode = $("#recovery-code");
const deviceSheet = $("#sheet-devices");
const deviceList = $("#device-list");
const deviceError = $("#device-error");
const addPasskey = $("#add-passkey");
const enablePush = $("#enable-push");
const testPush = $("#test-push");
const pushStatus = $("#push-status");
let pushRegistration, pushKey, pushSubscription;
let authConfig = {};
let authBusy = false;

async function loadAuthConfig() {
  try { authConfig = await api("/api/auth/config", { promptLogin: false }); }
  catch { authConfig = {}; }
  passkeyLogin.hidden = enrolPasskey.hidden = !authConfig.passkeys;
  el.loginForm.hidden = !authConfig.devLogin;
  if (!authConfig.passkeys && !authConfig.devLogin && !el.login.hidden)
    el.loginErr.textContent = "Sign-in is unavailable. Check your connection and reload.";
}

function showLogin() {
  if (!el.login.hidden) return;
  window.voiceUI?.cancel();
  if (S.run) finishRun(S.run);
  document.querySelectorAll(".sheet-wrap:not([hidden])").forEach(closeSheet);
  if (window.tabsLocked) window.tabsLocked();
  el.chat.hidden = true;
  el.thread.replaceChildren();
  el.login.hidden = false;
  el.loginErr.textContent = "";
  void loadAuthConfig();
}

function fromBase64Url(value) {
  return Uint8Array.from(atob(value.replace(/-/g, "+").replace(/_/g, "/")), char => char.charCodeAt(0));
}

function toBase64Url(bytes) {
  let binary = "";
  for (const byte of new Uint8Array(bytes)) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function usePasskey(operation, code) {
  if (!window.PublicKeyCredential) throw new Error("Open this app in Safari to use a passkey.");
  const path = `/api/auth/${operation}`;
  const { ceremony, publicKey } = await api(path + "/options", {
    method: "POST", body: code ? { code } : {}, promptLogin: false,
  });
  publicKey.challenge = fromBase64Url(publicKey.challenge);
  if (publicKey.user) publicKey.user.id = fromBase64Url(publicKey.user.id);
  for (const key of ["excludeCredentials", "allowCredentials"]) {
    for (const descriptor of publicKey[key] || []) descriptor.id = fromBase64Url(descriptor.id);
  }
  const passkey = operation === "register"
    ? await navigator.credentials.create({ publicKey })
    : await navigator.credentials.get({ publicKey });
  const response = {};
  for (const field of ["clientDataJSON", "attestationObject", "authenticatorData", "signature", "userHandle"]) {
    if (passkey.response[field]) response[field] = toBase64Url(passkey.response[field]);
  }
  return api(path + "/verify", {
    method: "POST", promptLogin: false,
    body: { ceremony, credential: { id: passkey.id, rawId: toBase64Url(passkey.rawId), type: passkey.type, response } },
  });
}

async function signIn(button, action) {
  if (authBusy) return;
  authBusy = true; button.disabled = true; el.loginErr.textContent = "";
  try {
    const result = await action();
    if (result.recoveryCode) {
      recoveryCode.value = result.recoveryCode;
      passkeyLogin.hidden = enrolPasskey.hidden = el.loginForm.hidden = true;
      recoveryResult.hidden = false;
    } else {
      await showChat();
    }
  } catch (err) {
    el.loginErr.textContent = err instanceof ApiError ? err.message
      : err.name === "NotAllowedError" ? "The passkey request was cancelled."
      : err.name === "Error" ? err.message : "Could not use the passkey.";
  } finally {
    authBusy = false; button.disabled = false;
  }
}

passkeyLogin.addEventListener("click", () => signIn(passkeyLogin, () => usePasskey("login")));
enrolForm.addEventListener("submit", event => {
  event.preventDefault();
  if (authBusy) return;
  const code = enrolCode.value.trim();
  enrolCode.value = "";
  if (code) void signIn(enrolForm.querySelector("button"), () => usePasskey("register", code));
});
el.loginForm.addEventListener("submit", event => {
  event.preventDefault();
  if (authBusy) return;
  const token = el.loginCode.value.trim();
  el.loginCode.value = "";
  if (token) void signIn(el.loginForm.querySelector("button"), () => api("/api/auth/dev-login", {
    method: "POST", body: { token }, promptLogin: false,
  }));
});
$("#recovery-done").addEventListener("click", () => {
  recoveryCode.value = "";
  recoveryResult.hidden = true;
  void showChat();
});

async function loadDevices() {
  deviceError.textContent = "";
  deviceList.replaceChildren();
  try {
    const [{devices}, session, settings] = await Promise.all([
      api("/api/auth/devices"), api("/api/auth/me"), api("/api/auth/config"),
    ]);
    addPasskey.hidden = !(settings.passkeys && session.passkey);
    for (const device of devices) {
      const row = document.createElement("li");
      const label = document.createElement("span");
      const button = document.createElement("button");
      label.textContent = device.current ? "This device"
        : `${device.label} · ${new Date(device.last_seen * 1000).toLocaleString()}`;
      row.append(label);
      deviceList.append(row);
      if (device.current) continue;
      button.className = "text-btn";
      button.textContent = "Revoke";
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          await api(`/api/auth/devices/${device.id}/revoke`, { method: "POST" });
          await loadDevices();
        } catch (err) { deviceError.textContent = err.message; button.disabled = false; }
      });
      row.append(button);
    }
  } catch (err) { deviceError.textContent = err.message; }
}

async function loadPushControls() {
  enablePush.hidden = testPush.hidden = pushStatus.hidden = true;
  if (!("PushManager" in window) || !("serviceWorker" in navigator) || !("Notification" in window)) return;
  pushStatus.hidden = false;
  pushStatus.textContent = "";
  if (Notification.permission === "denied") {
    pushStatus.textContent = "Allow notifications for Assistant in your device settings.";
    return;
  }
  try {
    const registration = await navigator.serviceWorker.getRegistration();
    if (!registration?.active) {
      pushStatus.textContent = "Notifications are getting ready. Reopen Devices in a moment.";
      return;
    }
    const [{publicKey}, subscription] = await Promise.all([
      api("/api/push/key"), registration.pushManager.getSubscription(),
    ]);
    pushRegistration = registration;
    pushKey = fromBase64Url(publicKey);
    pushSubscription = subscription;
    enablePush.hidden = false;
    testPush.hidden = !subscription;
  } catch (err) {
    pushStatus.textContent = err instanceof ApiError ? err.message : "Couldn't set up notifications on this device.";
  }
}

enablePush.addEventListener("click", async () => {
  enablePush.disabled = testPush.disabled = true;
  try {
    // Call subscribe directly from the tap so Safari can show its permission prompt.
    pushSubscription ||= await pushRegistration.pushManager.subscribe({
      userVisibleOnly: true, applicationServerKey: pushKey,
    });
    await api("/api/push/subscribe", {method: "POST", body: pushSubscription.toJSON()});
    pushStatus.textContent = "Notifications are enabled on this device.";
    testPush.hidden = false;
  } catch (err) {
    pushStatus.textContent = err instanceof ApiError ? err.message
      : "Couldn't enable notifications. Check your device settings and try again.";
  } finally {
    enablePush.disabled = testPush.disabled = false;
  }
});

testPush.addEventListener("click", async () => {
  enablePush.disabled = testPush.disabled = true;
  try {
    await api("/api/push/test", {method: "POST", body: {endpoint: pushSubscription.endpoint}});
    pushStatus.textContent = "Test notification sent.";
  } catch (err) {
    if (err.status === 410) {
      const expired = pushSubscription;
      pushSubscription = null;
      testPush.hidden = true;
      await expired.unsubscribe().catch(() => {});
    }
    pushStatus.textContent = err.message || "Couldn't send the test notification.";
  } finally {
    enablePush.disabled = testPush.disabled = false;
  }
});

$("#open-devices").addEventListener("click", () => {
  closeSheet($("#sheet-threads"));
  openSheet(deviceSheet);
  void loadDevices();
  void loadPushControls();
});
$("#sign-out").addEventListener("click", async event => {
  event.currentTarget.disabled = true;
  try {
    await api("/api/auth/logout", { method: "POST" });
    location.reload();
  } catch (err) {
    deviceError.textContent = err.message;
    $("#sign-out").disabled = false;
  }
});
addPasskey.addEventListener("click", async () => {
  addPasskey.disabled = true;
  try {
    await usePasskey("register");
    await loadDevices();
  } catch (err) {
    deviceError.textContent = err instanceof ApiError ? err.message : "Could not create a passkey.";
  } finally { addPasskey.disabled = false; }
});
async function showChat() {
  el.login.hidden = true; el.chat.hidden = false;
  setEmpty(); updateComposer();
  await reloadThread();
  if (window.tabsReady) window.tabsReady();
}

/* ------------------------------------------------------------------ viewport: keyboard, safe areas */
function fitViewport() {
  const vv = window.visualViewport;
  const zoomed = vv && Math.abs(vv.scale - 1) > .05;
  const hgt = vv && !zoomed ? vv.height : window.innerHeight;
  const top = vv && !zoomed ? Math.max(0, vv.offsetTop) : 0;
  document.documentElement.style.setProperty("--app-h", hgt + "px");
  app.style.transform = top ? `translateY(${top}px)` : "";
  const editing = document.activeElement?.matches("input:not([type=checkbox]), textarea");
  app.classList.toggle("kb", !!(vv && !zoomed && editing && Math.max(window.innerHeight, document.documentElement.clientHeight) - vv.height > 120));
  if (window.scrollY) window.scrollTo(0, 0);
  follow();
}
if (window.visualViewport) {
  visualViewport.addEventListener("resize", fitViewport);
  visualViewport.addEventListener("scroll", fitViewport);
}
window.addEventListener("resize", fitViewport);
document.addEventListener("focusin", fitViewport);
document.addEventListener("focusout", () => requestAnimationFrame(fitViewport));
new ResizeObserver(() => {
  document.documentElement.style.setProperty("--dock-h", el.dock.offsetHeight + "px");
  follow();
}).observe(el.dock);

/* ------------------------------------------------------------------ boot */
async function boot() {
  fitViewport();
  setOffline(!navigator.onLine);
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js", { scope: "./" }).catch(() => {});
  let signedIn = false;
  try { await api("/api/auth/me", { promptLogin: false }); signedIn = true; } catch { /* Show sign-in. */ }
  if (signedIn) void showChat(); else showLogin();
  requestAnimationFrame(() => app.classList.remove("booting"));
}
// Back in the app after a while: pick up anything new (e.g. a reply that finished while away).
let hiddenAt = 0;
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") { hiddenAt = Date.now(); return; }
  if (hiddenAt && Date.now() - hiddenAt > 30000 && !S.run && !el.chat.hidden) reloadThread();
  hiddenAt = 0;
});
boot();
