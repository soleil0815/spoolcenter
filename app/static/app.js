/* Spool Center – web interface (no build step, no third-party libraries) */
"use strict";

// ---------------------------------------------------------------- helpers ---

const state = { csrf: null, user: null, source: null, page: "printers", printers: [], timer: null, lang: "en", info: {}, clusterTimer: null };

function initLang() {
  let saved = null;
  try { saved = localStorage.getItem("sc-lang"); } catch (e) { /* storage blocked */ }
  const nav = (navigator.language || "en").slice(0, 2).toLowerCase();
  state.lang = I18N[saved] ? saved : (I18N[nav] ? nav : "en");
  document.documentElement.lang = state.lang;
}
function setLang(lang) {
  if (!I18N[lang]) return;
  state.lang = lang;
  try { localStorage.setItem("sc-lang", lang); } catch (e) { /* storage blocked */ }
  document.documentElement.lang = lang;
  boot();
}

function t(key, params) {
  let s = (I18N[state.lang] && I18N[state.lang][key]) || I18N.en[key] || key;
  if (params) s = s.replace(/\{(\w+)\}/g, (m, k) => (k in params ? String(params[k]) : m));
  return s;
}

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style") el.style.cssText = v; // CSSOM instead of an attribute, allowed under the CSP
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

const ICONS = {
  printer: "M6 9V3h12v6M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2M6 14h12v7H6z",
  jobs: "M4 6h16M4 12h16M4 18h10",
  log: "M8 3h8l4 4v14H4V3h4zM8 12h8M8 16h8M8 8h4",
  share: "M4 17v3h16v-3M12 3v13M7 11l5 5 5-5",
  settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z",
  plus: "M12 5v14M5 12h14",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM16 16l5 5",
  dots: "M12 6h.01M12 12h.01M12 18h.01",
  copy: "M9 9h11v11H9zM5 15H4V4h11v1",
  help: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3M12 17h.01",
  download: "M12 3v12M7 10l5 5 5-5M4 19h16",
  logout: "M9 21H5V3h4M16 17l5-5-5-5M21 12H9",
};
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  for (const [k, v] of Object.entries({ viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": "2",
    "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" })) svg.setAttribute(k, v);
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("d", ICONS[name]);
  svg.append(p);
  return svg;
}

function toast(msg, bad) {
  const el = h("div", { class: "toast" + (bad ? " bad" : "") }, msg);
  // Open dialogs sit above everything, so messages must go into the dialog
  const dlg = [...document.querySelectorAll("dialog[open]")].pop();
  let box = document.getElementById("toasts");
  if (dlg) box = dlg.querySelector(".dtoasts") || dlg.appendChild(h("div", { class: "dtoasts", role: "status" }));
  box.append(el);
  setTimeout(() => el.remove(), bad ? 7000 : 3500);
}

async function api(method, url, body) {
  const opts = { method, headers: { "X-Lang": state.lang }, credentials: "same-origin" };
  if (state.csrf) opts.headers["X-CSRF-Token"] = state.csrf;
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(url, opts);
  if (res.status === 401 && !url.startsWith("/api/login") && !url.startsWith("/api/setup")) {
    state.csrf = null;
    boot();
    throw new Error(t("err.session"));
  }
  const type = res.headers.get("content-type") || "";
  const data = type.includes("application/json") ? await res.json() : await res.text();
  if (!res.ok) throw new Error(data && typeof data.detail === "string" ? data.detail : t("err.http", { status: res.status }));
  return data;
}

async function busy(btn, fn) {
  const old = Array.from(btn.childNodes);
  btn.disabled = true;
  btn.replaceChildren(h("span", { class: "spinner" }), " " + t("common.wait"));
  try { return await fn(); }
  finally { btn.disabled = false; btn.replaceChildren(...old); }
}

function copy(text) {
  const done = () => toast(t("common.copied"));
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, () => fallbackCopy(text, done));
  else fallbackCopy(text, done);
}
function fallbackCopy(text, done) {
  const ta = h("textarea", { style: "position:fixed;opacity:0" });
  ta.value = text;
  document.body.append(ta);
  ta.select();
  try { document.execCommand("copy"); done(); } catch (e) { toast(t("common.copy_failed"), true); }
  ta.remove();
}

