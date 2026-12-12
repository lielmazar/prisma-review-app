/* Lean screening UI. No framework, no build step. */
"use strict";
const CFG = window.APP_CONFIG || {};
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const store = {
  get(k) { try { return sessionStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { sessionStorage.setItem(k, v); } catch { /* ignore */ } },
  del(k) { try { sessionStorage.removeItem(k); } catch { /* ignore */ } },
};
let ME = null;

function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), 1800);
}

/* ---------------- auth ---------------- */
const auth = {
  async init() {
    if (CFG.mode === "dev") return;
    const url = new URL(location.href);
    const code = url.searchParams.get("code");
    if (code) {
      await this.token({ grant_type: "authorization_code", code, redirect_uri: CFG.redirectUri,
                         code_verifier: store.get("pkce") || "" });
      store.del("pkce");
      history.replaceState(null, "", CFG.redirectUri + (store.get("hash") || "#/"));
    }
    if (!store.get("id_token")) return this.login();
  },
  async login() {
    const verifier = b64url(crypto.getRandomValues(new Uint8Array(32)));
    const challenge = b64url(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier))));
    store.set("pkce", verifier); store.set("hash", location.hash || "#/");
    const p = new URLSearchParams({ response_type: "code", client_id: CFG.clientId, redirect_uri: CFG.redirectUri,
      scope: "openid email profile", code_challenge_method: "S256", code_challenge: challenge });
    location.href = `${CFG.authDomain}/oauth2/authorize?${p}`;
    return new Promise(() => {});
  },
  async token(params) {
    const r = await fetch(`${CFG.authDomain}/oauth2/token`, { method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ client_id: CFG.clientId, ...params }) });
    if (!r.ok) { store.del("id_token"); store.del("refresh"); throw new Error("sign-in failed"); }
    const j = await r.json();
    store.set("id_token", j.id_token);
    store.set("exp", String(Date.now() + (j.expires_in - 60) * 1000));
    if (j.refresh_token) store.set("refresh", j.refresh_token);
  },
  async header() {
    if (CFG.mode === "dev") return { "X-Dev-User": devUser() };
    if (Date.now() > Number(store.get("exp") || 0)) {
      const rt = store.get("refresh");
      if (rt) { try { await this.token({ grant_type: "refresh_token", refresh_token: rt }); } catch { return this.login(); } }
      else return this.login();
    }
    return { Authorization: `Bearer ${store.get("id_token")}` };
  },
  logout() {
    ["id_token", "refresh", "exp"].forEach((k) => store.del(k));
    if (CFG.mode === "dev") return location.reload();
    location.href = `${CFG.authDomain}/logout?client_id=${CFG.clientId}&logout_uri=${encodeURIComponent(CFG.redirectUri)}`;
  },
};
function b64url(bytes) { return btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); }
function devUser() {
  try { return localStorage.getItem("devUser") || CFG.devUsers[0]; } catch { return CFG.devUsers[0]; }
}