function download(name, text, mime) {
  const a = h("a", { href: URL.createObjectURL(new Blob([text], { type: mime })), download: name });
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

function fmtTime(ts) {
  if (!ts) return "–";
  return new Date(ts * 1000).toLocaleString(state.lang === "de" ? "de-DE" : "en-GB",
    { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

function sw(checked, onchange, labelText, disabled) {
  const input = h("input", { type: "checkbox", role: "switch", disabled });
  input.checked = !!checked;
  if (onchange) input.addEventListener("change", () => onchange(input.checked, input));
  return { el: h("label", { class: "switch" }, input, h("span", { class: "track" }), labelText ? h("span", {}, labelText) : null), input };
}

/* Redraws a list that refreshes itself without losing the keyboard focus: elements carry a
   data-fk key (e.g. "menu:<queue>"), and the element with the same key gets the focus back. */
function redrawKeepingFocus(container, children) {
  const active = document.activeElement;
  const key = active && container.contains(active) ? active.getAttribute("data-fk") : null;
  container.replaceChildren(...children);
  if (key) {
    const again = [...container.querySelectorAll("[data-fk]")].find(el => el.getAttribute("data-fk") === key);
    if (again) again.focus();
  }
}

function field(labelText, control, hint) {
  return h("label", { class: "field" }, h("span", {}, labelText), control, hint ? (hint instanceof Node ? hint : h("small", {}, hint)) : null);
}

/* A message right at the field (stays until the input changes) instead of a passing toast */
function fieldError(control, msg) {
  const label = control.closest("label") || control.parentElement;
  let el = label.querySelector(".field-error");
  if (!el) {
    el = h("small", { class: "field-error", role: "alert", id: "err-" + Math.random().toString(36).slice(2, 10) });
    label.append(el);
    control.addEventListener("input", () => {
      control.removeAttribute("aria-invalid");
      el.remove();
    }, { once: true });
  }
  el.textContent = msg;
  control.setAttribute("aria-invalid", "true");
  control.setAttribute("aria-describedby", el.id);
  control.focus();
  return null;
}

function select(options, value) {
  const s = h("select", {});
  for (const [v, l] of options) {
    const o = h("option", { value: v }, l);
    if (v === value) o.selected = true;
    s.append(o);
  }
  return s;
}

function dialog(title, body, buttons) {
  const titleId = "dlg-" + Math.random().toString(36).slice(2, 10);
  const d = h("dialog", { "aria-labelledby": titleId },
    h("div", { class: "dhead" }, h("h2", { id: titleId }, title),
      h("button", { class: "btn icon", type: "button", "aria-label": t("common.close"), onclick: () => d.close() }, "✕")),
    h("div", { class: "dbody" }, body),
    h("div", { class: "dfoot" }, buttons));
  d.addEventListener("close", () => {
    // messages shown just before closing (e.g. "created") move out, so they stay visible: into the
    // dialog still open below this one, or onto the page
    const below = [...document.querySelectorAll("dialog[open]")].filter(x => x !== d).pop();
    const box = below ? (below.querySelector(".dtoasts") || below.appendChild(h("div", { class: "dtoasts", role: "status" })))
      : document.getElementById("toasts");
    if (box) d.querySelectorAll(".dtoasts .toast").forEach(el => box.append(el));
    d.remove();
  });
  document.body.append(d);
  d.showModal();
  return d;
}

function confirmBox(title, text, okLabel, danger) {
  return new Promise(resolve => {
    let ok = false;
    const btnOk = h("button", { class: "btn " + (danger ? "danger" : "primary"), onclick: () => { ok = true; d.close(); } }, okLabel);
    const d = dialog(title, h("p", {}, text), [h("button", { class: "btn", onclick: () => d.close() }, t("common.cancel")), btnOk]);
    d.addEventListener("close", () => resolve(ok));
  });
}

function langSelect() {
  const s = select([["en", "English"], ["de", "Deutsch"]], state.lang);
  s.setAttribute("aria-label", t("common.lang"));
  s.classList.add("langsel");
  s.addEventListener("change", () => setLang(s.value));
  return s;
}

// ----------------------------------------------------------------- labels ---

function label(kind, v) {
  const L = LABELS[state.lang] || LABELS.en;
  // own properties only: a printer reporting e.g. "constructor" must not show a built-in function
  const own = (map, k) => (map && Object.prototype.hasOwnProperty.call(map, k) ? map[k] : undefined);
  if (kind === "media") return own(L.media, v) || own(MEDIA_COMMON, v) || v;
  if (kind === "media-source") {
    const m = /^(tray|roll)-(\d+)$/.exec(v);
    if (m) return L["media-source"][m[1]].replace("{n}", m[2]);
  }
  return own(own(L, kind), v) || v;
}
const MAPPABLE_MEDIA = Object.keys(MEDIA_COMMON).concat(Object.keys(LABELS.en.media));

/* Frequent messages of CUPS and its backends: shown in the interface language (the original is the
   tooltip). Anything else stays as CUPS wrote it. */
const CUPS_TEXTS = {
  "The printer may not exist or is unavailable at this time.": "cm.unavailable",
  "The printer is not responding.": "cm.not_responding",
  "Waiting for printer to become available.": "cm.waiting_printer",
  "Waiting for job to complete.": "cm.waiting_job",
  "Connecting to printer.": "cm.connecting",
  "Printer is busy.": "cm.busy",
  "Unable to locate printer.": "cm.not_found",
  "Job completed.": "cm.completed",
  "Sending data to printer.": "cm.sending",
  "Preparing to print.": "cm.preparing",
  "Printer is not accepting jobs.": "cm.not_accepting",
  "The printer is in use.": "cm.busy",
};
function cupsText(msg) {
  const key = CUPS_TEXTS[(msg || "").trim()];
  return key ? t(key) : msg;
}

function reasonText(r) {
  const base = r.replace(/-(report|warning|error)$/, "");
  const k1 = "rs." + r, k2 = "rs." + base;
  if (I18N.en[k1]) return t(k1);
  if (I18N.en[k2]) return t(k2);
  return null;
}

function printerStatus(p) {
  const dev = p.device;
  const reasons = (p.reasons || []).concat(dev && dev.reasons ? dev.reasons : []);
  if (!p.accepting) return ["bad", t("st.not_accepting")];
  if (p.state === "stopped") return ["warn", t("st.paused")];
  if (dev && dev.reachable === false) return ["bad", t("st.unreachable")];
  const errors = reasons.filter(r => r.endsWith("-error") || r === "offline-report" || r === "media-jam");
  if (errors.length) return ["bad", reasonText(errors[0]) || errors[0]];
  const warns = reasons.filter(r => r.endsWith("-warning") || r.endsWith("-report") || /low/.test(r));
  if (p.state === "processing") return ["info", t("st.printing")];
  if (warns.length) return ["warn", reasonText(warns[0]) || warns[0]];
  // no device data (not checked yet, or an address that cannot be checked): do not claim "ready"
  if (!dev) return ["plain", t("st.unchecked")];
  return ["ok", t("st.ready")];
}

function slug(text) {
  const map = { ä: "ae", ö: "oe", ü: "ue", Ä: "Ae", Ö: "Oe", Ü: "Ue", ß: "ss" };
  return text.replace(/[äöüÄÖÜß]/g, c => map[c]).replace(/[^A-Za-z0-9_.-]+/g, "-")
    .replace(/^[^A-Za-z0-9]+/, "").replace(/-+/g, "-").replace(/-$/, "").slice(0, 63);
}
function cleanDisplay(text) {
  return text.replace(/[^\p{L}\p{N}_ .()+&-]/gu, " ").replace(/\s+/g, " ").trim().slice(0, 80);
}

// ------------------------------------------------------------------ start ---

async function boot() {
  clearInterval(state.timer);
  clearInterval(state.clusterTimer);
  document.querySelectorAll("dialog").forEach(d => d.remove());
  const app = document.getElementById("app");
  let st;
  try { st = await api("GET", "/api/state"); }
  catch (e) { app.replaceChildren(h("div", { class: "auth" }, h("div", { class: "card" }, h("p", {}, t("err.server", { msg: e.message }))))); return; }
  state.info = st;
  if (st.setup_required) return renderSetup(app);
  if (!st.authenticated) return renderLogin(app, st);
  state.csrf = st.csrf; state.user = st.user; state.source = st.source;
  renderShell(app);
  showNews(false);
}

/* What is new: once by itself after an update, later from the link next to the version */
async function showNews(all) {
  let r;
  try { r = await api("GET", "/api/news"); } catch (e) { if (all) toast(e.message, true); return; }
  const list = all ? r.news : r.news.slice(0, r.unseen);
  if (!list.length) return;
  const body = list.map(e => h("section", { class: "news" }, h("h3", {}, t("news.version", { v: e.version })),
    e.todo.length ? h("div", { class: "note warn" }, h("strong", {}, t("news.todo")), h("ul", {}, e.todo.map(x => h("li", {}, x)))) : null,
    h("ul", {}, e.items.map(x => h("li", {}, x)))));
  body.push(h("p", { class: "small muted" }, h("a", { href: "https://github.com/soleil0815/spoolcenter/blob/main/CHANGELOG.md", target: "_blank", rel: "noopener noreferrer" }, t("news.changelog"))));
  const d = dialog(t("news.title"), body, [h("button", { class: "btn primary", onclick: () => d.close() }, t("news.ok"))]);
  if (r.unseen) d.addEventListener("close", () => { api("POST", "/api/news/seen").catch(() => {}); });
}

function brand() {
  return h("div", { class: "brand" }, h("img", { src: "/static/icon.svg", alt: "" }),
    h("span", {}, "Spool", h("span", { class: "word-2" }, " Center")));
}

/* AGPL section 13: every user can see the license and get the source code */
function footer() {
  const i = state.info || {};
  const u = i.update;
  return h("div", { class: "foot-info" },
    u && u.latest ? h("a", { class: "update" + (u.security ? " security" : ""), href: u.url, target: "_blank", rel: "noopener noreferrer" },
      t(u.security ? "upd.security" : "upd.new", { v: u.latest })) : null,
    h("div", {}, "Spool Center " + (i.version || ""), i.authenticated ? [" · ",
      h("a", { href: "#news", onclick: e => { e.preventDefault(); showNews(true); } }, t("news.link"))] : null),
    h("div", {}, t("foot.license"), " · ",
      h("a", { href: i.source_url || "https://github.com/soleil0815/spoolcenter", target: "_blank", rel: "noopener noreferrer" }, t("foot.source"))));
}

function authCard(title, intro, form) {
  return h("div", { class: "auth" }, h("div", { class: "card" },
    h("div", { class: "row", style: "justify-content:space-between;align-items:flex-start" },
      brand(), langSelect()),
    h("h1", {}, title), h("p", { class: "muted" }, intro), form, footer()));
}

function renderSetup(app) {
  const code = h("input", { type: "text", autocomplete: "off", required: true, placeholder: "XXXX-XXXX-XXXX" });
  const user = h("input", { type: "text", autocomplete: "username", required: true, value: "admin" });
  const pw = h("input", { type: "password", autocomplete: "new-password", required: true, minlength: "12" });
  const pw2 = h("input", { type: "password", autocomplete: "new-password", required: true });
  const err = h("div", { class: "note bad hidden" });
  const btn = h("button", { class: "btn primary", type: "submit" }, t("setup.submit"));
  const form = h("form", {},
    field(t("setup.code"), code, t("setup.code_hint")), field(t("setup.user"), user),
    field(t("setup.pw"), pw, t("setup.pw_hint")), field(t("setup.pw2"), pw2), err,
    h("div", { class: "row end" }, btn));
  form.addEventListener("submit", async ev => {
    ev.preventDefault();
    err.classList.add("hidden");
    if (pw.value !== pw2.value) { err.textContent = t("setup.mismatch"); err.classList.remove("hidden"); return; }
    try {
      await busy(btn, () => api("POST", "/api/setup", { code: code.value, username: user.value.trim(), password: pw.value }));
      boot();
    } catch (e) { err.textContent = e.message; err.classList.remove("hidden"); }
  });
  app.replaceChildren(authCard(t("setup.title"), t("setup.intro"), form));
  code.focus();
}

function renderLogin(app, st) {
  const user = h("input", { type: "text", autocomplete: "username", required: true });
  const pw = h("input", { type: "password", autocomplete: "current-password", required: true });
  const err = h("div", { class: "note bad hidden" });
  const btn = h("button", { class: "btn primary", type: "submit" }, t("login.submit"));
  const form = h("form", {}, field(t("login.user"), user, st.ldap ? t("login.user_ldap") : null), field(t("login.pw"), pw), err,
    h("div", { class: "row end" }, btn),
    st.oidc ? h("div", { class: "or" }, h("a", { class: "btn", href: "/api/oidc/login" },
      st.oidc.label ? t("login.oidc_label", { name: st.oidc.label }) : t("login.oidc"))) : null);
  // coming back from the sign-in service without success: show why, once
  const failed = new URLSearchParams(window.location.search).get("signin");
  if (failed) {
    err.textContent = I18N.en["signin." + failed] ? t("signin." + failed) : t("signin.other");
    err.classList.remove("hidden");
    window.history.replaceState(null, "", "/");
  }
  form.addEventListener("submit", async ev => {
    ev.preventDefault();
    err.classList.add("hidden");
    try {
      await busy(btn, () => api("POST", "/api/login", { username: user.value.trim(), password: pw.value }));
      boot();
    } catch (e) { err.textContent = e.message; err.classList.remove("hidden"); pw.value = ""; pw.focus(); }
  });
  app.replaceChildren(authCard(t("login.title"), t("login.intro"), form));
  user.focus();
}

const PAGES = [["printers", "printer"], ["jobs", "jobs"], ["log", "log"], ["deploy", "share"], ["settings", "settings"], ["help", "help"]];

function renderShell(app) {
  const nav = h("nav", { class: "nav", "aria-label": t("nav.main") });
  for (const [id, ic] of PAGES) nav.append(h("button", { "data-page": id, onclick: () => go(id) }, icon(ic), t("nav." + id)));
  const logout = h("button", { class: "btn small", onclick: async () => { try { await api("POST", "/api/logout"); } catch (e) { /* ignore */ } state.csrf = null; boot(); } },
    icon("logout"), t("shell.logout"));
  app.replaceChildren(h("div", { class: "shell" },
    h("aside", { class: "side" },
      brand(), h("div", { class: "cmyk", "aria-hidden": "true" }, h("i"), h("i"), h("i"), h("i")),
      h("div", { id: "cluster-badge" }),
      nav, h("div", { class: "spacer" }),
      h("div", { class: "who" }, h("div", {}, t("shell.signed_in"), " ", h("strong", {}, state.user)),
        h("div", { class: "row", style: "margin-top:8px" }, logout, langSelect()), footer())),
    h("div", { class: "main" }, h("div", { id: "cluster-banner", role: "status" }), h("main", {}))));
  showCluster();
  state.clusterTimer = setInterval(refreshCluster, 20000);
  const fromHash = location.hash.replace("#", "");
  go(PAGES.some(p => p[0] === fromHash) ? fromHash : "printers");
}

// ------------------------------------------------------------- redundancy ---

const CLUSTER_PILL = { active: "ok", standby: "info", fault: "bad", conflict: "bad", nocap: "bad", starting: "warn", stopped: "warn", off: "plain" };

function clusterOn() { return !!(state.info.cluster && state.info.cluster.configured); }
/* Configuration can only be changed on the active server (the server refuses it anyway) */
function readOnly() { return clusterOn() && state.info.cluster.state !== "active"; }

function clusterPill(st) {
  return h("span", { class: "pill " + (CLUSTER_PILL[st] || "plain") }, t("cl." + st));
}

async function refreshCluster() {
  try {
    const st = await api("GET", "/api/state");
    if (!st.authenticated) { boot(); return; }
    const before = JSON.stringify(st.cluster) !== JSON.stringify(state.info.cluster) ? readOnly() : null;
    state.info = st;
    showCluster();
    // buttons follow the role; the settings page shows the new state (not while a form is being filled in)
    if (before !== null && (before !== readOnly() || state.page === "settings") && state.page !== "deploy"
        && !document.querySelector("#cluster input:focus, #cluster textarea:focus, dialog[open]")) go(state.page);
  } catch (e) { /* the next round tries again */ }
}

function showCluster() {
  const badge = document.getElementById("cluster-badge");
  const banner = document.getElementById("cluster-banner");
  if (!badge || !banner) return;
  if (!clusterOn()) { badge.replaceChildren(); banner.replaceChildren(); return; }
  const c = state.info.cluster;
  badge.replaceChildren(h("button", { class: "cluster-badge", title: t("cl.badge_title"), onclick: () => { settingsView.tab = "cluster"; go("settings"); } },
    clusterPill(c.state), h("span", {}, c.waiting ? t("cl.waiting_short") : t("cl." + c.role))));
  if (c.state === "active") { banner.replaceChildren(); return; }
  const port = location.port ? ":" + location.port : "";
  const text = { standby: t("cl.banner_standby"), fault: t("cl.banner_fault"), starting: t("cl.banner_starting"),
    stopped: t("cl.banner_stopped"), nocap: t("cl.banner_nocap"),
    conflict: t("cl.banner_conflict", { vip: c.vip, detail: c.detail || "?" }) }[c.state] || "";
  const link = c.state === "standby"
    ? [" ", h("a", { href: `${location.protocol}//${c.vip}${port}/` }, t("cl.banner_open"))] : [];
  banner.replaceChildren(h("div", { class: "note " + (c.state === "standby" ? "info" : "bad") }, text, ...link));
}

/* The page name comes from the address bar: only these names, everything else shows the printers */
function pageView(page) {
  switch (page) {
    case "jobs": return pageJobs;
    case "log": return pageLog;
    case "deploy": return pageDeploy;
    case "settings": return pageSettings;
    case "help": return pageHelp;
    default: return pagePrinters;
  }
}

function go(page) {
  const view = pageView(page);
  if (view === pagePrinters) page = "printers";
  state.page = page;
  clearInterval(state.timer);
  if (location.hash !== "#" + page) history.replaceState(null, "", "#" + page);
  document.querySelectorAll(".nav button").forEach(b => b.setAttribute("aria-current", b.dataset.page === page ? "page" : "false"));
  const main = document.querySelector("main");
  main.replaceChildren(h("div", { class: "muted" }, t("common.loading")));
  view(main);
}

function pageHead(title, sub, ...actions) {
  return h("div", { class: "pagehead" }, h("div", {}, h("h1", {}, title), sub ? h("p", { class: "muted" }, sub) : null), h("div", { class: "row" }, actions));
}

// --------------------------------------------------------------- printers ---

async function loadPrinters() {
  const data = await api("GET", "/api/printers");
  state.adDirectory = !!data.ad_directory;
  state.encryptedOnly = !!data.encrypted_only;
  state.publicHost = data.public_host || "";
  state.printers = data.printers;
  return data;
}

/* Search, view and page of the printer overview: kept while the page refreshes itself. The toolbar is
   always there once there is a printer, so the page looks the same with two printers as with fifty. */
const printerView = { q: "", page: 0, list: false, chosen: false };
const LIST_FROM = 6;   // from this many printers on the list is the default; a choice made by hand always wins
try {
  const v = localStorage.getItem("sc-printer-view");
  if (v === "list" || v === "cards") { printerView.list = v === "list"; printerView.chosen = true; }
} catch (e) { /* storage blocked */ }

function printerMatches(p, words) {
  const text = [p.display, p.name, p.model, p.driver_name, p.location, p.device_uri, (p.device || {}).serial, (p.groups || []).join(" ")]
    .join(" ").toLowerCase();
  return words.every(w => text.includes(w));
}

async function pagePrinters(main) {
  const add = h("button", { class: "btn primary", disabled: readOnly(), onclick: () => addPrinterDialog() }, icon("plus"), t("pr.add"));
  const list = h("div", {});
  const search = h("input", { type: "search", class: "search", value: printerView.q, placeholder: t("pr.search_ph"),
    "aria-label": t("pr.search_ph"), spellcheck: "false", autocomplete: "off" });
  const count = h("span", { class: "small muted" });
  const viewBtn = (isList, key) => h("button", { class: "btn small" + (printerView.list === isList ? " on" : ""),
    "aria-pressed": String(printerView.list === isList), onclick: () => {
      printerView.list = isList; printerView.chosen = true; printerView.page = 0;
      try { localStorage.setItem("sc-printer-view", isList ? "list" : "cards"); } catch (e) { /* storage blocked */ }
      draw(); } }, t(key));
  const views = h("div", { class: "seg", role: "group", "aria-label": t("pr.view") });
  const toolbar = h("div", { class: "toolbar" }, search, views, count);
  const pager = h("div", { class: "pager" });
  main.replaceChildren(pageHead(t("pr.title"), t("pr.sub"), add), toolbar, list, pager);
  let printers = null;
  search.addEventListener("input", () => { printerView.q = search.value; printerView.page = 0; draw(); });

  function draw() {
    if (!printers) return;
    if (!printerView.chosen) printerView.list = printers.length >= LIST_FROM;
    views.replaceChildren(viewBtn(false, "pr.view_cards"), viewBtn(true, "pr.view_list"));
    toolbar.style.display = printers.length || printerView.q ? "" : "none";
    pager.replaceChildren();
    if (!printers.length) {
      list.className = "cards";
      list.replaceChildren(h("div", { class: "card empty", style: "grid-column:1/-1" },
        h("h2", {}, t("pr.empty_title")), h("div", {}, t("pr.empty_text")),
        h("button", { class: "btn primary", disabled: readOnly(), onclick: () => addPrinterDialog() }, icon("plus"), t("pr.empty_btn"))));
      return;
    }
    const words = printerView.q.toLowerCase().split(/\s+/).filter(Boolean);
    const shown = printers.filter(p => printerMatches(p, words));
    count.textContent = words.length ? t("pr.count", { n: shown.length, total: printers.length }) : "";
    list.className = printerView.list ? "plist card" : "cards";
    if (!shown.length) {
      list.className = "";
      list.replaceChildren(h("div", { class: "card pad muted" }, t("pr.none_found", { q: printerView.q.trim() })));
      return;
    }
    const size = printerView.list ? 100 : 48;
    const pages = Math.ceil(shown.length / size);
    printerView.page = Math.min(printerView.page, pages - 1);
    const part = shown.slice(printerView.page * size, (printerView.page + 1) * size);
    redrawKeepingFocus(list, part.map(printerView.list ? printerRow : printerCard));
    if (pages > 1) {
      const goTo = n => { printerView.page = n; draw(); main.scrollIntoView({ block: "start" }); };
      pager.replaceChildren(
        h("button", { class: "btn small", disabled: printerView.page === 0, onclick: () => goTo(printerView.page - 1) }, t("pr.prev")),
        h("span", { class: "small muted" }, t("pr.page", { p: printerView.page + 1, n: pages })),
        h("button", { class: "btn small", disabled: printerView.page >= pages - 1, onclick: () => goTo(printerView.page + 1) }, t("pr.next")));
    }
  }

  const render = async () => {
    if (state.page !== "printers") return;
    let data;
    try { data = await loadPrinters(); } catch (e) { list.replaceChildren(h("div", { class: "note bad" }, e.message)); return; }
    if (document.querySelector(".menu .pop")) return; // do not destroy an open menu
    printers = data.printers;
    draw();
  };
  await render();
  state.timer = setInterval(render, 15000);
}

function fmtNum(n) { return Number(n).toLocaleString(state.lang === "de" ? "de-DE" : "en-GB"); }

/* Page counter, with what was printed lately once there is a count from an earlier day */
function pagesText(p) {
  const n = p.device && p.device.pages;
  if (!Number.isInteger(n)) return "";
  const l = p.lately;
  return t("pg.total", { n: fmtNum(n) }) + (l ? " · " + (l.days > 1 ? t("pg.days", { n: fmtNum(l.pages), d: l.days }) : t("pg.day", { n: fmtNum(l.pages) })) : "");
}

function markerList(dev) {
  if (!dev || !dev.markers || !dev.markers.length) return null;
  return h("div", { class: "markers" }, dev.markers.map(m => {
    const known = m.level >= 0;
    const pct = known ? Math.min(100, m.level) : 0;
    const low = known && m.level <= (m.low || 10) && !/waste/.test(m.type);
    const bar = h("div", { class: "bar" + (low ? " low" : "") }, h("i", { style: `width:${m.level === -3 ? 50 : pct}%` + (m.color ? `;background:${m.color}` : "") }));
    return h("div", { class: "marker" }, h("span", { class: "label", title: m.name }, m.name),
      h("span", { class: "val" }, known ? m.level + " %" : m.level === -3 ? t("mk.present") : "?"), bar,
      Number.isInteger(m.pages) ? h("span", { class: "rest" }, t("mk.pages", { n: fmtNum(m.pages) })) : null);
  }));
}

function printerCard(p) {
  const [cls, text] = printerStatus(p);
  const share = sw(p.shared, async (on, input) => {
    try {
      await api("POST", `/api/printers/${encodeURIComponent(p.name)}/shared`, { shared: on });
      p.shared = on;
      toast(t(on ? "pr.now_shared" : "pr.unshared", { name: p.display }));
    } catch (e) { input.checked = !on; toast(e.message, true); }
  }, t("pr.shared"), readOnly() || p.managed);
  const menuBtn = h("button", { class: "btn icon", "aria-label": t("pr.more"), "aria-haspopup": "menu", "aria-expanded": "false",
    "data-fk": "menu:" + p.name }, icon("dots"));
  share.input.setAttribute("data-fk", "share:" + p.name);
  const menu = h("div", { class: "menu" }, menuBtn);
  menuBtn.addEventListener("click", ev => { ev.stopPropagation(); openMenu(menu, p); });
  const showDriverName = p.driver === "model" || p.driver === "";
  const meta = h("dl", { class: "meta" },
    h("dt", {}, t("pr.queue")), h("dd", {}, h("code", {}, p.name)),
    h("dt", {}, t("pr.device")), h("dd", {}, p.device_uri),
    showDriverName && p.driver_name ? [h("dt", {}, t("pr.driver")), h("dd", {}, p.driver_name)] : null,
    p.location ? [h("dt", {}, t("pr.location")), h("dd", {}, p.location)] : null,
    pagesText(p) ? [h("dt", {}, t("pg.counter")), h("dd", {}, pagesText(p))] : null,
    p.device && p.device.serial ? [h("dt", {}, t("pg.serial")), h("dd", {}, p.device.serial)] : null,
    groupChips(p.groups),
    defaultChips(p.defaults),
    h("dt", {}, t("pr.jobs")), h("dd", {}, p.queued ? t("pr.jobs_n", { n: p.queued }) : t("common.none")));
  const drvKey = { everywhere: "drv.everywhere", postscript: "drv.postscript", raw: "drv.raw", model: "drv.model" }[p.driver];
  return h("article", { class: "card pcard st-" + cls },
    h("div", { class: "top" },
      h("div", {}, h("div", { class: "title" }, p.display), h("div", { class: "sub" }, p.model || "")),
      h("div", { class: "row", style: "flex-wrap:nowrap" }, h("span", { class: "pill " + cls }, text), menu)),
    meta,
    markerList(p.device),
    p.shared ? h("div", { class: "copyline", title: t("pr.client_url") },
      h("code", {}, p.client_url),
      h("button", { class: "btn icon small", "aria-label": t("pr.copy_url"), "data-fk": "copy:" + p.name, onclick: () => copy(p.client_url) }, icon("copy"))) : null,
    h("div", { class: "foot" }, share.el, drvKey ? h("span", { class: "pill plain" }, t(drvKey)) : null));
}

/* One line per printer for large installations: the same switch and menu as the card */
function printerRow(p) {
  const [cls, text] = printerStatus(p);
  const share = sw(p.shared, async (on, input) => {
    try {
      await api("POST", `/api/printers/${encodeURIComponent(p.name)}/shared`, { shared: on });
      p.shared = on;
      toast(t(on ? "pr.now_shared" : "pr.unshared", { name: p.display }));
    } catch (e) { input.checked = !on; toast(e.message, true); }
  }, t("pr.shared_short"), readOnly() || p.managed);
  share.input.setAttribute("data-fk", "share:" + p.name);
  const menuBtn = h("button", { class: "btn icon", "aria-label": t("pr.more"), "aria-haspopup": "menu", "aria-expanded": "false",
    "data-fk": "menu:" + p.name }, icon("dots"));
  const menu = h("div", { class: "menu" }, menuBtn);
  menuBtn.addEventListener("click", ev => { ev.stopPropagation(); openMenu(menu, p); });
  return h("div", { class: "prow st-" + cls },
    h("div", { class: "who" }, h("div", { class: "title" }, p.display),
      h("div", { class: "small muted" }, [p.name, p.model, p.location, pagesText(p)].filter(Boolean).join(" · "))),
    h("div", { class: "chips" }, (p.groups || []).map(g => h("span", { class: "pill info" }, g))),
    h("span", { class: "pill " + cls }, text),
    h("span", { class: "small muted jobs" }, p.queued ? t("pr.jobs_n", { n: p.queued }) : ""),
    share.el, menu);
}

/* AD groups of a printer: entered as text, separated by commas */
function parseGroups(text) { return text.split(/[,;\n]/).map(x => x.trim()).filter(Boolean); }

function groupsField(initial) {
  const input = h("input", { type: "text", value: (initial || []).join(", "), maxlength: "2500", spellcheck: "false",
    autocomplete: "off", placeholder: t("add.groups_ph") });
  const plain = { el: field(t("add.groups"), input, t("add.groups_hint")), input, values: () => parseGroups(input.value) };
  if (!state.adDirectory) return plain;
  return groupPicker(initial || []);
}

/* AD groups from the directory: chips for the chosen ones, a search field with suggestions (no typing
   errors). A name that is not found can still be added with Enter – it is marked. */
function groupPicker(initial) {
  const chosen = [...initial];
  const unknown = new Set();
  const chips = h("div", { class: "gp-chips" });
  const q = h("input", { type: "search", class: "search", placeholder: t("gp.search_ph"), autocomplete: "off", spellcheck: "false",
    role: "combobox", "aria-expanded": "false", "aria-label": t("gp.search_ph") });
  const list = h("div", { class: "gp-list", role: "listbox" });
  const add = name => {
    if (!name || chosen.some(x => x.toLowerCase() === name.toLowerCase())) return;
    chosen.push(name); draw(); q.value = ""; list.replaceChildren(); q.setAttribute("aria-expanded", "false"); q.focus();
  };
  function draw() {
    chips.replaceChildren(...[...chosen.map(g => h("span", { class: "pill " + (unknown.has(g.toLowerCase()) ? "warn" : "info"),
      title: unknown.has(g.toLowerCase()) ? t("gp.not_found") : g }, g,
      h("button", { class: "gp-x", type: "button", "aria-label": t("gp.remove", { name: g }), onclick: () => { chosen.splice(chosen.indexOf(g), 1); draw(); } }, "×"))),
      chosen.length ? null : h("small", { class: "muted" }, t("gp.all"))].filter(Boolean));
  }
  let timer = null, seq = 0;
  const search = async () => {
    const mine = ++seq;
    try {
      const r = await api("GET", "/api/ad/groups?q=" + encodeURIComponent(q.value.trim()));
      if (mine !== seq) return;
      const rows = r.groups.filter(g => !chosen.some(x => x.toLowerCase() === g.name.toLowerCase()));
      list.replaceChildren(...(rows.length ? rows.map(g => h("button", { type: "button", class: "gp-opt", role: "option", onclick: () => add(g.name) },
        h("strong", {}, g.name), g.description ? h("span", {}, " – " + g.description) : null, h("small", {}, g.where))) :
        [h("small", { class: "muted gp-empty" }, t("gp.none", { q: q.value.trim() }))]));
      q.setAttribute("aria-expanded", "true");
    } catch (e) { list.replaceChildren(h("small", { class: "bad gp-empty" }, e.message)); }
  };
  q.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(search, 250); });
  q.addEventListener("focus", () => { if (!list.childElementCount) search(); });
  q.addEventListener("keydown", ev => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      const first = list.querySelector(".gp-opt");
      const typed = q.value.trim();
      if (first && typed && first.querySelector("strong").textContent.toLowerCase() === typed.toLowerCase()) first.click();
      else if (typed) { unknown.add(typed.toLowerCase()); add(typed); }
    } else if (ev.key === "Escape") { list.replaceChildren(); q.setAttribute("aria-expanded", "false"); }
  });
  draw();
  // a div, not a label: a click on the label would go to the first button inside (the × of a chip)
  const el = h("div", { class: "field", role: "group", "aria-label": t("add.groups") },
    h("span", {}, t("add.groups")), chips, q, list, h("small", {}, t("gp.hint")));
  return { el, input: q, values: () => [...chosen] };
}

function groupChips(groups) {
  return groups && groups.length ? [h("dt", {}, t("pr.groups")),
    h("dd", { class: "chips" }, groups.map(g => h("span", { class: "pill info" }, g)))] : null;
}

/* What the queue prints with when the client sends nothing else: duplex, colour, paper, tray */
function defaultChips(d) {
  const items = [["sides", "def.sides"], ["print-color-mode", "def.color"], ["media", "def.media"], ["media-source", "def.tray"]]
    .filter(([k]) => d && d[k])
    .map(([k, title]) => h("span", { class: "pill plain", title: t(title) }, label(k, d[k])));
  return items.length ? [h("dt", {}, t("def.legend")), h("dd", { class: "chips" }, items)] : null;
}

function closeMenus(refocus) {
  document.querySelectorAll(".menu .pop").forEach(m => {
    const btn = m.parentElement && m.parentElement.querySelector("[aria-haspopup]");
    m.remove();
    if (btn) {
      btn.setAttribute("aria-expanded", "false");
      if (refocus) btn.focus();   // keyboard users go on where they were
    }
  });
}
document.addEventListener("click", closeMenus);
document.addEventListener("keydown", e => { if (e.key === "Escape") closeMenus(true); });