async function api(method, path, body) {
  const headers = { ...(await auth.header()) };
  if (body) headers["content-type"] = "application/json";
  const r = await fetch((CFG.apiUrl || "") + path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  if (r.status === 401 && CFG.mode !== "dev") return auth.login();
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error((data && data.error) || `HTTP ${r.status}`);
  return data;
}

/* ---------------- screening guide (? icon) ---------------- */
let GUIDE = null;
function md(text) {
  // tiny, safe subset: paragraphs, "- " lists, **bold**, *italic*; everything escaped first
  const inline = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\*(.+?)\*/g, "<i>$1</i>");
  return String(text || "").split(/\n{2,}/).map((block) => {
    const lines = block.split("\n");
    if (lines.every((l) => l.startsWith("- "))) return `<ul>${lines.map((l) => `<li>${inline(l.slice(2))}</li>`).join("")}</ul>`;
    const pre = lines.filter((l) => !l.startsWith("- ")), items = lines.filter((l) => l.startsWith("- "));
    return (pre.length ? `<p>${pre.map(inline).join("<br>")}</p>` : "") +
      (items.length ? `<ul>${items.map((l) => `<li>${inline(l.slice(2))}</li>`).join("")}</ul>` : "");
  }).join("");
}
function setGuide(g) {
  GUIDE = g && g.cards && g.cards.length ? g : null;
  $("#helpbtn").hidden = !GUIDE;
}
function openGuide(cardId) {
  if (!GUIDE) return;
  const box = $("#help");
  $("#help-title").textContent = GUIDE.title || "Screening guide";
  $("#help-src").textContent = GUIDE.source || "";
  const show = (id) => {
    const card = GUIDE.cards.find((c) => c.id === id) || GUIDE.cards[0];
    $("#help-card").innerHTML = `<h2>${esc(card.title)}</h2>${md(card.body)}`;
    $("#help-card").scrollTop = 0;
    $("#help-nav").querySelectorAll("button").forEach((b) => b.classList.toggle("sel", b.dataset.id === card.id));
  };
  $("#help-nav").innerHTML = GUIDE.cards.map((c) => `<button data-id="${esc(c.id)}">${esc(c.title)}</button>`).join("");
  $("#help-nav").querySelectorAll("button").forEach((b) => b.onclick = () => show(b.dataset.id));
  show(cardId);
  box.hidden = false;
  $("#help-close").focus();
}
function closeGuide() { $("#help").hidden = true; }
function initGuideUi() {
  $("#helpbtn").onclick = () => openGuide();
  $("#help-close").onclick = closeGuide;
  $("#help").onclick = (e) => { if (e.target.id === "help") closeGuide(); };
  document.addEventListener("keydown", (e) => {
    if (!$("#help").hidden && e.key === "Escape") { closeGuide(); e.stopImmediatePropagation(); return; }
    if (e.key === "?" && !/TEXTAREA|INPUT|SELECT/.test(e.target.tagName) && GUIDE) { e.preventDefault(); openGuide(); }
  }, true);
}
const qmark = (card, label) => `<button class="qmark small" data-card="${esc(card)}" title="${esc(label)}" aria-label="${esc(label)}">?</button>`;
function wireQmarks() {
  document.querySelectorAll("#view .qmark[data-card]").forEach((b) => b.onclick = (e) => { e.preventDefault(); openGuide(b.dataset.card); });
}

/* ---------------- shell ---------------- */
function renderShell() {
  const nav = $("#nav");
  nav.innerHTML = `<a href="#/">Queues</a>`;
  const who = $("#who");
  const role = [ME.reviewer && "reviewer", ME.admin && "admin"].filter(Boolean).join(", ");
  if (CFG.mode === "dev") {
    who.innerHTML = `<select id="devsel" aria-label="Dev user">${CFG.devUsers.map((u) =>
      `<option ${u === devUser() ? "selected" : ""}>${esc(u)}</option>`).join("")}</select><span>${esc(role)}</span>`;
    $("#devsel").onchange = (e) => { try { localStorage.setItem("devUser", e.target.value); } catch {} location.hash = "#/"; location.reload(); };
  } else {
    who.innerHTML = `<span>${esc(ME.email)} · ${esc(role)}</span><button id="out">Sign out</button>`;
    $("#out").onclick = () => auth.logout();
  }
}