function openMenu(menu, p) {
  const wasOpen = menu.querySelector(".pop");
  closeMenus();
  if (wasOpen) return;
  const act = (text, fn, cls) => h("button", { class: cls || null, role: "menuitem", onclick: ev => { ev.stopPropagation(); closeMenus(); fn(); } }, text);
  const paused = p.state === "stopped";
  const pop = h("div", { class: "pop", role: "menu" },
    p.managed ? h("div", { class: "small muted", style: "padding:6px 12px;max-width:230px" }, t("file.printer")) : act(t("menu.edit"), () => editPrinterDialog(p)),
    p.driver === "raw" ? null : act(t("menu.test"), () => testPage(p)),   // raw: CUPS's page would print as garbage
    act(t(paused ? "menu.resume" : "menu.pause"), () => printerAction(p, paused ? "resume" : "pause", t(paused ? "msg.resumed" : "msg.paused"))),
    act(t(p.accepting ? "menu.reject" : "menu.accept"), () => printerAction(p, p.accepting ? "reject" : "accept", t("common.done"))),
    act(t("menu.refresh"), () => printerAction(p, "refresh", t("msg.queried"))),
    act(t("menu.reread"), () => rereadPrinter(p)),
    p.queued ? act(t("menu.move"), () => moveJobsDialog(p)) : null,
    p.queued ? act(t("menu.cancel_all"), async () => {
      if (await confirmBox(t("msg.cancel_all_t"), t("msg.cancel_all_q", { n: p.queued, name: p.display }), t("menu.cancel_all"), true)) {
        printerAction(p, "cancel-all", t("msg.cancel_all_ok"));
      }
    }) : null,
    p.device_uri.startsWith("ipp") ? act(t("menu.another"), () => addPrinterDialog(p)) : null,
    p.managed ? null : [h("hr"), act(t("menu.delete"), () => deletePrinter(p), "danger")]);
  menu.append(pop);
  const opener = menu.querySelector("[aria-haspopup]");
  if (opener) opener.setAttribute("aria-expanded", "true");
  // arrow keys, Home and End move between the entries (menu pattern)
  pop.addEventListener("keydown", e => {
    const items = [...pop.querySelectorAll("button")];
    const i = items.indexOf(document.activeElement);
    const to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: items.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    items[(to + items.length) % items.length].focus();
  });
  // open upwards when it does not fit below the button but does above
  const r = pop.getBoundingClientRect(), b = menu.getBoundingClientRect();
  if (r.bottom > window.innerHeight - 8 && b.top - r.height - 8 > 0) pop.classList.add("up");
  pop.querySelector("button").focus();
}

async function printerAction(p, action, okMsg) {
  try {
    await api("POST", `/api/printers/${encodeURIComponent(p.name)}/action`, { action });
    toast(okMsg);
    if (state.page === "printers") go("printers");
  } catch (e) { toast(e.message, true); }
}

/* Device swapped (same address): read its description again; scripts then set it up anew */
async function rereadPrinter(p) {
  if (!await confirmBox(t("msg.reread_t"), t("msg.reread_q", { name: p.display }), t("msg.reread_btn"))) return;
  toast(t("msg.reread_wait"));
  try {
    const res = await api("POST", `/api/printers/${encodeURIComponent(p.name)}/reread`);
    toast(t("msg.reread_ok", { name: p.display }) + skippedText(res.skipped));
    if (state.page === "printers") go("printers");
  } catch (e) { toast(e.message, true); }
}

async function testPage(p) {
  try {
    const res = await api("POST", `/api/printers/${encodeURIComponent(p.name)}/action`, { action: "test" });
    toast(res.job ? t("msg.test_sent", { job: res.job }) : t("msg.test_sent_nojob"));
    if (state.page === "printers") go("printers");
  } catch (e) { toast(e.message, true); }
}

async function deletePrinter(p) {
  if (!await confirmBox(t("msg.del_t"), t("msg.del_q", { name: p.display, queue: p.name }), t("common.delete"), true)) return;
  try {
    await api("DELETE", `/api/printers/${encodeURIComponent(p.name)}`);
    toast(t("msg.deleted"));
    go("printers");
  } catch (e) { toast(e.message, true); }
}

function moveJobsDialog(p) {
  const others = state.printers.filter(x => x.name !== p.name);
  if (!others.length) { toast(t("msg.no_other"), true); return; }
  const sel = select(others.map(o => [o.name, o.display]));
  const btn = h("button", { class: "btn primary" }, t("move.btn"));
  const d = dialog(t("move.title"), [h("p", {}, t("move.text", { name: p.display })), field(t("move.target"), sel)],
    [h("button", { class: "btn", onclick: () => d.close() }, t("common.cancel")), btn]);
  btn.addEventListener("click", () => busy(btn, async () => {
    try {
      await api("POST", `/api/printers/${encodeURIComponent(p.name)}/action`, { action: "move-jobs", target: sel.value });
      toast(t("move.ok")); d.close(); go("printers");
    } catch (e) { toast(e.message, true); }
  }));
}

function defaultsFieldset(choices, current) {
  const sels = {};
  const rows = [];
  const add = (key, title, values) => {
    if (!values || !values.length) return;
    // A value once set stays in the printer description: "printer default" could not bring the old one
    // back, so it is only offered while nothing is set
    const empty = current[key] ? [] : [["", t("def.printer")]];
    sels[key] = select(empty.concat(values.map(v => [v, label(key, v)])), current[key] || "");
    rows.push(field(title, sels[key]));
  };
  add("media-source", t("def.tray"), choices["media-source"]);
  add("media", t("def.media"), choices.media);
  add("sides", t("def.sides"), choices.sides);
  add("print-color-mode", t("def.color"), choices["print-color-mode"]);
  if (!rows.length) return { el: null, values: () => ({}) };
  return {
    el: h("fieldset", {}, h("legend", {}, t("def.legend")), h("div", { class: "grid2" }, rows),
      h("small", { class: "muted", style: "display:block;margin:-6px 0 12px" }, t("def.hint"))),
    values: () => Object.fromEntries(Object.entries(sels).map(([k, s]) => [k, s.value]).filter(([, v]) => v)),
  };
}

function skippedText(list) {
  const names = { sides: t("def.sides"), "print-color-mode": t("def.color"), "media-source": t("def.tray"), media: t("def.media") };
  return (list || []).length ? " " + t("def.skipped", { list: list.map(k => names[k] || k).join(", ") }) : "";
}

/* Driver choice: driverless, by model (search over "lpinfo -m"), PostScript, raw.
   opts: { ipp, driverless, initial, ppd, query, first: a driver { ppd, name } that is always offered, on top } */
function driverPicker(opts) {
  const choices = [];
  if (opts.ipp) choices.push(["everywhere", t(opts.driverless ? "drvp.everywhere_rec" : "drvp.everywhere")]);
  choices.push(["model", t("drvp.model")], ["postscript", t("drvp.postscript")], ["raw", t("drvp.raw")]);
  const kind = select(choices, opts.initial);
  const hint = h("small", {});
  const query = h("input", { type: "search", placeholder: t("drvp.search_ph"), value: opts.query || "", autocomplete: "off" });
  const results = h("select", { size: "6" });
  const status = h("small", { class: "muted" });
  const modelBox = h("div", {}, field(t("drvp.search"), query), field(t("drvp.results"), results, status));
  let chosen = opts.ppd || "";
  let timer = null;
  let seq = 0;

  const search = async () => {
    const q = query.value.trim();
    const mine = ++seq;
    const first = opts.first ? [opts.first] : [];
    if (!q && !first.length) { results.replaceChildren(); status.textContent = ""; return; }
    status.textContent = t("drvp.searching");
    try {
      const res = q ? await api("GET", "/api/drivers?q=" + encodeURIComponent(q)) : { drivers: [] };
      res.drivers = [...first, ...res.drivers.filter(d => !first.some(f => f.ppd === d.ppd))];
      if (mine !== seq) return; // an older search finished late
      results.replaceChildren(...res.drivers.map(d => {
        const o = h("option", { value: d.ppd }, d.name);
        if (d.ppd === chosen) o.selected = true;
        return o;
      }));
      if (!results.value && res.drivers.length) { results.selectedIndex = 0; chosen = results.value; }
      status.textContent = res.drivers.length ? "" : t("drvp.none");
    } catch (e) { status.textContent = e.message; }
  };
  query.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(search, 300); });
  results.addEventListener("change", () => { chosen = results.value; });

  const update = () => {
    hint.textContent = t("drvp.h_" + kind.value);
    modelBox.classList.toggle("hidden", kind.value !== "model");
    if (kind.value === "model" && !results.options.length && (query.value.trim() || opts.first)) search();
  };
  kind.addEventListener("change", () => { update(); if (opts.onchange) opts.onchange(kind.value); });
  update();

  return {
    el: h("div", {}, field(t("drvp.label"), kind, hint), modelBox),
    kind: () => kind.value,
    value: () => {
      if (kind.value !== "model") return { driver: kind.value, ppd: "" };
      if (!results.value) return null;
      return { driver: "model", ppd: results.value };
    },
    focusModel: () => query.focus(),
  };
}

function addPrinterDialog(fromPrinter) {
  const host = h("input", { type: "text", placeholder: t("add.address_ph"), autocomplete: "off" });
  const probeBtn = h("button", { class: "btn primary", type: "submit" }, t("add.query"));
  const result = h("div", {});
  const createBtn = h("button", { class: "btn primary", disabled: true }, t("add.create"));
  const form = h("form", { class: "row", style: "align-items:flex-end;margin-bottom:16px" },
    h("div", { class: "grow" }, field(t("add.address"), host)), h("div", { style: "margin-bottom:14px" }, probeBtn));
  let created = false;
  let picked = false;     // from the search, not typed
  const search = fromPrinter ? null : searchBox(address => {
    host.value = address;
    picked = true;
    probe();
  });
  const showSearch = () => {
    collect = null;
    picked = false;
    createBtn.disabled = true;
    result.replaceChildren();
    host.value = "";
    back.classList.add("hidden");
    search.el.classList.remove("hidden");
    search.refresh();
  };
  const back = h("button", { class: "btn hidden", type: "button", onclick: showSearch }, t("find.back"));
  const d = dialog(t(fromPrinter ? "add.title_more" : "add.title"), [form, result, search && search.el],
    [search && back, h("button", { class: "btn", onclick: () => d.close() }, t("common.close")), createBtn]);
  let collect = null;
  d.addEventListener("close", () => { if (search) search.end(); if (created) go("printers"); });

  const probe = async () => {
    result.replaceChildren();
    createBtn.disabled = true;
    collect = null;
    let info;
    try { info = await busy(probeBtn, () => api("POST", "/api/probe", { host: host.value.trim() })); }
    catch (e) { result.replaceChildren(h("div", { class: "note bad" }, e.message)); return; }
    collect = buildAddForm(result, info, fromPrinter);
    if (search) { search.el.classList.add("hidden"); back.classList.remove("hidden"); }
    createBtn.disabled = false;
  };
  form.addEventListener("submit", ev => { ev.preventDefault(); probe(); });
  // "Create" uses what the query found: after changing the address, query again first
  host.addEventListener("input", () => {
    picked = false;
    if (!collect) return;
    collect = null;
    createBtn.disabled = true;
    result.prepend(h("div", { class: "note warn" }, t("add.query_again")));
  });
  createBtn.addEventListener("click", () => busy(createBtn, async () => {
    if (!collect) return;
    const body = collect();
    if (!body) return;
    try {
      const res = await api("POST", "/api/printers", body);
      toast(t("add.created", { name: body.display }) + skippedText(res.skipped));
      created = true;
      // picked from the search: back to the list, the next printer is waiting there
      if (picked) showSearch(); else d.close();
    } catch (e) { toast(e.message, true); }
  }).finally(() => { createBtn.disabled = !collect; }));

  if (fromPrinter) {
    const m = /^ipps?:\/\/(\[[^\]]+\]|[^:/]+)(?::(\d+))?/.exec(fromPrinter.device_uri);
    if (m) { host.value = m[1].replace(/^\[|\]$/g, "") + (m[2] && m[2] !== "631" ? ":" + m[2] : ""); probe(); }
  } else host.focus();
}

/* "Search the network": the server looks for printers, this shows what it has found so far. */
function searchBox(pick) {
  const nets = h("input", { type: "text", maxlength: "500", placeholder: "192.168.20.0/24", autocomplete: "off", spellcheck: "false" });
  const start = h("button", { class: "btn", type: "submit" }, icon("search"), t("find.start"));
  const stop = h("button", { class: "btn hidden", type: "button" }, t("find.stop"));
  const status = h("div", { class: "small muted", role: "status" });
  const bar = h("progress", { class: "hidden", max: "1", value: "0", "aria-label": t("find.title") });
  const list = h("div", { class: "findlist" });
  let timer = null;
  let over = false;
  let shown = "";
  let first = true;

  const row = f => h("div", { class: "findrow" },
    h("div", { class: "grow" },
      h("strong", {}, f.model || t(f.sure ? "add.unknown_model" : "find.unsure")),
      h("div", { class: "small muted" }, [f.host, f.name, f.location].filter(Boolean).join(" · ")),
      h("div", { class: "tags" },
        f.driverless ? h("span", { class: "pill ok" }, t("add.driverless")) : null,
        f.kind === "socket" ? h("span", { class: "pill warn" }, t("add.raw_only")) : null,
        f.color ? h("span", { class: "pill plain" }, t("add.color")) : null,
        f.duplex ? h("span", { class: "pill plain" }, t("add.duplex")) : null)),
    h("button", { class: "btn", type: "button", "aria-label": t("find.pick_name", { name: f.model || f.host }), onclick: () => pick(f.host) }, t("find.pick")));

  const refresh = async () => {
    clearTimeout(timer);
    let s;
    try { s = await api("GET", "/api/search"); }
    catch (e) { if (!over) status.textContent = e.message; return; }
    if (over) return;
    if (first && !nets.value) nets.value = s.networks;
    first = false;
    start.classList.toggle("hidden", s.running);
    stop.classList.toggle("hidden", !s.running);
    bar.classList.toggle("hidden", !s.running);
    bar.max = s.total || 1;
    bar.value = s.done;
    const texts = [];
    if (s.running) texts.push(t("find.running", { done: s.done, total: s.total, n: s.found.length }));
    else if (s.total) {
      texts.push(t(s.stopped ? "find.stopped" : "find.done", { n: s.found.length, nets: s.networks }));
      if (!s.found.length && !s.stopped) texts.push(t("find.none"));
    }
    if (s.known && s.total) texts.push(t("find.known", { n: s.known }));
    status.textContent = texts.join(" ");
    const now = JSON.stringify(s.found);
    if (now !== shown) { shown = now; list.replaceChildren(...s.found.map(row)); }   // keeps the focus otherwise
    if (s.running) timer = setTimeout(refresh, 1000);
  };
  stop.addEventListener("click", async () => {
    try { await api("DELETE", "/api/search"); } catch (e) { toast(e.message, true); }
    refresh();
  });
  const form = h("form", { class: "row", style: "align-items:flex-end" },
    h("div", { class: "grow" }, field(t("find.nets"), nets)), h("div", { style: "margin-bottom:14px" }, start, stop));
  form.addEventListener("submit", async ev => {
    ev.preventDefault();
    try { await busy(start, () => api("POST", "/api/search", { networks: nets.value.trim() })); }
    catch (e) { toast(e.message, true); return; }
    refresh();
  });
  refresh();
  return {
    el: h("fieldset", { class: "find" }, h("legend", {}, t("find.title")), form,
      h("small", { class: "muted", style: "display:block;margin:-6px 0 12px" }, t("find.hint")), bar, status, list),
    refresh, end: () => { over = true; clearTimeout(timer); },
  };
}

function buildAddForm(target, info, fromPrinter) {
  const tags = [];
  if (info.kind === "ipp") tags.push(h("span", { class: "pill ok" }, t(info.tls ? "add.ipp_tls" : "add.ipp")));
  else tags.push(h("span", { class: "pill warn" }, t("add.raw_only")));
  if (info.driverless) tags.push(h("span", { class: "pill ok" }, t("add.driverless")));
  if (info.color) tags.push(h("span", { class: "pill plain" }, t("add.color")));
  if (info.duplex) tags.push(h("span", { class: "pill plain" }, t("add.duplex")));
  if (info.sources && info.sources.length) tags.push(h("span", { class: "pill plain" }, t("add.sources", { n: info.sources.length })));

  const found = h("div", { class: "found" }, h("div", { class: "ic" }, icon("printer")),
    h("div", {}, h("h3", {}, info.model || t("add.unknown_model")),
      h("div", { class: "small muted" }, info.uri + (info.location ? " · " + info.location : "")),
      h("div", { class: "tags" }, tags)));

  const baseName = cleanDisplay(fromPrinter ? fromPrinter.display + " " + t("add.tray_suffix") : (info.info || info.model || "Printer")) || "Printer";
  const display = h("input", { type: "text", value: baseName, maxlength: "80" });
  const name = h("input", { type: "text", value: slug(baseName), maxlength: "63", spellcheck: "false" });
  let nameTouched = false;
  name.addEventListener("input", () => { nameTouched = true; });
  display.addEventListener("input", () => { if (!nameTouched) name.value = slug(display.value); });
  const location = h("input", { type: "text", value: info.location || (fromPrinter ? fromPrinter.location : ""), maxlength: "120" });

  const choices = {
    "media-source": info.sources,
    media: (info.media || []).filter(m => MAPPABLE_MEDIA.includes(m)),
    sides: info.sides,
    "print-color-mode": (info.color_modes || []).filter(c => c === "color" || c === "monochrome"),
  };
  const defs = info.kind === "ipp" ? defaultsFieldset(choices, {}) : { el: null, values: () => ({}) };

  // IPP and driverless → driverless; otherwise search a driver by model.
  const initial = info.kind === "ipp" && info.driverless ? "everywhere" : "model";
  const picker = driverPicker({
    ipp: info.kind === "ipp", driverless: info.driverless, initial, query: info.model || "",
    first: info.suggested && info.suggested.ppd ? info.suggested : null,
    onchange: v => { if (defs.el) defs.el.style.display = v === "raw" ? "none" : ""; },
  });
  const incomplete = info.incomplete ? h("div", { class: "note warn" }, t("add.incomplete")) : null;
  const shared = sw(true, null, t("add.share"));
  const groups = groupsField(fromPrinter ? fromPrinter.groups : []);

  target.replaceChildren(...[found,
    h("div", { class: "grid2" },
      field(t("add.display"), display, t("add.display_hint")),
      field(t("add.queue"), name, t("add.queue_hint"))),
    field(t("add.location"), location),
    groups.el,
    incomplete,
    picker.el,
    defs.el,
    h("div", { style: "margin-top:4px" }, shared.el)].filter(Boolean));
  if (initial === "model" && !info.model) setTimeout(() => picker.focusModel(), 50);

  return () => {
    const drv = picker.value();
    if (!drv) { toast(t("drvp.pick"), true); picker.focusModel(); return null; }
    const body = {
      name: name.value.trim(), display: display.value.trim(), location: location.value.trim(),
      host: info.host, kind: info.kind, port: info.port, path: info.path || "", tls: !!info.tls,
      driver: drv.driver, ppd: drv.ppd, shared: shared.input.checked, model: info.model || "",
      defaults: drv.driver === "raw" ? {} : defs.values(), groups: groups.values(),
    };
    if (!body.display) return fieldError(display, t("add.display_missing"));
    if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$/.test(body.name)) return fieldError(name, t("add.queue_invalid"));
    return body;
  };
}

async function editPrinterDialog(p) {
  let opts = { defaults: {}, choices: {}, driver: p.driver, ppd: "", driver_name: p.driver_name };
  try { opts = await api("GET", `/api/printers/${encodeURIComponent(p.name)}/options`); }
  catch (e) { toast(e.message, true); }
  const display = h("input", { type: "text", value: p.display, maxlength: "80" });
  const queue = h("input", { type: "text", value: p.name, maxlength: "63", spellcheck: "false", autocomplete: "off" });
  const location = h("input", { type: "text", value: p.location, maxlength: "120" });
  const model = h("input", { type: "text", value: p.model || "", maxlength: "120", autocomplete: "off" });
  const shared = sw(p.shared, null, t("pr.shared"));
  const groups = groupsField(p.groups);
  const defs = defaultsFieldset(opts.choices || {}, opts.defaults || {});
  const isIpp = p.device_uri.startsWith("ipp");
  let snmpOwn = null;
  try { snmpOwn = snmpOwnFields(await api("GET", `/api/printers/${encodeURIComponent(p.name)}/snmp`)); }
  catch (e) { /* the rest of the dialog works without it */ }
  const startDriver = opts.driver || (isIpp ? "everywhere" : "postscript");
  const picker = driverPicker({ ipp: isIpp, driverless: false, initial: startDriver, ppd: opts.ppd || "",
    first: opts.ppd ? { ppd: opts.ppd, name: opts.driver_name || opts.ppd } : null,      // the present one, also if the list lacks it
    query: opts.driver === "model" ? (opts.driver_name || "").replace(/,.*$/, "") : (p.model || "") });
  const save = h("button", { class: "btn primary" }, t("common.save"));
  const d = dialog(t("edit.title"), [
    h("div", { class: "found" }, h("div", { class: "ic" }, icon("printer")),
      h("div", {}, h("h3", {}, p.name), h("div", { class: "small muted" }, p.device_uri),
        opts.driver_name ? h("div", { class: "small muted" }, t("drvp.current") + ": " + opts.driver_name) : null)),
    field(t("add.display"), display, t("edit.display_hint")),
    field(t("add.queue"), queue, t("edit.queue_hint")),
    field(t("edit.model"), model, t("edit.model_hint")),
    field(t("add.location"), location), groups.el, picker.el, defs.el, shared.el, snmpOwn ? snmpOwn.el : null,
  ], [h("button", { class: "btn", onclick: () => d.close() }, t("common.cancel")), save]);
  save.addEventListener("click", () => busy(save, async () => {
    const drv = picker.value();
    if (!drv) { toast(t("drvp.pick"), true); return; }
    const changed = drv.driver !== startDriver || (drv.driver === "model" && drv.ppd !== (opts.ppd || ""));
    const newName = queue.value.trim();
    if (!display.value.trim()) return fieldError(display, t("add.display_missing"));
    if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$/.test(newName)) return fieldError(queue, t("add.queue_invalid"));
    if (newName !== p.name && !await confirmBox(t("edit.rename_t"), t("edit.rename_q", { old: p.name, name: newName }), t("common.save"))) return;
    try {
      const res = await api("PUT", `/api/printers/${encodeURIComponent(p.name)}`, {
        name: newName, display: display.value.trim(), location: location.value.trim(), shared: shared.input.checked,
        defaults: defs.values(), driver: changed ? drv.driver : "", ppd: changed ? drv.ppd : "", groups: groups.values(),
        // only a change made by hand is stored; otherwise the model keeps following printer and driver
        model: model.value.trim() === (p.model || "") ? null : model.value.trim(),
      });
      if (snmpOwn && snmpOwn.changed()) {
        // the rest is saved already: with a new name the dialog must not send the old one again
        try { await api("PUT", `/api/printers/${encodeURIComponent(res.name || newName)}/snmp`, snmpOwn.value()); }
        catch (e) { toast(t("snmp.own_failed", { msg: e.message }), true); d.close(); go("printers"); return; }
      }
      toast((res.skipped || []).length ? t("edit.skipped") : t("edit.saved"));
      d.close(); go("printers");
    } catch (e) { toast(e.message, true); }
  }));
}

// ------------------------------------------------------------------- jobs ---

const JOBSTATE = { pending: "info", held: "warn", processing: "info", stopped: "bad", canceled: "plain", aborted: "bad", completed: "ok" };
function jobPill(st) { return h("span", { class: "pill " + (JOBSTATE[st] || "plain") }, I18N.en["js." + st] ? t("js." + st) : st); }

async function pageJobs(main) {
  const body = h("tbody");
  const titles = h("th", {}, t("jobs.doc"));
  const table = h("div", { class: "card tablewrap" }, h("table", {},
    h("thead", {}, h("tr", {}, h("th", {}, t("jobs.no")), titles, h("th", {}, t("jobs.user")), h("th", {}, t("jobs.printer")),
      h("th", {}, t("jobs.status")), h("th", {}, t("jobs.received")), h("th", {}, t("jobs.size")), h("th", {}, ""))), body));
  main.replaceChildren(pageHead(t("jobs.title"), t("jobs.sub")), table);
  const render = async () => {
    if (state.page !== "jobs") return;
    let data;
    try { data = await api("GET", "/api/jobs?which=active"); if (!state.printers.length) await loadPrinters(); }
    catch (e) { body.replaceChildren(h("tr", {}, h("td", { colspan: "8" }, e.message))); return; }
    // an open "Redirect" list would close under the user's hand: wait for the next round
    if (document.activeElement && document.activeElement.tagName === "SELECT" && body.contains(document.activeElement)) return;
    titles.classList.toggle("hidden", data.titles_hidden);
    if (!data.jobs.length) {
      body.replaceChildren(h("tr", {}, h("td", { colspan: "8", class: "muted", style: "text-align:center;padding:30px" }, t("jobs.empty"))));
      return;
    }
    redrawKeepingFocus(body, data.jobs.map(j => jobRow(j, data.titles_hidden)));
  };
  await render();
  state.timer = setInterval(render, 5000);
}

/* Host name if known (DNS/Bonjour), the address below it in small print */
function hostCell(j, small) {
  if (!j.host && !j.host_name) return small ? null : "–";
  const name = j.host_name ? h("div", { class: small ? "small" : null }, j.host_name) : null;
  const addr = j.host && j.host !== j.host_name ? h("div", { class: "small muted mono-addr", title: j.host }, j.host) : null;
  return h("div", {}, name, addr);
}

function jobRow(j, hidden) {
  const act = async (action, target) => {
    try { await api("POST", `/api/jobs/${j.id}/action`, { action, target: target || "" }); toast(t("common.done")); go("jobs"); }
    catch (e) { toast(e.message, true); }
  };
  const others = state.printers.filter(p => p.name !== j.printer);
  const move = select([["", t("jobs.move")]].concat(others.map(p => [p.name, p.display])), "");
  move.style.width = "auto";
  move.setAttribute("aria-label", t("jobs.move_label", { id: j.id }));
  move.addEventListener("change", () => { if (move.value) act("move", move.value); });
  const disp = (state.printers.find(p => p.name === j.printer) || {}).display || j.printer;
  return h("tr", {},
    h("td", {}, j.id),
    hidden ? null : h("td", {}, j.title || "–"),
    h("td", {}, j.user || "–", hostCell(j, true)),
    h("td", {}, disp),
    h("td", {}, jobPill(j.state), j.message ? h("div", { class: "small muted", title: j.message }, cupsText(j.message)) : null),
    h("td", {}, fmtTime(j.created)),
    h("td", { class: "num" }, j.kbytes ? j.kbytes + " KB" : "–"),
    h("td", { class: "actions" }, h("div", { class: "row", style: "justify-content:flex-end;flex-wrap:nowrap" },
      j.state === "held" ? h("button", { class: "btn small", "data-fk": "hold:" + j.id, onclick: () => act("release") }, t("jobs.resume"))
        : h("button", { class: "btn small", "data-fk": "hold:" + j.id, onclick: () => act("hold") }, t("jobs.hold")),
      others.length ? move : null,
      h("button", { class: "btn small danger", "data-fk": "cancel:" + j.id, onclick: async () => {
        if (await confirmBox(t("jobs.cancel_t"), t("jobs.cancel_q", { id: j.id, name: disp }), t("jobs.cancel"), true)) act("cancel");
      } }, t("jobs.cancel")))));
}

// -------------------------------------------------------------------- log ---

async function pageLog(main) {
  const search = h("input", { type: "search", placeholder: t("log.filter"), "aria-label": t("log.filter"),
    style: "width:300px;max-width:100%" });
  const csvBtn = h("button", { class: "btn" }, icon("download"), t("log.csv"));
  csvBtn.addEventListener("click", () => busy(csvBtn, async () => {
    try { download("print-log.csv", await api("GET", "/api/log.csv"), "text/csv;charset=utf-8"); }
    catch (e) { toast(e.message, true); }
  }));
  const body = h("tbody");
  const head = h("tr");
  const sum = h("p", { class: "muted small" });
  main.replaceChildren(pageHead(t("log.title"), t("log.sub"), search, csvBtn),
    h("div", { class: "card tablewrap" }, h("table", {}, h("thead", {}, head), body)), sum);
  let data;
  try { data = await api("GET", "/api/jobs?which=completed"); await loadPrinters(); }
  catch (e) { body.replaceChildren(h("tr", {}, h("td", {}, e.message))); return; }
  head.replaceChildren(...[t("jobs.no"), t("log.completed"), t("jobs.user"), t("log.host"), t("jobs.printer"),
    data.titles_hidden ? null : t("jobs.doc"), t("log.pages"), t("jobs.status")].filter(Boolean).map(x => h("th", {}, x)));
  const names = Object.fromEntries(state.printers.map(p => [p.name, p.display]));
  const draw = () => {
    const q = search.value.trim().toLowerCase();
    const rows = data.jobs.filter(j => !q || [j.user, j.host, j.host_name, j.printer, names[j.printer] || "", j.title].join(" ").toLowerCase().includes(q));
    const pages = rows.reduce((a, j) => a + (j.pages || 0), 0);
    sum.textContent = t("log.sum", { jobs: rows.length, jobs_word: t(rows.length === 1 ? "log.job1" : "log.jobs"),
      pages, pages_word: t(pages === 1 ? "log.page1" : "log.pages_w") }) + (data.titles_hidden ? t("log.hidden") : "");
    if (!rows.length) { body.replaceChildren(h("tr", {}, h("td", { colspan: "8", class: "muted", style: "text-align:center;padding:30px" }, t("log.empty")))); return; }
    body.replaceChildren(...rows.slice(0, 500).map(j => h("tr", {},
      h("td", {}, j.id), h("td", {}, fmtTime(j.completed || j.created)), h("td", {}, j.user || "–"),
      h("td", {}, hostCell(j)), h("td", {}, names[j.printer] || j.printer), data.titles_hidden ? null : h("td", {}, j.title || "–"),
      h("td", { class: "num" }, j.pages || 0), h("td", {}, jobPill(j.state)))));
  };
  search.addEventListener("input", draw);
  draw();
}

/* Tab bar with one tab stop; arrow keys, Home and End move between the tabs. items: [label, panel id,
   badge]; a tab with a badge is highlighted. Returns the bar and a function that selects a tab; onshow(index) shows its content. */
function tabBar(items, onshow, labelText) {
  const bar = h("div", { class: "tabs", role: "tablist", "aria-label": labelText });
  const btns = items.map(([text, panelId, badge], i) =>
    h("button", { type: "button", role: "tab", class: badge ? "hl" : "", id: panelId + "-tab-" + i, "aria-controls": panelId,
      onclick: () => show(i) }, text, badge ? [" ", h("span", { class: "pill ok" }, badge)] : null));
  function show(idx) {
    btns.forEach((b, i) => { b.setAttribute("aria-selected", i === idx ? "true" : "false"); b.tabIndex = i === idx ? 0 : -1; });
    onshow(idx);
  }
  bar.append(...btns);
  bar.addEventListener("keydown", e => {
    const i = btns.indexOf(document.activeElement);
    const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: btns.length - 1 }[e.key];
    if (i < 0 || to === undefined) return;
    e.preventDefault();
    const n = (to + btns.length) % btns.length;
    show(n);
    btns[n].focus();
  });
  return { bar, show };
}

// ------------------------------------------------------------- deployment ---

const deployView = { tab: "gpo", steps: true };   // Group Policy first: the recommended way in a domain
try {
  deployView.tab = localStorage.getItem("sc-deploy-way") || "gpo";
  deployView.steps = localStorage.getItem("sc-gpo-steps") !== "closed";
} catch (e) { /* storage blocked */ }

async function pageDeploy(main) {
  let templates = [];
  try { await loadPrinters(); templates = (await api("GET", "/api/templates")).templates; }
  catch (e) { main.replaceChildren(h("div", { class: "note bad" }, e.message)); return; }
  // One way of deployment at a time. All panels stay in the page, so ticks survive a look at another tab.
  const panels = [["gpo", "gpo.title", gpoSection(state.printers), t("dep.recommended")],
    ["windows", "dep.tab_windows", deploySection("windows", state.printers, templates)],
    ["mac", "dep.mac", deploySection("mac", state.printers, templates)]];
  panels.forEach(([key, , el]) => { el.id = "dep-" + key; el.setAttribute("role", "tabpanel"); });
  const tabs = tabBar(panels.map(([key, label, , badge]) => [t(label), "dep-" + key, badge]), idx => {
    panels.forEach(([, , el], i) => { el.hidden = i !== idx; });
    deployView.tab = panels[idx][0];
    try { localStorage.setItem("sc-deploy-way", deployView.tab); } catch (e) { /* storage blocked */ }
  }, t("dep.title"));
  main.replaceChildren(pageHead(t("dep.title"), t("dep.sub")), tabs.bar, ...panels.map(x => x[2]));
  tabs.show(Math.max(0, panels.findIndex(x => x[0] === deployView.tab)));
}

/* Deployment by Group Policy: ADMX template and agent (download once), and what to enter in the GPO */
function gpoSection(printers) {
  const shared = printers.filter(p => p.shared && !p.is_class);
  const dl = h("button", { class: "btn primary" }, icon("download"), t("gpo.download"));
  dl.addEventListener("click", () => busy(dl, async () => {
    try {
      const r = await fetch("/api/gpo/package", { credentials: "same-origin", headers: { "X-Lang": state.lang } });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
      const name = (r.headers.get("content-disposition") || "").match(/filename="([^"]+)"/);
      const url = URL.createObjectURL(await r.blob());
      const a = h("a", { href: url, download: name ? name[1] : "spoolcenter-gpo.zip" });
      document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 2000);
    } catch (e) { toast(e.message, true); }
  }));
  const host = state.publicHost || location.hostname;
  const rows = shared.map(p => h("tr", {}, h("td", {}, h("code", {}, p.name)), h("td", {}, p.display),
    h("td", { class: "wide-only" }, p.location || ""),
    h("td", { class: "small" }, (p.groups || []).join(", ") || h("span", { class: "muted" }, t("gpo.all_computers")))));
  const steps = h("details", { class: "fold", open: deployView.steps },
    h("summary", {}, t("gpo.setup")),
    h("ol", { class: "small gpo-steps" },
      h("li", {}, t("gpo.step1")), h("li", {}, t("gpo.step2")),
      h("li", {}, t("gpo.step3", { host })), h("li", {}, t("gpo.step4"))));
  steps.addEventListener("toggle", () => {
    deployView.steps = steps.open;
    try { localStorage.setItem("sc-gpo-steps", steps.open ? "open" : "closed"); } catch (e) { /* storage blocked */ }
  });
  const q = h("input", { type: "search", class: "search", placeholder: t("dep.filter_ph"), "aria-label": t("dep.filter_ph"),
    spellcheck: "false", autocomplete: "off" });
  const none = h("p", { class: "muted small pad-x" }, t("dep.none_shown"));
  const filter = () => {
    const words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
    let n = 0;
    shared.forEach((p, i) => { const show = printerMatches(p, words); rows[i].hidden = !show; if (show) n++; });
    none.hidden = n > 0;
  };
  q.addEventListener("input", filter);
  filter();
  const table = shared.length ? h("div", { class: "card" },
    h("div", { class: "listtools" }, h("strong", {}, t("gpo.queues")), q),
    h("div", { class: "picktable" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, t("gpo.col_queue")), h("th", {}, t("gpo.col_display")),
        h("th", { class: "wide-only" }, t("pr.location")), h("th", {}, t("gpo.col_groups")))),
      h("tbody", {}, rows)), none),
    h("p", { class: "small muted pad-x" }, t("gpo.queues_text"))) : h("div", { class: "card pad muted small" }, t("gpo.none_shared"));
  return h("section", { class: "deploy-section" },
    h("p", { class: "muted small section-sub" }, t("gpo.text"), " ",
      h("a", { href: "#help", onclick: e => { e.preventDefault(); openHelp("gpo"); } }, t("gpo.manual"))),
    h("div", { class: "stack" },
      h("div", { class: "card pad" }, h("div", { class: "row" }, dl, h("span", { class: "small muted" }, t("gpo.once"))), steps),
      table));
}

/* One deployment section: Windows (PowerShell) or Mac (shell script). Same controls on both, the
   templates are shared; no printer is ticked at first. One line per printer, options folded away, the
   script appears below. */