const routes = [
  [/^#\/?$/, viewQueues],
  [/^#\/q\/([^/]+)\/screen(?:\/([^/]+))?$/, viewScreen],
  [/^#\/q\/([^/]+)\/reconcile$/, viewReconcile],
  [/^#\/q\/([^/]+)\/stats$/, viewStats],
];
async function route() {
  document.onkeydown = null;
  setGuide(null);
  const h = location.hash || "#/";
  for (const [re, fn] of routes) {
    const m = h.match(re);
    if (m) {
      try { await fn(...m.slice(1).map((x) => x && decodeURIComponent(x))); }
      catch (e) { $("#view").innerHTML = `<div class="card">Error: ${esc(e.message)}</div>`; }
      return;
    }
  }
  location.hash = "#/";
}

/* ---------------- queues ---------------- */
async function viewQueues() {
  const qs = await api("GET", "/api/queues");
  $("#view").innerHTML = `<h1>Screening queues</h1>` + (qs.length ? qs.map((q) => {
    const pct = q.total ? Math.round((100 * q.mine_done) / q.total) : 0;
    const guideLink = ` · <a href="#" data-guide="${q.id}">Screening guide</a>`;
    const admin = ME.admin ? ` · <a href="#/q/${q.id}/reconcile">Reconcile</a> · <a href="#/q/${q.id}/stats">Agreement</a> · <a href="#" data-export="${q.id}">Export CSV</a>` : "";
    return `<div class="card"><div class="qrow"><div><div class="title">${esc(q.title)}</div>
      <div class="muted">${esc(q.description)}</div></div>
      ${ME.reviewer ? `<button class="primary" onclick="location.hash='#/q/${q.id}/screen'">${q.mine_done < q.total ? "Screen" : "Review mine"}</button>` : ""}</div>
      <div class="meta" style="margin:.6rem 0 0">${ME.reviewer ? `You: ${q.mine_done} of ${q.total} decided` : `${q.total} records`}${guideLink}${admin}</div>
      ${ME.reviewer ? `<div class="bar"><span style="width:${pct}%"></span></div>` : ""}</div>`;
  }).join("") : `<p class="muted">No queues loaded yet.</p>`);
  document.querySelectorAll("[data-guide]").forEach((a) => a.onclick = async (e) => {
    e.preventDefault();
    const cfg = await api("GET", `/api/queues/${a.dataset.guide}`);
    setGuide(cfg.guide);
    if (cfg.guide) openGuide(); else toast("No guide loaded for this queue yet");
  });
  document.querySelectorAll("[data-export]").forEach((a) => a.onclick = async (e) => {
    e.preventDefault();
    const csv = await api("GET", `/api/queues/${a.dataset.export}/export`);
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    const l = document.createElement("a"); l.href = url; l.download = `${a.dataset.export}-${new Date().toISOString().slice(0, 10)}.csv`; l.click();
    URL.revokeObjectURL(url);
  });
}

/* ---------------- screening ---------------- */
async function viewScreen(q, rid) {
  const cfg = await api("GET", `/api/queues/${q}`);
  setGuide(cfg.guide);
  const defs = (cfg.guide && cfg.guide.field_definitions) || {};
  let rec, mine = null, locked = false;
  if (rid) ({ record: rec, mine, locked } = await api("GET", `/api/queues/${q}/records/${rid}`));
  else {
    rec = (await api("GET", `/api/queues/${q}/next`)).record;
    if (!rec) {
      $("#view").innerHTML = `<div class="card"><h1>All ${cfg.total} records decided</h1>
        <p>You can revisit any of your decisions below until it is reconciled.</p>
        <p><a href="#/q/${q}/screen/${encodeURIComponent(cfg.order[0])}">Start from the first record</a></p></div>`;
      return;
    }
  }
  const state = { decision: mine?.decision || null, fields: JSON.parse(JSON.stringify(mine?.fields || {})), note: mine?.note || "" };
  const idx = cfg.order.indexOf(rec.id);
  const fieldsHtml = Object.entries(cfg.fields || {}).map(([name, spec]) => `
    <div class="muted" style="font-size:.9rem">${esc(spec.label)}${spec.help ? ` — ${esc(spec.help)}` : ""}${cfg.guide ? qmark("stage-definitions", "Stage definitions") : ""}</div>
    <div class="chips" data-field="${esc(name)}">${spec.options.map((o, i) =>
      `<button class="chip" data-o="${esc(o)}" title="${esc(o + ((defs[name] || {})[o] ? ": " + defs[name][o] : ""))}">${esc((spec.labels || {})[o] || o)}<kbd>${i + 1}</kbd></button>`).join("")}</div>`).join("");
  const link = rec.doi ? `https://doi.org/${rec.doi}` : rec.url;
  $("#view").innerHTML = `
    <div class="meta">${esc(cfg.title)} · record ${idx + 1} of ${cfg.total} · you have decided ${cfg.mine_done}
      ${locked ? ` · <span class="lock">reconciled, read-only</span>` : ""}</div>
    <div class="card">
      <p class="title">${esc(rec.title)}</p>
      <div class="meta">${[rec.year, rec.venue, rec.type].filter(Boolean).map(esc).join(" · ")}
        ${link ? ` · <a href="${esc(link)}" target="_blank" rel="noopener">${esc(rec.doi || "link")}</a>` : ""}</div>
      <div class="abstract">${rec.abstract ? esc(rec.abstract) : `<span class="muted">No abstract available — decide on title, or open the link.</span>`}</div>
    </div>
    <div class="card">
      <div class="actions">${cfg.options.map((o) =>
        `<button class="dec" data-v="${esc(o.value)}">${esc(o.label)}<kbd>${esc(o.key)}</kbd></button>`).join("")}
        ${cfg.guide ? qmark("include", "Inclusion and exclusion rules") : ""}</div>
      ${fieldsHtml}
      <textarea id="note" placeholder="Note (optional)">${esc(state.note)}</textarea>
      <div class="nav2">
        <button id="prev">← Previous</button>
        <span class="muted" style="font-size:.85rem">Enter saves and moves on</span>
        <button id="save" class="primary">Save &amp; next →</button>
      </div>
    </div>`;
  const paint = () => {
    document.querySelectorAll("button.dec").forEach((b) => b.classList.toggle("sel", b.dataset.v === state.decision));
    document.querySelectorAll(".chips").forEach((c) => c.querySelectorAll(".chip").forEach((b) =>
      b.classList.toggle("sel", (state.fields[c.dataset.field] || []).includes(b.dataset.o))));
  };
  const toggle = (field, o) => {
    const cur = new Set(state.fields[field] || []); cur.has(o) ? cur.delete(o) : cur.add(o);
    state.fields[field] = [...cur]; paint();
  };
  document.querySelectorAll("button.dec").forEach((b) => b.onclick = () => { state.decision = b.dataset.v; paint(); });
  document.querySelectorAll(".chips").forEach((c) => c.querySelectorAll(".chip").forEach((b) => b.onclick = () => toggle(c.dataset.field, b.dataset.o)));
  const go = (r) => { location.hash = `#/q/${q}/screen/${encodeURIComponent(r)}`; };
  const save = async () => {
    if (locked) return go(cfg.order[(idx + 1) % cfg.total]);
    if (!state.decision) return toast("Choose a decision first");
    state.note = $("#note").value;
    try {
      await api("PUT", `/api/queues/${q}/records/${encodeURIComponent(rec.id)}/decision`, state);
      toast("Saved");
      const nxt = (await api("GET", `/api/queues/${q}/next?after=${encodeURIComponent(rec.id)}`)).record;
      location.hash = nxt ? `#/q/${q}/screen/${encodeURIComponent(nxt.id)}` : `#/q/${q}/screen`;
    } catch (e) { toast(e.message); }
  };
  $("#save").onclick = save;
  $("#prev").onclick = () => idx > 0 && go(cfg.order[idx - 1]);
  const firstField = Object.keys(cfg.fields || {})[0];
  document.onkeydown = (e) => {
    if (!$("#help").hidden) return;
    if (e.target.tagName === "TEXTAREA" || e.target.tagName === "SELECT" || e.metaKey || e.ctrlKey || e.altKey) {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) save();
      return;
    }
    const opt = cfg.options.find((o) => o.key === e.key.toLowerCase());
    if (opt) { state.decision = opt.value; paint(); return; }
    if (firstField && /^[1-9]$/.test(e.key)) {
      const o = cfg.fields[firstField].options[Number(e.key) - 1]; if (o) toggle(firstField, o); return;
    }
    if (e.key === "Enter") { e.preventDefault(); save(); }
    if (e.key === "ArrowLeft" && idx > 0) go(cfg.order[idx - 1]);
  };
  paint();
  wireQmarks();
  history.replaceState(null, "", `#/q/${q}/screen/${encodeURIComponent(rec.id)}`);
}

/* ---------------- reconciliation (admin) ---------------- */
async function viewReconcile(q) {
  const filter = store.get("recFilter") || "disagree";
  const [cfg, data] = await Promise.all([api("GET", `/api/queues/${q}`), api("GET", `/api/queues/${q}/reconcile?filter=${filter}`)]);
  setGuide(cfg.guide);
  const fname = Object.keys(cfg.fields || {})[0];
  const fv = (d) => (fname && d?.fields?.[fname]?.length ? ` <span class="muted">${esc(d.fields[fname].join(", "))}</span>` : "");
  const agreeIdentical = data.items.filter((i) => i.status === "agree" && !i.fields_differ);
  $("#view").innerHTML = `
    <h1>Reconcile — ${esc(cfg.title)}</h1>
    <div class="qrow card"><div>
      <label class="muted" for="flt">Show</label>
      <select id="flt" style="width:auto;margin-left:.4rem">${[["disagree", "Disagreements"], ["open", "Not yet final"], ["all", "All complete"]].map(([v, l]) =>
        `<option value="${v}" ${v === filter ? "selected" : ""}>${l}</option>`).join("")}</select>
      <span class="muted" style="margin-left:.8rem">${data.items.length} shown · ${data.pending_records} records still waiting for ${data.reviewers_required} decisions</span></div>
      ${agreeIdentical.length ? `<button id="bulk">Finalise ${agreeIdentical.length} full agreements</button>` : ""}</div>
    ${data.items.map((it, n) => `
      <div class="card" data-n="${n}">
        <div class="qrow"><p class="title">${esc(it.record.title)}</p><span class="tag ${it.status}">${it.status}</span></div>
        <div class="meta">${[it.record.year, it.record.venue].filter(Boolean).map(esc).join(" · ")}
          ${it.record.doi ? ` · <a href="https://doi.org/${esc(it.record.doi)}" target="_blank" rel="noopener">${esc(it.record.doi)}</a>` : ""}</div>
        <details><summary class="muted">Abstract</summary><div class="abstract">${esc(it.record.abstract || "—")}</div></details>
        <table style="margin:.6rem 0"><tr><th>Who</th><th>Decision</th><th>Note</th></tr>
          ${it.decisions.map((d) => `<tr><td>${esc(d.reviewer)}</td><td><span class="tag ${esc(d.decision)}">${esc(d.decision)}</span>${fv(d)}</td><td>${esc(d.note)}</td></tr>`).join("")}
          ${it.draft ? `<tr><td class="muted">Claude draft</td><td><span class="tag ${esc(it.draft.decision)}">${esc(it.draft.decision)}</span> <span class="muted">${esc(it.draft.stage || "")}</span></td><td class="muted">${esc(it.draft.note || "")}</td></tr>` : ""}
          ${it.final ? `<tr><td><b>Final</b> (${esc(it.final.by)})</td><td><span class="tag ${esc(it.final.decision)}">${esc(it.final.decision)}</span>${fv(it.final)}</td><td>${esc(it.final.note)}</td></tr>` : ""}
        </table>
        <div class="grid2">
          <div><select class="fdec">${cfg.options.map((o) => `<option value="${esc(o.value)}">${esc(o.label)}</option>`).join("")}</select></div>
          <div><input class="fnote" placeholder="Reason for the final decision"></div>
        </div>
        ${fname ? `<div class="chips fchips">${cfg.fields[fname].options.map((o) => `<button class="chip" data-o="${esc(o)}">${esc((cfg.fields[fname].labels || {})[o] || o)}</button>`).join("")}</div>` : ""}
        <button class="primary fsave">Save final decision</button>
      </div>`).join("") || `<p class="muted">Nothing to show.</p>`}`;
  $("#flt").onchange = (e) => { store.set("recFilter", e.target.value); viewReconcile(q); };
  document.querySelectorAll("[data-n]").forEach((card) => {
    const it = data.items[Number(card.dataset.n)];
    const seed = it.final || it.decisions[0];
    card.querySelector(".fdec").value = seed.decision;
    card.querySelector(".fnote").value = it.final?.note || "";
    const chosen = new Set((fname && seed.fields?.[fname]) || []);
    if (!it.final && fname) it.decisions.forEach((d) => (d.fields?.[fname] || []).forEach((s) => chosen.add(s)));
    card.querySelectorAll(".fchips .chip").forEach((b) => {
      b.classList.toggle("sel", chosen.has(b.dataset.o));
      b.onclick = () => { chosen.has(b.dataset.o) ? chosen.delete(b.dataset.o) : chosen.add(b.dataset.o); b.classList.toggle("sel"); };
    });
    card.querySelector(".fsave").onclick = async () => {
      try {
        await api("PUT", `/api/queues/${q}/records/${encodeURIComponent(it.record.id)}/final`, {
          decision: card.querySelector(".fdec").value, fields: fname ? { [fname]: [...chosen] } : {},
          note: card.querySelector(".fnote").value });
        toast("Final decision saved"); viewReconcile(q);
      } catch (e) { toast(e.message); }
    };
  });
  const bulk = $("#bulk");
  if (bulk) bulk.onclick = async () => {
    bulk.disabled = true;
    for (const it of agreeIdentical) {
      const d = it.decisions[0];
      await api("PUT", `/api/queues/${q}/records/${encodeURIComponent(it.record.id)}/final`,
        { decision: d.decision, fields: d.fields, note: "reviewers agreed" });
    }
    toast(`${agreeIdentical.length} finalised`); viewReconcile(q);
  };
}

/* ---------------- agreement (admin) ---------------- */
async function viewStats(q) {
  const [cfg, s] = await Promise.all([api("GET", `/api/queues/${q}`), api("GET", `/api/queues/${q}/stats`)]);
  const ci = (x) => (x ? `${x[0]}–${x[1]}` : "—");
  $("#view").innerHTML = `
    <h1>Agreement — ${esc(cfg.title)}</h1>
    <div class="card">
      <p>${s.records} records · ${s.finalised} finalised
        ${Object.entries(s.final_counts).map(([k, v]) => ` · <span class="tag ${esc(k)}">${esc(k)} ${v}</span>`).join("")}</p>
      <h2>Decisions per reviewer</h2>
      <table><tr><th>Reviewer</th><th>Decided</th></tr>${Object.entries(s.decisions_per_reviewer).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${v}</td></tr>`).join("")}</table>
      <h2>Between reviewers (Cohen's κ)</h2>
      <table><tr><th>Pair</th><th>n</th><th>Agreement (Wilson 95%)</th><th>κ (approx. 95%)</th></tr>
        ${s.pairwise_cohen.map((p) => `<tr><td>${esc(p.a)} × ${esc(p.b)}</td><td>${p.n}</td><td>${p.agreement} (${ci(p.agreement_ci95_wilson)})</td><td>${p.kappa} (${ci(p.kappa_ci95_approx)})</td></tr>`).join("") || `<tr><td colspan="4" class="muted">Needs two reviewers with common records.</td></tr>`}</table>
      <p class="muted">Fleiss' κ across all reviewers: ${s.fleiss ? `${s.fleiss.kappa} (n=${s.fleiss.n}, ${s.fleiss.raters} raters)` : "—"}</p>
      <h2>Each reviewer against Claude's draft</h2>
      <p class="muted">Only records where the draft took a side; borderline (unsure) drafts are left out.</p>
      <table><tr><th>Reviewer</th><th>n</th><th>Agreement</th><th>κ</th></tr>
        ${s.reviewer_vs_claude_draft.map((p) => `<tr><td>${esc(p.reviewer)}</td><td>${p.n}</td><td>${p.agreement} (${ci(p.agreement_ci95_wilson)})</td><td>${p.kappa}</td></tr>`).join("") || `<tr><td colspan="4" class="muted">—</td></tr>`}</table>
    </div>`;
}

/* ---------------- start ---------------- */
(async () => {
  try {
    await auth.init();
    initGuideUi();
    ME = await api("GET", "/api/me");
    renderShell();
    window.addEventListener("hashchange", route);
    route();
  } catch (e) { $("#view").innerHTML = `<div class="card">Could not start: ${esc(e.message)}</div>`; }
})();