function deploySection(kind, printers, templates) {
  const isWin = kind === "windows";
  const checks = {};
  const def = h("select", {});
  const chosen = () => printers.filter(p => checks[p.name].checked).map(p => p.name);
  function updDefault() {
    const cur = def.value;
    def.replaceChildren(h("option", { value: "" }, t("dep.default_none")),
      ...printers.filter(p => checks[p.name].checked).map(p => h("option", { value: p.name }, p.display)));
    if ([...def.options].some(o => o.value === cur)) def.value = cur;
  }
  const rows = {};
  const uid = "dp-" + kind + "-";
  const body = h("tbody", {}, printers.map((p, i) => {
    const c = h("input", { type: "checkbox", value: p.name, id: uid + i });
    checks[p.name] = c;
    c.addEventListener("change", () => { updDefault(); filter(); });
    const tr = h("tr", {}, h("td", { class: "tick" }, c),
      h("td", {}, h("label", { for: uid + i }, p.display), p.shared ? null : h("span", { class: "pill warn" }, t("dep.not_shared"))),
      h("td", {}, h("code", {}, p.name)), h("td", { class: "wide-only" }, p.location || ""),
      h("td", { class: "small" }, (p.groups || []).join(", ")));
    tr.addEventListener("click", e => { if (!e.target.closest("input, label")) c.click(); });
    rows[p.name] = tr;
    return tr;
  }));
  // Filter, show only the ticked ones, tick or untick all shown at once with the box in the table head
  const q = h("input", { type: "search", class: "search", placeholder: t("dep.filter_ph"), "aria-label": t("dep.filter_ph"),
    spellcheck: "false", autocomplete: "off" });
  const onlyTicked = sw(false, () => filter(), t("dep.only_ticked"));
  const ticked = h("span", { class: "small muted", "aria-live": "polite" });
  const none = h("p", { class: "muted small pad-x" }, t("dep.none_shown"));
  const shownNames = () => printers.filter(p => !rows[p.name].hidden).map(p => p.name);
  const all = h("input", { type: "checkbox", "aria-label": t("dep.tick_shown"), title: t("dep.tick_shown") });
  all.addEventListener("change", () => {
    const on = all.checked;
    for (const n of shownNames()) checks[n].checked = on;
    updDefault(); filter();
  });
  function filter() {
    const words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
    for (const p of printers) rows[p.name].hidden = !(printerMatches(p, words) && (!onlyTicked.input.checked || checks[p.name].checked));
    const shown = shownNames(), on = shown.filter(n => checks[n].checked).length;
    all.checked = on > 0 && on === shown.length;
    all.indeterminate = on > 0 && on < shown.length;
    all.disabled = !shown.length;
    none.hidden = shown.length > 0;
    ticked.textContent = t("dep.n_ticked", { n: chosen().length });
  }
  q.addEventListener("input", filter);
  const picker = [h("div", { class: "listtools" }, q, onlyTicked.el, ticked),
    h("div", { class: "picktable" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", { class: "tick" }, all), h("th", {}, t("dep.printers")), h("th", {}, t("pr.queue")),
        h("th", { class: "wide-only" }, t("pr.location")), h("th", {}, t("pr.groups")))), body), none)];
  const groupsNote = printers.some(p => p.groups && p.groups.length)
    ? h("p", { class: "small muted pad-x" }, t("dep.groups_note"), " ",
      h("a", { href: "#help", onclick: e => { e.preventDefault(); openHelp("groups"); } }, t("dep.groups_manual"))) : null;
  updDefault();
  filter();
  const title = h("input", { type: "text", value: state.lang === "de" ? "Drucker" : "Printers", maxlength: "60" });
  const remove = sw(false, null, t("dep.remove"));
  const only = state.encryptedOnly;   // "only encrypted" in the settings: nothing to choose here
  const tls = sw(only, null, t("dep.tls"), only);
  const outside = sw(false, null, t("dep.outside_all"));
  const tplSel = select([["", t("dep.load")]].concat(templates.map(x => [String(x.id), x.name])), "");
  const out = h("div", { class: "dep-out" });

  tplSel.addEventListener("change", () => {
    const tp = templates.find(x => String(x.id) === tplSel.value);
    if (!tp) return;
    title.value = tp.name;
    for (const [n, c] of Object.entries(checks)) c.checked = (tp.printers || []).includes(n);
    updDefault();
    filter();
    def.value = tp.default || "";
    remove.input.checked = !!tp.remove_unlisted;
    tls.input.checked = only || !!tp.tls;
    outside.input.checked = !!tp.outside_all;
    const missing = (tp.printers || []).filter(n => !checks[n]);
    if (missing.length) toast(t("dep.missing", { list: missing.join(", ") }), true);
  });

  const gen = h("button", { class: "btn primary" }, t("dep.generate"));
  const saveTpl = h("button", { class: "btn" }, t("dep.save_tpl"));
  const delTpl = h("button", { class: "btn danger" }, t("dep.del_tpl"));
  gen.addEventListener("click", () => busy(gen, async () => {
    const name = title.value.trim() || "Printers";
    const body = { title: name, printers: chosen(), default: def.value, remove_unlisted: remove.input.checked, tls: tls.input.checked,
      outside_all: outside.input.checked };
    try {
      if (isWin) showScripts(out, await api("POST", "/api/script", body), name);
      else showMacScript(out, await api("POST", "/api/macscript", body), name);
      out.scrollIntoView({ block: "nearest" });
    } catch (e) { toast(e.message, true); }
  }));
  saveTpl.addEventListener("click", () => busy(saveTpl, async () => {
    const name = title.value.trim();
    if (!name) { toast(t("dep.need_name"), true); return; }
    const body = { name, printers: chosen(), default: def.value, remove_unlisted: remove.input.checked, tls: tls.input.checked,
      outside_all: outside.input.checked };
    const existing = templates.find(x => x.name.toLowerCase() === name.toLowerCase());
    if (existing && !await confirmBox(t("dep.tpl_overwrite_t"), t("dep.tpl_overwrite_q", { name: existing.name }), t("common.save"))) return;
    try {
      if (existing) await api("PUT", `/api/templates/${existing.id}`, body);
      else await api("POST", "/api/templates", body);
      toast(t(existing ? "dep.tpl_updated" : "dep.tpl_saved"));
      go("deploy");
    } catch (e) { toast(e.message, true); }
  }));
  delTpl.addEventListener("click", async () => {
    const tp = templates.find(x => String(x.id) === tplSel.value);
    if (!tp) { toast(t("dep.need_tpl"), true); return; }
    if (!await confirmBox(t("dep.del_tpl"), t("dep.del_tpl_q", { name: tp.name }), t("common.delete"), true)) return;
    try { await api("DELETE", `/api/templates/${tp.id}`); toast(t("msg.deleted")); go("deploy"); } catch (e) { toast(e.message, true); }
  });

  const hint = (el, text) => h("div", {}, el, h("small", { class: "muted" }, text));
  // Folded options: what is switched on stays visible in the summary, also after loading a template
  const optList = [[remove, "dep.remove", "dep.remove_hint"], [tls, "dep.tls", isWin ? "dep.tls_hint" : "dep.mac_tls_hint"]];
  if (groupsNote) optList.push([outside, "dep.outside_all", isWin ? "dep.outside_hint" : "dep.mac_outside_hint"]);
  const options = h("fieldset", {}, h("legend", {}, t("dep.options")),
    h("div", { class: "opts" }, optList.map(o => hint(o[0].el, t(o[2])))));
  const form = h("div", { class: "card" },
    printers.length ? [...picker, groupsNote] : h("p", { class: "muted pad-x" }, t("dep.none_yet")),
    h("div", { class: "dep-form" },
      h("div", { class: "dep-fields" },
        templates.length ? field(t("dep.template"), tplSel) : null,
        field(t("dep.name"), title, t("dep.name_hint")),
        field(t("dep.default"), def, t(isWin ? "dep.default_hint" : "dep.mac_default_hint"))),
      options,
      h("div", { class: "row" }, gen, saveTpl, templates.length ? delTpl : null)));
  return h("section", { class: "deploy-section" },
    h("p", { class: "muted small section-sub" }, t(isWin ? "dep.windows_text" : "dep.mac_text")),
    form, out);
}

function showMacScript(out, res, title) {
  const fname = `spoolcenter-${slug(title) || "printers"}.sh`;
  out.replaceChildren(h("div", { class: "card pad" },
    res.not_shared && res.not_shared.length ? h("div", { class: "note warn" }, t("dep.warn_unshared", { list: res.not_shared.join(", ") })) : null,
    res.raw_skipped && res.raw_skipped.length ? h("div", { class: "note warn" }, t("dep.warn_mac_raw", { list: res.raw_skipped.join(", ") })) : null,
    h("p", { class: "small muted", style: "margin-top:0" }, t("dep.mac_hint")),
    h("div", { class: "row", style: "margin-bottom:10px" },
      h("button", { class: "btn primary", onclick: () => download(fname, res.script, "text/x-shellscript;charset=utf-8") }, icon("download"), fname),
      h("button", { class: "btn", onclick: () => copy(res.script) }, icon("copy"), t("common.copy"))),
    h("pre", { class: "code" }, res.script)));
}

function showScripts(out, res, title) {
  const file = slug(title) || "printers";
  // Windows PowerShell 5.1 needs UTF-8 with BOM for non-ASCII characters, plus CRLF line endings
  const ps = text => "﻿" + text.replace(/\r?\n/g, "\r\n");
  const panelId = "pnl-" + Math.random().toString(36).slice(2, 10);
  const panel = h("div", { id: panelId, role: "tabpanel" });
  const items = [[t("dep.main"), `spoolcenter-${file}.ps1`, res.machine, t("dep.main_hint")]];
  if (res.user) items.push([t("dep.user"), `spoolcenter-${file}-default.ps1`, res.user, t("dep.user_hint")]);
  const tabs = tabBar(items.map(it => [it[0], panelId]), idx => {
    const [, fname, text, hint] = items[idx];
    panel.replaceChildren(
      h("p", { class: "small muted", style: "margin-top:0" }, hint),
      h("div", { class: "row", style: "margin-bottom:10px" },
        h("button", { class: "btn primary", onclick: () => download(fname, ps(text), "text/plain;charset=utf-8") }, icon("download"), fname),
        h("button", { class: "btn", onclick: () => copy(text) }, icon("copy"), t("common.copy"))),
      h("pre", { class: "code" }, text));
  });
  out.replaceChildren(h("div", { class: "card pad" },
    res.not_shared && res.not_shared.length ? h("div", { class: "note warn" }, t("dep.warn_unshared", { list: res.not_shared.join(", ") })) : null,
    tabs.bar, panel));
  tabs.show(0);
}

// --------------------------------------------------------------- settings ---

const settingsView = { tab: "general" };     // the tab stays the same when the page is drawn again after saving

async function pageSettings(main) {
  let s;
  try { s = await api("GET", "/api/settings"); }
  catch (e) { main.replaceChildren(h("div", { class: "note bad" }, e.message)); return; }

  const host = h("input", { type: "text", value: s.public_host, placeholder: s.detected_host ? t("set.host_auto", { host: s.detected_host }) : "" });
  const hide = sw(s.hide_job_names, null, t("set.hide"));
  const only = sw(s.encrypted_only, null, t("set.only"));
  const fixed = (s.file && s.file.settings) || [];     // set by the configuration file
  host.disabled = fixed.includes("public_host");
  hide.input.disabled = fixed.includes("hide_job_names");
  only.input.disabled = fixed.includes("encrypted_only");
  const save = h("button", { class: "btn primary", disabled: readOnly() }, t("common.save"));
  save.addEventListener("click", async () => {
    if (only.input.checked && !s.encrypted_only &&
      !await confirmBox(t("set.only_t"), t(s.own_certificate ? "set.only_q" : "set.only_q_self"), t("set.only_ok"))) return;
    await busy(save, async () => {
      try {
        await api("PUT", "/api/settings", { public_host: host.value.trim(), hide_job_names: hide.input.checked, encrypted_only: only.input.checked });
        s.encrypted_only = only.input.checked;
        toast(t("set.saved"));
      } catch (e) { toast(e.message, true); }
    });
  });
  const general = h("div", { class: "card pad" }, h("h2", { style: "margin-bottom:14px" }, t("set.general")),
    field(t("set.host"), host, t("set.host_hint")),
    h("div", { style: "margin-bottom:6px" }, hide.el),
    h("small", { class: "muted", style: "display:block;margin-bottom:16px" }, t("set.hide_hint")),
    h("div", { style: "margin-bottom:6px" }, only.el),
    h("small", { class: "muted", style: "display:block;margin-bottom:16px" }, t(s.encrypted_auto && !s.encrypted_only ? "set.only_auto" : "set.only_hint")),
    h("div", { class: "row end" }, save));

  let pwCard = null;
  if (s.source === "local" && !(s.file && s.file.sections.includes("admin"))) {
    const cur = h("input", { type: "password", autocomplete: "current-password" });
    const n1 = h("input", { type: "password", autocomplete: "new-password" });
    const n2 = h("input", { type: "password", autocomplete: "new-password" });
    const btn = h("button", { class: "btn primary" }, t("set.pw_btn"));
    btn.addEventListener("click", () => busy(btn, async () => {
      if (n1.value !== n2.value) { toast(t("set.pw_mismatch"), true); return; }
      try { await api("POST", "/api/password", { current: cur.value, new: n1.value }); toast(t("set.pw_ok")); cur.value = n1.value = n2.value = ""; }
      catch (e) { toast(e.message, true); }
    }));
    pwCard = h("div", { class: "card pad" }, h("h2", { style: "margin-bottom:14px" }, t("set.pw")),
      field(t("set.pw_cur"), cur), h("div", { class: "grid2" }, field(t("set.pw_new"), n1, t("setup.pw_hint")), field(t("set.pw_rep"), n2)),
      h("div", { class: "row end" }, btn));
  }

  const file = h("input", { type: "file", accept: "application/json,.json", class: "hidden" });
  const restoreBtn = h("button", { class: "btn", disabled: readOnly(), onclick: () => file.click() }, t("set.restore"));
  const backupBtn = h("button", { class: "btn" }, icon("download"), t("set.backup_dl"));
  const configBtn = h("button", { class: "btn" }, icon("download"), t("set.backup_file"));
  backupBtn.addEventListener("click", () => busy(backupBtn, async () => {
    try {
      const data = await api("GET", "/api/backup");
      const stamp = new Date().toISOString().slice(0, 16).replace(/[-:T]/g, "");
      download(`spoolcenter-${stamp}.json`, typeof data === "string" ? data : JSON.stringify(data, null, 2), "application/json");
    } catch (e) { toast(e.message, true); }
  }));
  file.addEventListener("change", async () => {
    const f = file.files[0];
    file.value = "";
    if (!f) return;
    let data;
    try { data = JSON.parse(await f.text()); } catch (e) { toast(t("set.restore_bad"), true); return; }
    if (!await confirmBox(t("set.restore_t"), t("set.restore_q"), t("set.restore_btn"))) return;
    try {
      const res = await busy(restoreBtn, () => api("POST", "/api/restore", data));
      dialog(t("set.result"), h("ul", {}, res.report.map(r => h("li", {}, h("strong", {}, r.name), ": ", r.message))),
        [h("button", { class: "btn primary", onclick: e => e.target.closest("dialog").close() }, t("common.ok"))]);
    } catch (e) { toast(e.message, true); }
  });
  const backup = h("div", { class: "card pad" }, h("h2", { style: "margin-bottom:8px" }, t("set.backup")),
    h("p", { class: "muted small", style: "margin-top:0" }, t("set.backup_text")),
    h("div", { class: "row" }, backupBtn, configBtn, restoreBtn, file),
    h("p", { class: "muted small", style: "margin:10px 0 0" }, t("set.backup_file_text"), " ",
      h("a", { href: "#help", onclick: e => { e.preventDefault(); openHelp("configfile"); } }, t("help.link_configfile"))),
    autoBackup(s));

  configBtn.addEventListener("click", () => busy(configBtn, async () => {
    try { download("spoolcenter.toml", await api("GET", "/api/backup/config-file"), "text/plain"); }
    catch (e) { toast(e.message, true); }
  }));

  const row = (k, v) => [h("dt", { class: "muted" }, k), h("dd", { style: "margin:0" }, v)];
  const info = h("div", { class: "card pad" }, h("h2", { style: "margin-bottom:10px" }, t("set.system")),
    h("dl", { class: "meta", style: "display:grid;grid-template-columns:auto 1fr;gap:6px 16px;font-size:14px;margin:0" },
      row(t("set.version"), h("div", {}, s.version, updateState())),
      row(t("set.cups_port"), String(s.cups_port)),
      row(t("set.web_port"), String(s.web_port)),
      row(t("set.supplies"), t("set.every", { n: Math.round(s.poll_interval / 60) })),
      row(t("set.ad"), s.ldap.enabled ? t("set.ad_on", { url: s.ldap.url, group: s.ldap.group }) : t("set.ad_off"))));

  const [clusterEl, adEl, oidcEl, tlsEl, tokensEl, privacyEl, snmpEl, mailEl] = await Promise.all([clusterCard(row), adCard(s.file),
    oidcCard(s.file), tlsCard(row, s.file), tokensCard(), privacyCard(), snmpCard(), mailCard()]);
  // One subject at a time, like Deployment. All panels stay in the page, so nothing typed gets lost.
  const panels = [["general", "set.general", [general, info]], ["signin", "set.tab_signin", [pwCard, oidcEl, tokensEl]],
    ["ad", "ad.title", [adEl]], ["tls", "tls.title", [tlsEl]], ["cluster", "cl.title", [clusterEl]],
    ["monitor", "mon.tab", [snmpEl, mailEl]], ["privacy", "prv.title", [privacyEl]], ["backup", "set.tab_backup", [backup, diagCard()]]]
    .map(([key, label, cards]) => [key, label, h("div", { class: "stack", id: "set-" + key, role: "tabpanel" }, cards)]);
  const tabs = tabBar(panels.map(([key, label]) => [t(label), "set-" + key]), idx => {
    panels.forEach(([, , el], i) => { el.hidden = i !== idx; });
    settingsView.tab = panels[idx][0];
  }, t("set.title"));
  main.replaceChildren(pageHead(t("set.title"), null), h("div", { class: "settings" }, fileCard(s.file), tabs.bar, ...panels.map(x => x[2])));
  tabs.show(Math.max(0, panels.findIndex(x => x[0] === settingsView.tab)));
}

/* Saves the configuration by itself; the switch works at once and shows whether the folder can be written */
function autoBackup(s) {
  const fixed = !!s.file && s.file.settings.includes("auto_backup");
  const state = h("div", { class: "small", role: "status", style: "margin-top:6px" });
  const box = sw(s.auto_backup.enabled, null, t("bak.auto"));
  const show = b => {
    box.input.checked = b.enabled;
    state.replaceChildren(...[
      b.enabled && b.error ? h("div", { class: "note bad" }, t("bak.failed", { error: b.error })) : null,
      b.enabled && !b.error ? h("span", { class: "muted" }, b.saved ? t("bak.saved", { time: fmtTime(b.saved) }) : t("bak.soon")) : null].filter(Boolean));
  };
  box.input.disabled = fixed || readOnly();
  box.input.addEventListener("change", async () => {
    box.input.disabled = true;
    try { show(await api("PUT", "/api/backup/auto", { enabled: box.input.checked })); }
    catch (e) { toast(e.message, true); box.input.checked = !box.input.checked; }
    box.input.disabled = fixed || readOnly();
  });
  show(s.auto_backup);
  return h("div", { style: "margin-top:16px;padding-top:14px;border-top:1px solid var(--line)" }, box.el,
    h("small", { class: "muted", style: "display:block;margin-top:4px" }, t("bak.hint")), state);
}

// ---------------------------------------------------- SNMP and e-mail ---

const SNMP_AUTH = [["", "snmp.none"], ["sha1", "SHA-1"], ["sha256", "SHA-256"], ["sha512", "SHA-512"], ["md5", "MD5"]];
const SNMP_PRIV = [["", "snmp.none"], ["aes", "AES-128"], ["des", "DES"]];
function optionList(list) { return list.map(([v, l]) => [v, I18N.en[l] ? t(l) : l]); }

/* One SNMP v3 user; stored passwords are never shown, an empty field keeps them */
function snmpUserFields(u) {
  const secret = set => h("input", { type: "password", maxlength: "128", autocomplete: "new-password", placeholder: set ? t("snmp.kept") : "" });
  const user = h("input", { type: "text", value: u.user || "", maxlength: "32", autocomplete: "off", spellcheck: "false" });
  const auth = select(optionList(SNMP_AUTH), u.auth || ""), priv = select(optionList(SNMP_PRIV), u.priv || "");
  const authPw = secret(u.auth_password_set), privPw = secret(u.priv_password_set);
  const authField = field(t("snmp.auth_pw"), authPw), privField = field(t("snmp.priv_pw"), privPw);
  const privSel = field(t("snmp.priv"), priv);
  const show = () => {
    if (!auth.value) priv.value = "";
    authField.classList.toggle("hidden", !auth.value);
    privSel.classList.toggle("hidden", !auth.value);
    privField.classList.toggle("hidden", !priv.value);
  };
  auth.addEventListener("change", show); priv.addEventListener("change", show); show();
  return { el: h("div", { class: "dep-fields" }, field(t("snmp.user"), user), field(t("snmp.auth"), auth), authField, privSel, privField),
    value: () => ({ user: user.value.trim(), auth: auth.value, auth_password: authPw.value, priv: priv.value, priv_password: privPw.value }) };
}

/* In the edit dialog: a printer with an access of its own */
function snmpOwnFields(own) {
  const mode = select([["default", t("snmp.own_default")], ["community", t("snmp.own_community")], ["v3", t("snmp.own_v3")], ["off", t("snmp.own_off")]], own.mode);
  const community = h("input", { type: "text", value: own.community, maxlength: "64", autocomplete: "off", spellcheck: "false" });
  const user = snmpUserFields(own.user), com = field(t("snmp.community"), community);
  const show = () => { com.classList.toggle("hidden", mode.value !== "community"); user.el.classList.toggle("hidden", mode.value !== "v3"); };
  mode.addEventListener("change", show); show();
  const value = () => ({ mode: mode.value, community: mode.value === "community" ? community.value.trim() : "",
    user: mode.value === "v3" ? user.value() : {} });
  const start = JSON.stringify(value());
  return { el: h("fieldset", {}, h("legend", {}, "SNMP"), field(t("snmp.own"), mode, t("snmp.own_hint")), com, user.el),
    value, changed: () => JSON.stringify(value()) !== start };
}

async function snmpCard() {
  const card = h("div", { class: "card pad", id: "snmp" });
  const title = h("h2", { style: "margin-bottom:8px" }, t("snmp.title"));
  let d;
  try { d = await api("GET", "/api/snmp"); } catch (e) { card.append(title, h("div", { class: "note bad" }, e.message)); return card; }
  const list = h("textarea", { rows: "3", maxlength: "400", spellcheck: "false", autocomplete: "off" });
  list.value = d.communities.join("\n");
  const users = [], box = h("div", {});
  const add = h("button", { type: "button", class: "btn small", onclick: () => addUser({}, true) }, icon("plus"), t("snmp.add_user"));
  function addUser(u, focus) {
    const f = snmpUserFields(u);
    const entry = { f, el: h("fieldset", {}, h("legend", {}, t("snmp.v3_user")), f.el,
      h("button", { type: "button", class: "btn small danger", onclick: () => { users.splice(users.indexOf(entry), 1); entry.el.remove(); add.disabled = false; } }, t("snmp.del_user"))) };
    users.push(entry); box.append(entry.el);
    add.disabled = users.length >= d.max;
    if (focus) f.el.querySelector("input").focus();
  }
  d.users.forEach(u => addUser(u));
  const save = h("button", { class: "btn primary", disabled: readOnly() }, t("common.save"));
  save.addEventListener("click", () => busy(save, async () => {
    try {
      await api("PUT", "/api/snmp", { communities: list.value.split("\n").map(x => x.trim()).filter(Boolean), users: users.map(u => u.f.value()) });
      toast(t("set.saved")); go("settings");
    } catch (e) { toast(e.message, true); }
  }));
  const host = h("input", { type: "text", maxlength: "255", placeholder: "192.0.2.10", autocomplete: "off", spellcheck: "false", "aria-label": t("snmp.test_host") });
  const result = h("div", { "aria-live": "polite" });
  const test = h("button", { class: "btn" }, t("snmp.test"));
  test.addEventListener("click", () => busy(test, async () => {
    if (!host.value.trim()) return host.focus();
    try {
      const r = await api("POST", "/api/snmp/test", { host: host.value.trim() });
      const facts = [r.model || r.name, r.serial && t("pg.serial") + " " + r.serial, Number.isInteger(r.pages) && t("pg.total", { n: fmtNum(r.pages) }),
        r.supplies ? t("snmp.supplies", { n: r.supplies }) : "", r.printer ? "" : t("snmp.no_printer")].filter(Boolean);
      result.replaceChildren(h("div", { class: "note ok" }, t("snmp.answers") + " " + facts.join(" · ")));
    } catch (e) { result.replaceChildren(h("div", { class: "note bad" }, e.message)); }
  }));
  card.append(title, h("p", { class: "muted small", style: "margin-top:0" }, t("snmp.text"), " ",
      h("a", { href: "#help", onclick: e => { e.preventDefault(); openHelp("monitor"); } }, t("help.link_monitor"))),
    field(t("snmp.communities"), list, t("snmp.communities_hint", { n: d.max })),
    h("div", { class: "field" }, h("span", {}, t("snmp.v3"))), box, add,
    d.own.length ? h("p", { class: "small muted" }, t("snmp.own_list", { list: d.own.join(", ") })) : "",
    h("div", { class: "row end" }, save),
    h("div", { class: "field", style: "margin-top:16px" }, h("span", {}, t("snmp.test_title")), h("div", { class: "row", style: "flex-wrap:nowrap" }, host, test)), result);
  return card;
}

async function mailCard() {
  const card = h("div", { class: "card pad", id: "mail" });
  const title = h("h2", { style: "margin-bottom:8px" }, t("mail.title"));
  let d;
  try { d = await api("GET", "/api/mail"); } catch (e) { card.append(title, h("div", { class: "note bad" }, e.message)); return card; }
  const text = (value, extra) => h("input", { type: "text", value: value || "", maxlength: "255", autocomplete: "off", spellcheck: "false", ...extra });
  const host = text(d.host, { placeholder: "mail.firma.local" }), port = text(String(d.port), { inputmode: "numeric", maxlength: "5" });
  const security = select([["starttls", "STARTTLS"], ["tls", "TLS"], ["none", t("mail.sec_none")]], d.security);
  security.addEventListener("change", () => { if (["25", "465", "587"].includes(port.value.trim())) port.value = { starttls: "587", tls: "465", none: "25" }[security.value]; });
  const verify = sw(d.verify, null, t("mail.verify"));
  const user = text(d.username), pw = h("input", { type: "password", maxlength: "255", autocomplete: "new-password", placeholder: d.password_set ? t("snmp.kept") : "" });
  const sender = text(d.sender, { placeholder: "spoolcenter@firma.local" });
  const to = h("textarea", { rows: "2", maxlength: "2600", spellcheck: "false", placeholder: "ticket@firma.local" });
  to.value = d.recipients.join("\n");
  const lang = select([["de", "Deutsch"], ["en", "English"]], d.configured ? d.lang : state.lang);
  const report = select(["off", "daily", "weekly", "monthly"].map(x => [x, t("mail.rep_" + x)]), d.report);
  const days = Array.from({ length: 7 }, (_, i) => [String(i), new Date(2024, 0, 1 + i).toLocaleDateString(state.lang === "de" ? "de-DE" : "en-GB", { weekday: "long" })]);
  const weekday = select(days, String(d.weekday));
  const hour = select(Array.from({ length: 24 }, (_, i) => [String(i), String(i).padStart(2, "0") + ":00"]), String(d.hour));
  const dayField = field(t("mail.weekday"), weekday), hourField = field(t("mail.hour"), hour);
  const supplies = sw(d.supplies, null, t("mail.supplies")), faults = sw(d.faults, null, t("mail.faults"));
  const threshold = select([5, 10, 15, 20, 30].concat([5, 10, 15, 20, 30].includes(d.threshold) ? [] : [d.threshold]).map(n => [String(n), n + " %"]), String(d.threshold));
  const limit = field(t("mail.threshold"), threshold);
  const show = () => {
    dayField.classList.toggle("hidden", report.value !== "weekly"); hourField.classList.toggle("hidden", report.value === "off");
    limit.classList.toggle("hidden", !supplies.input.checked && report.value === "off"); verify.el.classList.toggle("hidden", security.value === "none");
  };
  [report, security, supplies.input].forEach(x => x.addEventListener("change", show)); show();
  const save = h("button", { class: "btn primary", disabled: readOnly() }, t("common.save"));
  const store = () => api("PUT", "/api/mail", { host: host.value.trim(), port: Number(port.value) || 0, security: security.value, verify: verify.input.checked,
    username: user.value.trim(), password: pw.value, sender: sender.value.trim(), recipients: to.value.split(/[\n,;]/).map(x => x.trim()).filter(Boolean),
    report: report.value, weekday: Number(weekday.value), hour: Number(hour.value), supplies: supplies.input.checked,
    threshold: Number(threshold.value), faults: faults.input.checked, lang: lang.value });
  save.addEventListener("click", () => busy(save, async () => {
    try { await store(); toast(t("set.saved")); go("settings"); } catch (e) { toast(e.message, true); }
  }));
  const test = h("button", { class: "btn", disabled: readOnly() }, t("mail.test"));
  test.addEventListener("click", () => busy(test, async () => {
    try { await store(); await api("POST", "/api/mail/test"); toast(t("mail.sent")); go("settings"); } catch (e) { toast(e.message, true); }
  }));
  const del = d.configured ? h("button", { class: "btn danger", disabled: readOnly(), onclick: async () => {
    if (!await confirmBox(t("mail.del"), t("mail.del_q"), t("mail.del"), true)) return;
    try { await api("DELETE", "/api/mail"); toast(t("msg.deleted")); go("settings"); } catch (e) { toast(e.message, true); }
  } }, t("mail.del")) : null;
  card.append(title, h("p", { class: "muted small", style: "margin-top:0" }, t("mail.text")),
    d.error ? h("div", { class: "note bad" }, t("mail.failed", { time: fmtTime(d.error_at) }) + " " + d.error) : "",
    h("h3", { class: "prv-section" }, t("mail.what")),
    h("div", { class: "dep-fields" }, field(t("mail.report"), report), dayField, hourField),
    h("div", { class: "opts" }, supplies.el, h("div", {}, faults.el, h("small", { class: "muted" }, t("mail.faults_hint")))),
    h("div", { class: "dep-fields", style: "margin-top:12px" }, limit, field(t("mail.lang"), lang)),
    field(t("mail.to"), to, t("mail.to_hint")),
    h("h3", { class: "prv-section" }, t("mail.server")),
    h("div", { class: "dep-fields" }, field(t("mail.host"), host), field(t("mail.security"), security), field(t("mail.port"), port),
      field(t("mail.sender"), sender), field(t("mail.user"), user, t("mail.user_hint")), field(t("mail.password"), pw)),
    verify.el,
    h("div", { class: "row end", style: "margin-top:14px" }, h("span", { class: "muted small grow" }, d.last_sent ? t("mail.last", { time: fmtTime(d.last_sent) }) : ""), del, test, save));
  return card;
}

/* The data protection sheet: filled in from the settings, completed by hand, printed for the data protection officer.
   What is typed but not saved yet stays when the page is drawn again (saving in another tab). */
const privacyDraft = new Map();
async function privacyCard() {
  const card = h("div", { class: "card pad", id: "privacy" });
  let d;
  const draw = data => {
    d = data;
    const areas = new Map();
    const row = f => {
      const area = h("textarea", { maxlength: "4000", rows: "2", disabled: readOnly() });
      const start = f.value || f.auto;
      area.value = privacyDraft.has(f.key) ? privacyDraft.get(f.key) : start;
      const flag = h("span", {});
      const extra = h("div", { class: "prv-extra" });
      const show = () => {
        area.rows = Math.max(1, Math.min(14, area.value.split("\n").reduce((n, l) => n + Math.max(1, Math.ceil(l.length / 95)), 0)));
        const text = area.value.trim(), own = !!f.auto && !!text && text !== f.auto;
        const [cls, label] = !text && !f.auto ? (f.needed ? ["warn", "prv.missing"] : [])
          : f.changed ? ["warn", "prv.changed"] : own ? ["info", "prv.own"] : f.auto ? ["ok", "prv.auto"] : [];
        flag.replaceChildren(...(label ? [h("span", { class: "pill " + cls }, t(label))] : []));
        extra.replaceChildren(...(own ? [
          f.changed ? h("div", { class: "prv-now" }, h("strong", {}, t("prv.now")), h("div", {}, f.auto)) : null,
          readOnly() ? null : h("button", { type: "button", class: "btn small", onclick: () => { area.value = f.auto; touched(); area.focus(); } }, t("prv.reset")),
        ].filter(Boolean) : []));
      };
      const touched = () => {
        if (area.value === start) privacyDraft.delete(f.key); else privacyDraft.set(f.key, area.value);
        show();
      };
      area.addEventListener("input", touched);
      areas.set(f.key, area);
      const id = "prv-" + f.key;
      area.id = id;
      if (f.hint) area.setAttribute("aria-describedby", id + "-hint");
      show();
      return h("div", { class: "field" }, h("div", { class: "prv-label" }, h("label", { for: id }, f.label), flag), area,
        f.hint ? h("small", { id: id + "-hint" }, f.hint) : null, extra);
    };
    const save = h("button", { class: "btn", disabled: readOnly() }, t("common.save"));
    const print = h("button", { class: "btn primary" }, icon("printer"), t("prv.print"));
    // only own texts are stored; what equals the automatic text keeps following the settings
    const store = async () => {
      const values = {}, seen = {};
      for (const f of d.fields) {
        const text = areas.get(f.key).value.trim();
        if (text && text !== f.auto) values[f.key] = text;
        if (f.digest) seen[f.key] = f.digest;
      }
      const res = await api("PUT", "/api/privacy", { values, seen });
      privacyDraft.clear();
      draw(res);
    };
    save.addEventListener("click", () => busy(save, async () => {
      try { await store(); toast(t("set.saved")); } catch (e) { toast(e.message, true); }
    }));
    print.addEventListener("click", () => busy(print, async () => {
      try { if (!readOnly()) await store(); } catch (e) { toast(e.message, true); return; }
      printPrivacy(d);
    }));
    card.replaceChildren(h("h2", { style: "margin-bottom:8px" }, t("prv.title")),
      h("p", { class: "muted small", style: "margin-top:0" }, t("prv.text"), " ",
        h("a", { href: "#help", onclick: e => { e.preventDefault(); openHelp("privacy"); } }, t("help.link_privacy"))),
      d.notices.length ? h("div", { class: "note info", style: "margin-bottom:14px" }, h("strong", {}, t("prv.notices")),
        h("ul", { style: "margin:6px 0 0;padding-left:20px" }, d.notices.map(n => h("li", {}, n)))) : "",
      ...d.sections.map(s => h("section", {}, h("h3", { class: "prv-section" }, s.title), d.fields.filter(f => f.section === s.key).map(row))),
      h("div", { class: "row end" }, h("span", { class: "muted small grow" }, d.updated ? t("prv.saved", { time: fmtTime(d.updated) }) : t("prv.never")), save, print));
  };
  try { draw(await api("GET", "/api/privacy")); }
  catch (e) { card.replaceChildren(h("h2", { style: "margin-bottom:8px" }, t("prv.title")), h("div", { class: "note bad" }, e.message)); }
  return card;
}

/* The sheet on paper (or as a PDF through the browser's print dialog); empty entries get lines to write on */
function printPrivacy(d) {
  document.querySelectorAll(".prv-sheet").forEach(x => x.remove());
  const date = new Date().toLocaleDateString(state.lang === "de" ? "de-DE" : "en-GB", { day: "2-digit", month: "2-digit", year: "numeric" });
  const sheet = h("article", { class: "prv-sheet" },
    h("header", {}, h("h1", {}, t("prv.sheet")), h("p", {}, t("prv.sheet_sub", { date, v: d.version }))),
    d.sections.map((s, i) => h("section", {}, h("h2", {}, `${i + 1}. ${s.title}`),
      h("dl", {}, d.fields.filter(f => f.section === s.key).map(f => {
        const text = f.value || f.auto;
        return h("div", {}, h("dt", {}, f.label), h("dd", { class: text ? "" : "blank" }, text,
          f.key === "legal" && !f.value ? h("em", {}, t("prv.suggestion")) : null));
      })))),
    h("footer", {}, h("div", {}, t("prv.sign_controller")), h("div", {}, t("prv.sign_dpo"))));
  document.body.append(sheet);
  document.body.classList.add("prv-printing");
  const title = document.title;
  document.title = t("prv.file") + "-" + new Date().toISOString().slice(0, 10);     // the suggested name of a PDF
  const done = () => { sheet.remove(); document.body.classList.remove("prv-printing"); document.title = title; };
  // Not on "afterprint": iPhones report that before the page has been put on paper
  setTimeout(() => ["pointerdown", "keydown"].forEach(ev => document.addEventListener(ev, done, { once: true, capture: true })), 500);
  window.print();
}

/* Next to the version: is there a newer one, when was that checked, and a button to look right now */
function updateState() {
  const u = (state.info || {}).update;
  if (!u || !u.possible) return null;
  const text = u.latest
    ? h("a", { href: u.url, target: "_blank", rel: "noopener noreferrer" }, t(u.security ? "upd.security" : "upd.new", { v: u.latest }))
    : u.checked ? t("upd.current") : t("upd.never");
  const btn = h("button", { class: "btn small", type: "button" }, t("upd.check"));
  btn.addEventListener("click", async () => {
    try { state.info.update = await busy(btn, () => api("POST", "/api/update/check")); }
    catch (e) { toast(e.message, true); return; }
    document.querySelectorAll(".foot-info").forEach(el => el.replaceWith(footer()));
    go("settings");
  });
  return h("div", { class: "small", style: "margin-top:4px" }, text,
    u.checked ? h("span", { class: "muted" }, " · " + t("upd.checked", { time: fmtTime(u.checked) })) : null,
    h("div", { style: "margin-top:6px" }, btn));
}

/* The configuration file: what it sets, and what is wrong with it */
function fileCard(f) {
  if (!f) return null;
  return h("div", { class: "card pad" }, h("h2", { style: "margin-bottom:6px" }, t("file.title")),
    h("p", { class: "muted small", style: "margin:0" }, t("file.text"), " ",
      h("a", { href: "#help", onclick: e => { e.preventDefault(); openHelp("configfile"); } }, t("help.link_configfile"))),
    f.applied ? h("p", { class: "small", style: "margin:10px 0 0" }, t("file.applied", { time: fmtTime(f.applied), n: f.printers })) : null,
    f.errors.length ? h("div", { class: "note bad", style: "margin-top:10px" }, h("strong", {}, t("file.errors")),
      h("ul", { style: "margin:6px 0 0;padding-left:20px" }, f.errors.map(e => h("li", {}, e)))) : null);
}

const fromFile = (f, section) => !!(f && f.sections.includes(section));
const fileNote = () => h("div", { class: "note info", style: "margin-bottom:12px" }, t("file.section"));

/* Sign-in with OpenID Connect */
async function oidcCard(file) {
  let c;
  try { c = await api("GET", "/api/oidc"); } catch (e) { return h("div", { class: "card pad note bad" }, e.message); }
  const managed = fromFile(file, "oidc"), ro = managed;
  const text = (value, ph) => h("input", { type: "text", value: value || "", placeholder: ph || "", disabled: ro, spellcheck: "false", autocomplete: "off" });
  const issuer = text(c.issuer, "https://auth.firma.local"), client = text(c.client_id, "spoolcenter");
  const secret = h("input", { type: "password", placeholder: c.client_secret_set ? t("ad.pw_stored") : "", disabled: ro, autocomplete: "new-password" });
  const group = text(c.admin_group, "druck-admins"), label = text(c.label, "Authelia");
  const claim = text(c.groups_claim), userClaim = text(c.username_claim), scopes = text(c.scopes);
  let ca = null;
  const caFile = h("input", { type: "file", accept: ".pem,.crt,.cer", class: "hidden" });
  const caNote = h("small", { class: "muted" }, t(c.ca ? "ad.ca_stored" : "oidc.ca_none"));
  const caBtn = h("button", { class: "btn small", type: "button", disabled: ro, onclick: () => caFile.click() }, t(c.ca ? "ad.ca_replace" : "ad.ca_upload"));
  caFile.addEventListener("change", async () => {
    const f = caFile.files[0]; caFile.value = "";
    if (!f) return;
    ca = await f.text(); caNote.textContent = t("oidc.ca_chosen", { name: f.name });
  });
  const save = h("button", { class: "btn primary", disabled: ro }, t("oidc.save"));
  save.addEventListener("click", () => busy(save, async () => {
    try {
      await api("PUT", "/api/oidc", { issuer: issuer.value.trim(), client_id: client.value.trim(), client_secret: secret.value ? secret.value : null,
        admin_group: group.value.trim(), label: label.value.trim(), groups_claim: claim.value.trim(), username_claim: userClaim.value.trim(),
        scopes: scopes.value.trim(), ca_pem: ca });
      toast(t("oidc.saved")); go("settings");
    } catch (e) { toast(e.message, true); }
  }));
  const del = h("button", { class: "btn danger", disabled: ro || !c.enabled }, t("oidc.off"));
  del.addEventListener("click", async () => {
    if (!await confirmBox(t("oidc.off"), t("oidc.off_q"), t("oidc.off"), true)) return;
    try { await api("DELETE", "/api/oidc"); toast(t("common.done")); go("settings"); } catch (e) { toast(e.message, true); }
  });
  return h("div", { class: "card pad", id: "oidc" },
    h("div", {}, h("h2", { style: "display:inline" }, t("oidc.title")), " ",
      h("span", { class: "pill " + (c.enabled ? "ok" : "plain") }, t(c.enabled ? "oidc.on" : "oidc.is_off"))),
    h("p", { class: "muted small" }, t("oidc.text"), " ",
      h("a", { href: "#help", onclick: e => { e.preventDefault(); openHelp("oidc"); } }, t("help.link_oidc"))),
    managed ? fileNote() : null,
    field(t("oidc.redirect"), h("div", { class: "copyline" }, h("code", {}, c.redirect_uri),
      h("button", { class: "btn icon small", type: "button", "aria-label": t("oidc.redirect_copy"), onclick: () => copy(c.redirect_uri) }, icon("copy"))), t("oidc.redirect_hint")),
    field(t("oidc.issuer"), issuer, t("oidc.issuer_hint")),
    h("div", { class: "grid2" }, field(t("oidc.client"), client), field(t("oidc.secret"), secret, t("oidc.secret_hint"))),
    h("div", { class: "grid2" }, field(t("oidc.group"), group, t("oidc.group_hint")), field(t("oidc.label"), label, t("oidc.label_hint"))),
    h("div", { class: "row", style: "gap:10px;align-items:center;margin:6px 0 14px" }, caBtn, caNote, caFile),
    h("fieldset", {}, h("legend", {}, t("oidc.more")),
      h("div", { class: "grid2" }, field(t("oidc.claim"), claim), field(t("oidc.user_claim"), userClaim)),
      field(t("oidc.scopes"), scopes)),
    h("div", { class: "row" }, save, del));
}

/* API tokens for other programs */
async function tokensCard() {
  let list;
  try { list = (await api("GET", "/api/tokens")).tokens; } catch (e) { return h("div", { class: "card pad note bad" }, e.message); }
  const now = Date.now() / 1000;
  const rows = list.map(k => h("tr", {}, h("td", {}, k.name),
    h("td", {}, h("span", { class: "pill " + (k.scope === "admin" ? "warn" : "plain") }, t("tok." + k.scope))),
    h("td", {}, k.expires ? (k.expires < now ? h("span", { class: "pill bad" }, t("tok.expired")) : fmtTime(k.expires)) : t("tok.never")),
    h("td", {}, k.last_used ? fmtTime(k.last_used) : t("tok.unused")),
    h("td", {}, k.from_file ? h("small", { class: "muted" }, t("tok.file")) :
      h("button", { class: "btn small danger", onclick: async () => {
        if (!await confirmBox(t("tok.del"), t("tok.del_q", { name: k.name }), t("tok.del"), true)) return;
        try { await api("DELETE", "/api/tokens/" + k.id); toast(t("msg.deleted")); go("settings"); } catch (e) { toast(e.message, true); }
      } }, t("tok.del")))));
  const create = () => {
    const name = h("input", { type: "text", maxlength: "40", placeholder: "havora", autocomplete: "off", spellcheck: "false" });
    const scope = select([["read", t("tok.read_long")], ["admin", t("tok.admin_long")]], "read");
    const days = select([["90", t("tok.days", { n: 90 })], ["365", t("tok.days", { n: 365 })], ["0", t("tok.never")]], "365");
    const ok = h("button", { class: "btn primary" }, t("tok.create"));
    const d = dialog(t("tok.new"), [field(t("tok.name"), name, t("tok.name_hint")), field(t("tok.scope"), scope), field(t("tok.expires"), days)],
      [h("button", { class: "btn", onclick: () => d.close() }, t("common.cancel")), ok]);
    ok.addEventListener("click", () => busy(ok, async () => {
      let r;
      try { r = await api("POST", "/api/tokens", { name: name.value.trim(), scope: scope.value, days: Number(days.value) }); }
      catch (e) { fieldError(name, e.message); return; }
      d.close();
      const shown = dialog(t("tok.created"), [h("p", { style: "margin-top:0" }, t("tok.once")),
        h("div", { class: "copyline" }, h("code", { style: "word-break:break-all;white-space:normal" }, r.token),
          h("button", { class: "btn icon small", "aria-label": t("tok.copy"), onclick: () => copy(r.token) }, icon("copy"))),
        h("p", { class: "small muted" }, "Authorization: Bearer …")],
        [h("button", { class: "btn primary", onclick: () => shown.close() }, t("common.ok"))]);
      shown.addEventListener("close", () => go("settings"));
    }));
  };
  return h("div", { class: "card pad", id: "tokens" },
    h("h2", { style: "margin-bottom:8px" }, t("tok.title")),
    h("p", { class: "muted small" }, t("tok.text"), " ",
      h("a", { href: "#help", onclick: e => { e.preventDefault(); openHelp("api"); } }, t("help.link_api"))),
    rows.length ? h("div", { class: "tablewrap", style: "margin-bottom:12px" }, h("table", {}, h("thead", {}, h("tr", {},
      ["tok.name", "tok.scope", "tok.expires", "tok.used"].map(k => h("th", {}, t(k))), h("th", {}, ""))), h("tbody", {}, rows))) : null,
    h("div", { class: "row" }, h("button", { class: "btn", onclick: create }, icon("plus"), t("tok.new"))));
}

/* Active Directory: connection (web interface or .env), service account, OUs with printer groups */
/* What the domain controllers presented: the certificate to trust with both fingerprints (Windows shows
   SHA-1 as "Thumbprint"), the servers it was checked against, and warnings. Resolves true on "Trust". */
function caConfirm(r) {
  return new Promise(resolve => {
    let ok = false;
    const line = (label, value, mono) => h("div", { class: "kv" }, h("span", { class: "muted small" }, label),
      h(mono ? "code" : "span", { class: mono ? "fp" : "" }, value));
    const certs = r.certs.map(c => h("div", { class: "card pad", style: "margin:8px 0" },
      line(t("ad.ca_subject"), c.subject), line(t("ad.ca_issuer"), c.issuer), line(t("ad.ca_until"), c.expires ? new Date(c.expires * 1000).toLocaleDateString(state.lang === "de" ? "de-DE" : "en-GB", { day: "numeric", month: "long", year: "numeric" }) : c.not_after),
      line("SHA-256", c.sha256, true), line(t("ad.ca_sha1"), c.sha1, true)));
    const warns = [];
    for (const s of r.servers) if (!s.name_ok) warns.push(h("div", { class: "note warn" }, t("ad.ca_name_bad", { host: s.host })));
    if (r.unreachable.length) warns.push(h("div", { class: "note warn" }, t("ad.ca_unreachable", { hosts: r.unreachable.join(", ") })));
    const body = [
      h("p", { style: "margin-top:0" }, t(r.kind === "root" ? "ad.ca_kind_root" : "ad.ca_kind_server")),
      ...certs,
      h("p", { class: "small muted" }, t("ad.ca_checked", { hosts: r.servers.map(s => s.host).join(", ") })),
      ...warns,
      h("div", { class: "note info" }, t("ad.ca_compare"))];
    const btnOk = h("button", { class: "btn primary", onclick: () => { ok = true; d.close(); } }, t("ad.ca_trust"));
    const d = dialog(t("ad.ca_fetch_title"), body, [h("button", { class: "btn", onclick: () => d.close() }, t("common.cancel")), btnOk]);
    d.addEventListener("close", () => resolve(ok));
  });
}

async function adCard(file) {
  let ad;
  try { ad = await api("GET", "/api/ad"); } catch (e) { return h("div", { class: "card pad note bad" }, e.message); }
  const card = h("div", { class: "card pad" });
  const fromEnv = ad.source === "env";
  const ro = readOnly() || fromEnv || fromFile(file, "active_directory");
  const hosts = h("input", { type: "text", value: (ad.hosts || []).join(", "), placeholder: "dc1.firma.local, dc2.firma.local", disabled: ro, spellcheck: "false" });
  const mode = select([["ldaps", t("ad.mode_ldaps")], ["starttls", t("ad.mode_starttls")], ["kerberos", t("ad.mode_kerberos")]], ad.mode || "ldaps");
  mode.disabled = ro;
  const domain = h("input", { type: "text", value: ad.domain || "", placeholder: "firma.local", disabled: ro, spellcheck: "false" });
  const base = h("input", { type: "text", value: ad.base_dn || "", placeholder: "DC=firma,DC=local", disabled: ro, spellcheck: "false" });
  domain.addEventListener("input", () => { base.placeholder = domain.value.trim() ? domain.value.trim().split(".").filter(Boolean).map(p => "DC=" + p).join(",") : "DC=firma,DC=local"; });
  const verify = sw(ad.verify !== false, null, t("ad.verify"), ro);
  const user = h("input", { type: "text", value: ad.bind_user || "", placeholder: "svc-spoolcenter", disabled: ro, autocomplete: "off", spellcheck: "false" });
  const pw = h("input", { type: "password", placeholder: ad.bind_password_set ? t("ad.pw_stored") : "", disabled: ro, autocomplete: "new-password" });
  const group = h("input", { type: "text", value: ad.admin_group || "", placeholder: "Druck-Admins", disabled: ro, spellcheck: "false" });
  const caFile = h("input", { type: "file", accept: ".pem,.crt,.cer", class: "hidden" });
  const caBtn = h("button", { class: "btn small", disabled: ro, onclick: () => caFile.click() }, t(ad.ca ? "ad.ca_replace" : "ad.ca_upload"));
  const caNote = h("small", { class: "muted" }, ad.ca ? t("ad.ca_stored") : t("ad.ca_none"));
  // Fetch the certificate from the domain controllers in the form: shown for comparison, stored only
  // after confirming. The form stays as it is, so unsaved addresses are not lost.
  const caFetch = h("button", { class: "btn small", disabled: ro }, t("ad.ca_fetch"));
  caFetch.addEventListener("click", () => busy(caFetch, async () => {
    let r;
    try { r = await api("POST", "/api/ad/ca/fetch", { hosts: hosts.value, mode: mode.value }); } catch (e) { toast(e.message, true); return; }
    if (await caConfirm(r)) {
      try {
        await api("POST", "/api/ad/ca", { pem: r.pem });
        caNote.textContent = t("ad.ca_stored"); caBtn.textContent = t("ad.ca_replace");
        toast(t("ad.ca_saved"));
      } catch (e) { toast(e.message, true); }
    }
  }));
  caFile.addEventListener("change", async () => {
    const f = caFile.files[0]; caFile.value = "";
    if (!f) return;
    try { await api("POST", "/api/ad/ca", { pem: await f.text() }); toast(t("ad.ca_saved")); go("settings"); } catch (e) { toast(e.message, true); }
  });
  const showTls = () => { const k = mode.value === "kerberos"; verify.el.style.display = k ? "none" : ""; caRow.style.display = k ? "none" : ""; };
  const caRow = h("div", { class: "row", style: "gap:10px;align-items:center;margin:6px 0 14px" }, caFetch, caBtn, caNote, caFile);
  mode.addEventListener("change", showTls);
  const result = h("div", {});
  const save = h("button", { class: "btn primary", disabled: ro }, t("common.save"));
  const testBtn = h("button", { class: "btn", disabled: !ad.usable }, t("ad.test"));
  const del = h("button", { class: "btn danger", disabled: ro || !ad.source }, t("ad.remove"));
  save.addEventListener("click", () => busy(save, async () => {
    const body = { hosts: hosts.value, mode: mode.value, domain: domain.value.trim(), base_dn: base.value.trim(), verify: verify.input.checked,
      admin_group: group.value.trim(), bind_user: user.value.trim(), bind_password: pw.value ? pw.value : null };
    try { await api("PUT", "/api/ad", body); toast(t("ad.saved")); go("settings"); } catch (e) { toast(e.message, true); }
  }));
  testBtn.addEventListener("click", () => busy(testBtn, async () => {
    try {
      const r = await api("POST", "/api/ad/test");
      result.replaceChildren(h("div", { class: "note " + (r.ok ? "ok" : "warn") },
        r.ok ? t("ad.test_ok") : (!r.base ? t("ad.test_no_base") : t("ad.test_no_group"))));
    } catch (e) { result.replaceChildren(h("div", { class: "note bad" }, e.message)); }
  }));
  del.addEventListener("click", async () => {
    if (!await confirmBox(t("ad.remove"), t("ad.remove_q"), t("ad.remove"), true)) return;
    try { await api("DELETE", "/api/ad"); toast(t("msg.deleted")); go("settings"); } catch (e) { toast(e.message, true); }
  });

  // OUs with the printer groups: none chosen = the whole domain
  const ous = [...(ad.group_ous || [])];
  const ouList = h("div", { class: "chips", style: "display:flex;flex-wrap:wrap;gap:6px;margin:6px 0 10px" });
  const drawOus = () => ouList.replaceChildren(...(ous.length ? ous.map(dn => h("span", { class: "pill info", title: dn }, dn.split(",")[0].replace(/^(OU|CN)=/i, ""))) :
    [h("small", { class: "muted" }, t("ad.ous_none"))]));
  drawOus();
  const ouBtn = h("button", { class: "btn", disabled: readOnly() || !ad.directory, onclick: () => ouDialog(ous, ad.base_dn) }, t("ad.ous_pick"));

  card.append(...[h("h2", { style: "margin-bottom:6px" }, t("ad.title")),
    h("p", { class: "muted small", style: "margin-top:0" }, t("ad.text"), " ",
      h("a", { href: "#help", onclick: e => { e.preventDefault(); openHelp("ad"); } }, t("ad.manual"))),
    fromEnv ? h("div", { class: "note info" }, t("ad.from_env")) : null,
    fromFile(file, "active_directory") ? fileNote() : null,
    field(t("ad.hosts"), hosts, t("ad.hosts_hint")),
    h("div", { class: "grid2" }, field(t("ad.mode"), mode, t("ad.mode_hint")), field(t("ad.domain"), domain)),
    field(t("ad.base"), base, t("ad.base_hint")),
    verify.el, caRow,
    h("div", { class: "grid2" }, field(t("ad.user"), user, t("ad.user_hint")), field(t("ad.pw"), pw)),
    field(t("ad.group"), group, t("ad.group_hint")),
    h("div", { class: "row" }, save, testBtn, del), result,
    h("h3", { style: "margin:22px 0 4px;font-size:15px" }, t("ad.ous")),
    h("p", { class: "muted small", style: "margin:0" }, t("ad.ous_text")), ouList, ouBtn].filter(Boolean));
  showTls();
  return card;
}

/* Choosing OUs: a tree that loads each level when it is opened; ticked OUs are searched (with all below). */
function ouDialog(current, baseDn) {
  const chosen = new Set(current.map(x => x.toLowerCase()));
  const original = new Map(current.map(x => [x.toLowerCase(), x]));
  const node = (dn, name, desc) => {
    const box = h("input", { type: "checkbox", value: dn });
    box.checked = chosen.has(dn.toLowerCase());
    box.addEventListener("change", () => { box.checked ? (chosen.add(dn.toLowerCase()), original.set(dn.toLowerCase(), dn)) : chosen.delete(dn.toLowerCase()); });
    const kids = h("div", { class: "ou-kids" });
    let loaded = false;
    const toggle = h("button", { class: "btn icon small ou-toggle", "aria-expanded": "false", "aria-label": t("ad.ous_open") }, "▸");
    toggle.addEventListener("click", async () => {
      const open = toggle.getAttribute("aria-expanded") !== "true";
      toggle.setAttribute("aria-expanded", String(open)); toggle.textContent = open ? "▾" : "▸";
      kids.style.display = open ? "" : "none";
      if (open && !loaded) {
        loaded = true;
        kids.replaceChildren(h("small", { class: "muted" }, t("common.loading")));
        try {
          const r = await api("GET", "/api/ad/ous?parent=" + encodeURIComponent(dn));
          kids.replaceChildren(...(r.ous.length ? r.ous.map(o => node(o.dn, o.name, o.description)) : [h("small", { class: "muted" }, t("ad.ous_empty"))]));
        } catch (e) { kids.replaceChildren(h("small", { class: "bad" }, e.message)); loaded = false; }
      }
    });
    kids.style.display = "none";
    return h("div", { class: "ou-node" }, h("div", { class: "ou-line" }, toggle,
      h("label", {}, box, h("span", {}, name), desc ? h("small", { class: "muted" }, " – " + desc) : null)), kids);
  };
  const tree = h("div", { class: "ou-tree" }, node(baseDn, baseDn, ""));
  const save = h("button", { class: "btn primary" }, t("common.save"));
  const d = dialog(t("ad.ous_pick"), [h("p", { class: "muted small", style: "margin-top:0" }, t("ad.ous_dialog")), tree],
    [h("button", { class: "btn", onclick: () => d.close() }, t("common.cancel")), save]);
  tree.querySelector(".ou-toggle").click();
  save.addEventListener("click", () => busy(save, async () => {
    try {
      await api("PUT", "/api/ad/ous", { ous: [...chosen].map(k => original.get(k) || k) });
      toast(t("ad.ous_saved")); d.close(); go("settings");
    } catch (e) { toast(e.message, true); }
  }));
}

/* Diagnostics: findings at a glance and the anonymized diagnostic package. The check runs after the
   page is shown, so the settings do not wait for it. */
function diagCard() {
  const list = h("div", { class: "stack", style: "gap:8px;margin:0 0 14px" });
  const again = h("button", { class: "btn" }, t("diag.again"));
  const dl = h("button", { class: "btn primary" }, icon("download"), t("diag.download"));
  const pills = { error: "bad", warn: "warn", info: "info" };
  const run = async () => {
    list.replaceChildren(h("p", { class: "muted small", style: "margin:0" }, h("span", { class: "spinner" }), " " + t("diag.running")));
    again.disabled = true;
    try {
      const r = await api("GET", "/api/diagnose");
      list.replaceChildren(...(r.findings.length ? r.findings.map(f => h("div", { class: "row", style: "gap:10px;align-items:flex-start;flex-wrap:nowrap" },
        h("span", { class: "pill " + (pills[f.level] || "plain"), style: "flex:none" }, t("diag." + f.level)),
        h("span", { style: "font-size:14px" }, f.text)))
        : [h("div", { class: "row", style: "gap:10px" }, h("span", { class: "pill ok" }, t("diag.ok")))]));
    } catch (e) {
      list.replaceChildren(h("div", { class: "note bad" }, t("diag.failed", { error: e.message })));
    } finally { again.disabled = false; }
  };
  again.addEventListener("click", run);
  dl.addEventListener("click", () => busy(dl, async () => {
    try {
      const res = await fetch("/api/diagnose/package", { headers: { "X-Lang": state.lang }, credentials: "same-origin" });
      if (res.status === 401) { state.csrf = null; boot(); throw new Error(t("err.session")); }
      if (!res.ok) {
        const type = res.headers.get("content-type") || "";
        const data = type.includes("application/json") ? await res.json() : null;
        throw new Error(data && typeof data.detail === "string" ? data.detail : t("err.http", { status: res.status }));
      }
      const name = (/filename="([\w.-]+)"/.exec(res.headers.get("content-disposition") || "") || [])[1] || "spoolcenter-diagnose.zip";
      const a = h("a", { href: URL.createObjectURL(await res.blob()), download: name });
      document.body.append(a);
      a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
    } catch (e) { toast(e.message, true); }
  }));
  setTimeout(run, 0);
  return h("div", { class: "card pad", id: "diagnose" }, h("h2", { style: "margin-bottom:8px" }, t("diag.title")),
    h("p", { class: "muted small", style: "margin-top:0" }, t("diag.text"), " ",
      h("a", { href: "#help", onclick: e => { e.preventDefault(); openHelp("diagnose"); } }, t("diag.manual"))),
    list, h("div", { class: "row" }, dl, again));
}

/* HTTPS certificate of this server (not copied to a redundancy partner: each server has its own key) */
async function tlsCard(row, file) {
  const card = (...children) => h("div", { class: "card pad", id: "tls" }, h("h2", { style: "margin-bottom:10px" }, t("tls.title")), ...children);
  let c;
  try { c = await api("GET", "/api/tls"); }
  catch (e) { return card(h("div", { class: "note bad" }, e.message)); }
  if (!c.https) return card(h("p", { class: "muted small", style: "margin:0" }, t("tls.off")));
  const until = c.expires ? new Date(c.expires * 1000).toLocaleDateString(state.lang) : (c.not_after || "–");
  const left = c.expires ? Math.floor((c.expires * 1000 - Date.now()) / 86400000) : null;
  const grid = h("dl", { class: "meta", style: "display:grid;grid-template-columns:auto 1fr;gap:6px 16px;font-size:14px;margin:0 0 12px" },
    row(t("tls.kind"), h("span", { class: "pill " + (c.own ? "ok" : "warn") }, t(c.own ? "tls.own" : "tls.self"))),
    row(t("tls.names"), (c.names || []).join(", ") || c.subject || "–"),
    c.own ? row(t("tls.issuer"), c.issuer || "–") : null,
    row(t("tls.until"), left !== null && left < 30 && c.own ? h("span", { class: "pill bad" }, t("tls.until_soon", { date: until, n: left })) : until),
    row(t("tls.fingerprint"), h("code", { class: "small", style: "word-break:break-all" }, c.fingerprint || "–")));
  const note = c.own ? null : h("p", { class: "muted small", style: "margin:0 0 12px" }, t("tls.self_text"));

  const certFile = h("input", { type: "file", accept: ".pem,.crt,.cer,.der,.pfx,.p12" });
  const keyFile = h("input", { type: "file", accept: ".pem,.key,.der" });
  const password = h("input", { type: "password", autocomplete: "new-password", maxlength: 200 });
  const keyField = field(t("tls.key"), keyFile, t("tls.key_hint"));
  const isPfx = f => !!f && /\.(pfx|p12)$/i.test(f.name);
  certFile.addEventListener("change", () => { keyField.style.display = isPfx(certFile.files[0]) ? "none" : ""; });
  const b64 = async f => {
    const bytes = new Uint8Array(await f.arrayBuffer());
    let s = "";
    for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return btoa(s);
  };
  const store = h("button", { class: "btn primary", type: "submit" }, t("tls.store"));
  const form = h("form", { class: "stack", style: "gap:10px" },
    h("h3", { style: "margin:0;font-size:15px" }, t("tls.upload_h")),
    h("p", { class: "muted small", style: "margin:0" }, t("tls.upload_text")),
    field(t("tls.cert"), certFile, t("tls.cert_hint")), keyField,
    field(t("tls.password"), password, t("tls.password_hint")),
    h("div", { class: "row" }, store));
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const cf = certFile.files[0], kf = keyFile.files[0];
    if (!cf || (!isPfx(cf) && !kf)) { toast(t("tls.missing"), true); return; }
    if (cf.size > 65536 || (kf && kf.size > 65536)) { toast(t("tls.too_big"), true); return; }
    try {
      const res = await busy(store, async () => api("POST", "/api/tls", {
        cert: await b64(cf), key: isPfx(cf) ? "" : await b64(kf), password: password.value }));
      password.value = "";
      toast(t("tls.stored", { names: (res.names || []).join(", ") || res.subject }));
      // the moment encrypted printing becomes possible for Windows: offer it, once per certificate
      const set = await api("GET", "/api/settings");
      const locked = set.file && set.file.settings.includes("encrypted_only");
      if (!set.encrypted_only && !locked && !readOnly() &&
        await confirmBox(t("set.only_t"), t("tls.offer") + " " + t("set.only_q"), t("set.only_ok"))) {
        await api("PUT", "/api/settings", { public_host: set.public_host, hide_job_names: set.hide_job_names, encrypted_only: true });
        toast(t("set.saved"));
      } else if (set.encrypted_auto && set.encrypted_only) toast(t("tls.auto_on"));
      go("settings");
    } catch (err) { toast(err.message, true); }
  });
  let back = null;
  if (c.own) {
    back = h("button", { class: "btn" }, t("tls.back"));
    back.addEventListener("click", async () => {
      if (!await confirmBox(t("tls.back"), t("tls.back_q"), t("tls.back"))) return;
      try { await busy(back, () => api("DELETE", "/api/tls")); toast(t("tls.back_done")); go("settings"); }
      catch (err) { toast(err.message, true); }
    });
  }
  if (fromFile(file, "tls")) return card(fileNote(), grid);
  return card(note, grid, form, back ? h("div", { class: "row", style: "margin-top:12px" }, back) : null);
}

async function clusterCard(row) {
  const title = h("h2", { style: "margin-bottom:10px" }, t("cl.title"));
  const manual = h("a", { href: "#help", onclick: e => { e.preventDefault(); openHelp("redundancy"); } }, t("cl.manual"));
  const card = (...children) => h("div", { class: "card pad", id: "cluster" }, title, ...children);
  let c;
  try { c = await api("GET", "/api/cluster"); }
  catch (e) { return card(h("div", { class: "note bad" }, e.message)); }
  const port = location.port || (location.protocol === "https:" ? "443" : "80");
  const self = (c.own_ip || location.hostname) + ":" + port;
  const grid = (...rows) => h("dl", { class: "meta", style: "display:grid;grid-template-columns:auto 1fr;gap:6px 16px;font-size:14px;margin:0 0 12px" }, ...rows);
  const capNote = c.net_admin ? null : h("div", { class: "note bad" }, t("cl.nocap"), " ",
    h("code", {}, "cap_add: [NET_ADMIN]"));

  // after every change: show the new state; tell if the partner could not be informed
  const done = res => {
    if (res && res.partner_informed === false) toast(t("cl.partner_not_informed"), true);
    api("GET", "/api/state").then(st => { state.info = st; }, () => {}).then(() => { showCluster(); go("settings"); });
  };

  if (!c.configured) {
    const guess = /^\d+\.\d+\.\d+\.\d+$/.test(c.own_ip || "") ? c.own_ip.replace(/\.\d+$/, ".250") + "/24" : "192.168.0.250/24";
    // a real, visible value (not a grey placeholder that is silently used): the admin sees what is taken
    const vip = h("input", { type: "text", value: guess, autocomplete: "off", spellcheck: "false", maxlength: 40 });
    const name = h("input", { type: "text", value: "spoolcenter", autocomplete: "off", spellcheck: "false", maxlength: 40 });
    const makeBtn = h("button", { class: "btn primary", type: "submit" }, t("cl.make_master"));
    const masterForm = h("form", { class: "stack", style: "gap:10px" },
      h("h3", {}, t("cl.master_h")), h("p", { class: "muted small", style: "margin:0" }, t("cl.master_text")),
      field(t("cl.vip"), vip, t("cl.vip_hint", { own: c.own_ip || "?" })),
      field(t("cl.name"), name, t("cl.name_hint")),
      h("div", { class: "row" }, makeBtn));
    masterForm.addEventListener("submit", async e => {
      e.preventDefault();
      try {
        const res = await busy(makeBtn, () => api("POST", "/api/cluster/master", { vip: vip.value.trim(), name: name.value.trim() }));
        await showCode(res.code, self);
        done(res);
      } catch (err) { toast(err.message, true); }
    });

    const addr = h("input", { type: "text", placeholder: "192.168.0.247", autocomplete: "off", spellcheck: "false", maxlength: 260 });
    const code = h("textarea", { rows: 3, class: "mono", placeholder: "SPC1-…", autocomplete: "off", spellcheck: "false", maxlength: 700 });
    const joinBtn = h("button", { class: "btn primary", type: "submit" }, t("cl.join"));
    const joinForm = h("form", { class: "stack", style: "gap:10px" },
      h("h3", {}, t("cl.join_h")), h("p", { class: "muted small", style: "margin:0" }, t("cl.join_text")),
      field(t("cl.master_addr"), addr, t("cl.master_addr_hint")),
      field(t("cl.code"), code, t("cl.code_hint")),
      h("div", { class: "row" }, joinBtn));
    joinForm.addEventListener("submit", async e => {
      e.preventDefault();
      if (!addr.value.trim() || !code.value.trim()) { toast(t("cl.join_missing"), true); return; }
      if (!await confirmBox(t("cl.join_t"), t("cl.join_q"), t("cl.join"), true)) return;
      try { done(await busy(joinBtn, () => api("POST", "/api/cluster/join", { address: addr.value.trim(), code: code.value }))); }
      catch (err) { toast(err.message, true); }
    });
    return card(h("p", { class: "muted small", style: "margin:0 0 12px" }, t("cl.off")), capNote,
      h("div", { class: "cluster-choice" }, masterForm, joinForm), h("div", { style: "margin-top:12px" }, manual));
  }

  const actions = h("div", { class: "row", style: "flex-wrap:wrap" });
  const action = (label, cls, ask, url, showsCode) => {
    const b = h("button", { class: "btn " + cls }, label);
    b.addEventListener("click", async () => {
      if (!await confirmBox(ask[0], ask[1], label, cls.includes("danger"))) return;
      try {
        const res = await busy(b, () => api("POST", url));
        if (showsCode) await showCode(res.code, self);
        done(res);
      } catch (err) { toast(err.message, true); }
    });
    actions.append(b);
  };
  if (c.role === "primary") {
    action(t("cl.new_code"), "", [t("cl.new_code"), c.enabled ? t("cl.new_code_q_paired") : t("cl.new_code_q")], "/api/cluster/code", true);
    action(t("cl.end"), "danger", [t("cl.end"), t("cl.end_q", { vip: c.vip })], "/api/cluster/unpair");
  } else {
    action(t("cl.promote"), "", [t("cl.promote"), t("cl.promote_q")], "/api/cluster/promote", true);
    action(t("cl.unpair"), "danger", [t("cl.unpair"), t("cl.unpair_q", { vip: c.vip })], "/api/cluster/unpair");
  }

  const notes = [capNote];
  if (c.waiting) notes.push(h("div", { class: "note info" }, t("cl.waiting", { self })));
  else if (c.state === "active") notes.push(h("p", { class: "muted small", style: "margin:0 0 10px" }, t("cl.hint_active", { n: c.sync_interval })));
  if (c.peer_version && c.peer_version !== c.version) notes.push(h("div", { class: "note warn" }, t("cl.version_diff", { peer: c.peer_version, own: c.version })));
  if (c.last_error && c.enabled) notes.push(h("div", { class: "note bad" }, t("cl.error", { msg: c.last_error })));
  const when = ts => ts ? fmtTime(ts) : t("cl.never");
  const rows = [row(t("cl.state"), h("span", {}, clusterPill(c.state), " ", c.node)),
    row(t("cl.role"), t("cl." + c.role)),
    row(t("cl.vip"), c.vip_cidr),
    row(t("cl.name"), c.name)];
  if (c.enabled) {
    rows.push(row(t("cl.partner"), h("span", {}, c.peer, " ", h("span", { class: "pill " + (c.peer_reachable ? "ok" : "bad") },
        t(c.peer_reachable ? "cl.reachable" : "cl.unreachable")))),
      row(t("cl.partner_state"), c.peer_state ? clusterPill(c.peer_state) : "–"),
      row(t("cl.last_contact"), when(c.last_contact)));
    // the active server gives its configuration; it only takes one after it was passive
    if (c.last_sync || c.state !== "active") rows.push(row(t("cl.last_sync"), when(c.last_sync)));
    rows.push(row(t("cl.interval"), t("cl.every_s", { n: c.sync_interval })));
  }
  let report = null;
  if (c.last_report && c.last_report.length) {
    report = h("details", { style: "margin:0 0 12px" }, h("summary", {}, t("cl.report")),
      h("ul", { class: "small" }, c.last_report.map(r => h("li", {}, h("strong", {}, r.name), ": ",
        t("cl.act_" + r.action), r.message ? " – " + ((state.lang === "de" && r.message_de) || r.message) : ""))));
  }
  return card(...notes, grid(...rows), report, actions, h("div", { style: "margin-top:12px" }, manual));
}

/* The pairing code is shown once: it contains the shared key */
function showCode(code, self) {
  return new Promise(resolve => {
    const box = h("textarea", { class: "mono code-box", rows: 4, readonly: true, spellcheck: "false" });
    box.value = code;
    const body = h("div", { class: "stack", style: "gap:10px" },
      h("p", { style: "margin:0" }, t("cl.code_text", { self })),
      box,
      h("div", { class: "note warn", style: "margin:0" }, t("cl.code_secret")));
    const d = dialog(t("cl.code_title"), body, [
      h("button", { class: "btn", onclick: () => copy(code) }, icon("copy"), t("cl.copy")),
      h("button", { class: "btn primary", onclick: () => d.close() }, t("common.ok"))]);
    d.addEventListener("close", () => resolve());
    box.addEventListener("focus", () => box.select());
  });
}

// ------------------------------------------------------------------- help ---

/* The manual (app/static/help/manual.<lang>.md), the same text as the PDF */
const HELP_TOPICS = { monitor: { de: "druckerdaten-und-e-mail", en: "printer-data-and-e-mail" }, privacy: { de: "datenschutzblatt", en: "data-protection-sheet" }, redundancy: { de: "redundanz-zwei-server", en: "redundancy-two-servers" },
  diagnose: { de: "diagnose", en: "diagnostics" },
  groups: { de: "drucker-nach-ad-gruppen-verteilen", en: "deploying-printers-by-ad-group" },
  ad: { de: "active-directory", en: "active-directory" },
  gpo: { de: "verteilung-per-gruppenrichtlinie", en: "deployment-by-group-policy" },
  configfile: { de: "einrichtung-aus-einer-datei", en: "setting-up-from-a-file" },
  oidc: { de: "anmeldung-mit-openid-connect", en: "sign-in-with-openid-connect" },
  api: { de: "zugang-für-programme-api-token", en: "access-for-programs-api-tokens" } };
const HELP_PDF = { de: "SpoolCenter-Handbuch.pdf", en: "SpoolCenter-Manual.pdf" };

function assetVersion() {
  const s = document.querySelector('script[src*="app.js"]');
  return s ? (new URL(s.src, location.href).searchParams.get("v") || "") : "";
}

function openHelp(topic) {
  state.helpTopic = topic;
  go("help");
}

async function pageHelp(main) {
  const lang = HELP_PDF[state.lang] ? state.lang : "en";
  const pdf = h("a", { class: "btn", href: "/static/help/" + HELP_PDF[lang], target: "_blank", rel: "noopener" }, icon("download"), t("help.pdf"));
  let text;
  try {
    const r = await fetch(`/static/help/manual.${lang}.md?v=${assetVersion()}`, { credentials: "same-origin" });
    if (!r.ok) throw new Error("HTTP " + r.status);
    text = await r.text();
  } catch (e) {
    main.replaceChildren(pageHead(t("help.title"), null, pdf), h("div", { class: "note bad" }, t("help.failed", { msg: e.message })));
    return;
  }
  // the title of the manual is the page title here
  const { html, headings } = MD.render(text.replace(/^# .*\n/, ""), { imgBase: "/static/help/" });
  const article = h("article", { class: "manual card pad" });
  article.innerHTML = html; // our own text, escaped by the renderer (see md.js)
  const jump = id => { const el = article.querySelector("#" + CSS.escape(id)); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); };
  const toc = h("nav", { class: "manual-toc", "aria-label": t("help.contents") }, h("strong", {}, t("help.contents")),
    h("ol", {}, headings.filter(x => x.level === 2).map(x => h("li", {},
      h("a", { href: "#help", onclick: e => { e.preventDefault(); jump(x.id); } }, x.text)))));
  main.replaceChildren(pageHead(t("help.title"), t("help.lead"), pdf), h("div", { class: "manual-wrap" }, toc, article));
  const topic = state.helpTopic && HELP_TOPICS[state.helpTopic];
  state.helpTopic = null;
  if (topic) {
    // jump once the pictures above have their size, otherwise the chapter moves away again
    const imgs = Array.from(article.querySelectorAll("img"));
    imgs.forEach(i => { i.loading = "eager"; });
    await Promise.all(imgs.map(i => i.decode().catch(() => {})));
    const el = article.querySelector("#" + CSS.escape(topic[lang]));
    if (el) el.scrollIntoView({ block: "start" });
  }
}

initLang();
boot();
