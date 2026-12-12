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
  box.classList.remove("form");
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
  nav.innerHTML = `<a href="#/">Progress</a><a href="#/protocol">Protocol</a><a href="#/queues">Screening</a><a href="#/study">Study records</a><a href="#/outcomes">Outcomes</a>`;
  const who = $("#who");
  const role = "researcher";
  if (CFG.mode === "dev") {
    who.innerHTML = `<select id="devsel" aria-label="Dev user">${CFG.devUsers.map((u) =>
      `<option ${u === devUser() ? "selected" : ""}>${esc(u)}</option>`).join("")}</select><span>${esc(role)}</span>`;
    $("#devsel").onchange = (e) => { try { localStorage.setItem("devUser", e.target.value); } catch {} location.hash = "#/"; location.reload(); };
  } else {
    who.innerHTML = `<span>${esc(ME.email)} · ${esc(role)}</span><button id="out">Sign out</button>`;
    $("#out").onclick = () => auth.logout();
  }
}

// study pages live in study.js (loaded after this file), so they are called through arrows
const routes = [
  [/^#\/?$/, () => viewHome()],
  [/^#\/queues$/, viewQueues],
  [/^#\/study\/split$/, () => viewSplit()],
  [/^#\/study(?:\/([a-z_]+))?$/, (t) => viewStudy(t)],
  [/^#\/outcomes$/, () => viewOutcomes()],
  [/^#\/protocol(?:\/v\/(\d+))?$/, (v) => viewProtocol(v)],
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
  $("#view").innerHTML = `<h1>Screening and extraction queues</h1>` + (qs.length ? qs.map((q) => {
    const pct = q.total ? Math.round((100 * q.complete) / q.total) : 0;
    const guideLink = ` · <a href="#" data-guide="${q.id}">Screening guide</a>`;
    const admin = ` · <a href="#/q/${q.id}/reconcile">Reconcile</a> · <a href="#/q/${q.id}/stats">Agreement</a> · <a href="#" data-export="${q.id}">Export CSV</a>`;
    return `<div class="card"><div class="qrow"><div><div class="title">${esc(q.title)}</div>
      <div class="muted">${esc(q.description)}</div></div>
      ${q.total && (q.open_to_me || q.mine_done) ? `<button class="primary" onclick="location.hash='#/q/${q.id}/screen'">${q.open_to_me ? (q.kind === "extraction" ? "Extract" : "Screen") : "Review mine"}</button>` : ""}
      ${q.locked ? `<span class="lock">locked</span>` : ""}${!q.total ? `<span class="muted small">no records yet</span>` : ""}</div>
      <div class="meta" style="margin:.6rem 0 0">${q.complete} of ${q.total} have their ${q.reviewers_required} screeners · you decided ${q.mine_done}
        · ${q.open_to_me} still open to you${guideLink}${admin}</div>
      <div class="bar"><span style="width:${pct}%"></span></div></div>`;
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
function treeQuestions(tree) {
  return [...tree.inclusion.flatMap((s) => (s.group ? s.questions : [s])), ...tree.stage];
}
function walkTree(tree, path) {
  // mirrors backend/tree.py (v2): unclear never stops the walk; a group needs one yes among its questions
  const answered = [], unclear = [];
  for (const step of tree.inclusion) {
    if (step.group) {
      const ans = {};
      for (const n of step.questions) {
        const a = path[n.id];
        if (!a) return { answered, current: n, phase: "inclusion", group: step };
        answered.push({ node: n, ans: a });
        ans[n.id] = a;
        if (a === "yes") break;
      }
      const vals = Object.values(ans);
      if (vals.includes("yes")) continue;
      if (vals.every((a) => a === "no")) return { answered, result: { decision: "exclude", reason: step.reason } };
      Object.keys(ans).forEach((k) => ans[k] === "unclear" && unclear.push(k));
      continue;
    }
    const a = path[step.id];
    if (!a) return { answered, current: step, phase: "inclusion" };
    answered.push({ node: step, ans: a });
    if (a === step.exclude_on) return { answered, result: { decision: "exclude", reason: step.reason } };
    if (a === "unclear") unclear.push(step.id);
  }
  if (unclear.length) return { answered, result: { decision: "unsure", reason: `unclear at ${unclear.join(", ")}` } };
  for (const n of tree.stage) {
    const a = path[n.id];
    if (!a) return { answered, current: n, phase: "stage" };
    answered.push({ node: n, ans: a });
    if (n[a]) return { answered, result: { decision: "include", primary: n[a] } };
  }
  return { answered };
}
function listHtml(cfg, code) {
  const l = (cfg.lists || {})[code];
  if (!l) return "";
  return `<details class="list"><summary>List ${esc(code)}: ${esc(l.title)}</summary>
    <p class="muted">${esc(l.intro)}</p>
    <table><tr><th>Code</th><th>Item</th><th>Examples</th></tr>${l.items.map((i) => `<tr><td>${esc(i.code)}</td>
      <td>${esc(i.name)}${i.family ? ` <span class="muted">(${esc(i.family)})</span>` : ""}</td><td class="muted">${esc(i.examples || "")}</td></tr>`).join("")}</table>
    ${l.out && l.out.length ? `<p class="muted">Not in this list: ${esc(l.out.join("; "))}.</p>` : ""}
    ${(l.borderline || []).map((b) => `<p class="muted">• ${esc(b)}</p>`).join("")}</details>`;
}
const ANS_LABEL = { yes: "Yes", no: "No", unclear: "Unclear" };

async function viewScreen(q, rid) {
  const cfg = await api("GET", `/api/queues/${q}`);
  if (cfg.kind === "extraction") return viewExtract(q, rid);
  if (!cfg.total) { $("#view").innerHTML = `<div class="card"><h1>${esc(cfg.title)}</h1><p class="muted">No records loaded yet.</p></div>`; return; }
  setGuide(cfg.guide);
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
  const tree = cfg.tree;
  const pf = cfg.tree_field || "primary";
  const fieldsCfg = cfg.fields || {};
  const multiName = Object.keys(fieldsCfg).find((k) => fieldsCfg[k].type === "multi");
  const multi = multiName && fieldsCfg[multiName];
  const extraMulti = Object.keys(fieldsCfg).filter((k) => fieldsCfg[k].type === "multi" && k !== multiName);
  const prim = fieldsCfg[pf];
  const labelOf = (code) => (prim && prim.labels && prim.labels[code]) || (multi && multi.labels && multi.labels[code]) || code;
  const defs = (cfg.guide && cfg.guide.field_definitions) || {};
  const st = {
    path: { ...(mine?.path || {}) }, manual: !!(mine && !mine.path) || !tree,
    decision: mine?.decision || null, fields: JSON.parse(JSON.stringify(mine?.fields || {})), note: mine?.note || "",
  };
  const idx = cfg.order.indexOf(rec.id);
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
    <div class="card" id="decide"></div>`;
  const go = (r) => { location.hash = `#/q/${q}/screen/${encodeURIComponent(r)}`; };
  const chipsHtml = (exclude) => multi ? `
      <div class="muted" style="font-size:.9rem;margin-top:.8rem">${esc(multi.label)}${multi.help ? ` — ${esc(multi.help)}` : ""}${cfg.guide ? qmark("stage-definitions", "Stage definitions") : ""}</div>
      <div class="chips" data-field="${esc(multiName)}">${multi.options.map((o, i) => `<button class="chip" data-o="${esc(o)}" ${o === exclude ? "disabled" : ""}
        title="${esc(o + ((defs[multiName] || {})[o] ? ": " + defs[multiName][o] : ""))}">${esc(labelOf(o))}<kbd>${i + 1}</kbd></button>`).join("")}</div>` : "";
  const extraChipsHtml = () => extraMulti.map((k) => `
      <div class="muted" style="font-size:.9rem;margin-top:.6rem">${esc(fieldsCfg[k].label)}${fieldsCfg[k].help ? ` — ${esc(fieldsCfg[k].help)}` : ""}</div>
      <div class="chips" data-field="${esc(k)}">${fieldsCfg[k].options.map((o) => `<button class="chip small" data-o="${esc(o)}">${esc(o)}</button>`).join("")}</div>`).join("");
  const noteHtml = () => `<textarea id="note" placeholder="Note (optional)">${esc(st.note)}</textarea>
      <div class="nav2"><button id="prev">← Previous</button>
        <span class="muted" style="font-size:.85rem">${st.manual ? "i / e / u decide" : "y / n / u answer · Backspace undo"} · Enter saves</span>
        <button id="save" class="primary">Save &amp; next →</button></div>`;

  function render() {
    const box = $("#decide");
    if (st.note !== undefined && $("#note")) st.note = $("#note").value;
    if (st.manual) {
      box.innerHTML = `
        <div class="qrow"><div class="muted" style="font-size:.9rem">Deciding without the tree</div>
          ${tree ? `<button id="towizard" class="linkish">Use the decision tree</button>` : ""}</div>
        <div class="actions">${cfg.options.map((o) => `<button class="dec" data-v="${esc(o.value)}">${esc(o.label)}<kbd>${esc(o.key)}</kbd></button>`).join("")}
          ${cfg.guide ? qmark("include", "Inclusion and exclusion rules") : ""}</div>
        ${prim ? `<label class="muted" style="font-size:.9rem">${esc(prim.label)}</label>
          <select id="primsel"><option value="">—</option>${prim.options.map((o) => `<option value="${esc(o)}">${esc(labelOf(o))}</option>`).join("")}</select>` : ""}
        ${chipsHtml(st.fields[pf])}${extraChipsHtml()}${noteHtml()}`;
      if ($("#primsel")) { $("#primsel").value = st.fields[pf] || ""; $("#primsel").onchange = (e) => { st.fields[pf] = e.target.value || null; render(); }; }
      box.querySelectorAll("button.dec").forEach((b) => b.onclick = () => { st.decision = b.dataset.v; render(); });
      if ($("#towizard")) $("#towizard").onclick = () => { st.manual = false; render(); };
    } else {
      const w = walkTree(tree, st.path);
      const res = w.result;
      if (res) {
        st.decision = res.decision;
        if (res.decision === "include") st.fields[pf] = res.primary; else st.fields[pf] = null;
      } else st.decision = null;
      if (multiName) st.fields[multiName] = (st.fields[multiName] || []).filter((s) => s !== st.fields[pf]);
      const steps = w.answered.map(({ node, ans }) => `<div class="step"><span class="qid">${esc(node.id)}</span>
          <span class="q">${esc(node.q)}</span><span class="ans ${ans}">${ANS_LABEL[ans]}</span>
          ${locked ? "" : `<button class="linkish" data-edit="${esc(node.id)}">change</button>`}</div>`).join("");
      const cur = w.current ? `<div class="ask"><div class="qhead"><span class="qid">${esc(w.current.id)}</span>
          <span class="th">${esc(w.current.q)}</span></div>
          ${w.group && w.current === w.group.questions[0] ? `<div class="help">${esc(w.group.questions.map((x) => x.id).join(", "))} are asked in order until one is Yes; all No excludes.</div>` : ""}
          ${w.current.help ? `<div class="help">${esc(w.current.help)}</div>` : ""}
          ${w.current.list ? listHtml(cfg, w.current.list) : ""}
          <div class="actions"><button class="ansb" data-a="yes">Yes<kbd>y</kbd></button><button class="ansb" data-a="no">No<kbd>n</kbd></button>
          ${w.phase === "inclusion" ? `<button class="ansb" data-a="unclear">Unclear<kbd>u</kbd></button>` : ""}
          ${cfg.guide ? qmark(w.phase === "inclusion" ? "include" : "tree", w.phase === "inclusion" ? "Inclusion rules" : "Stage tree") : ""}</div></div>` : "";
      const out = res ? `<div class="result ${res.decision}"><b>${esc(cfg.options.find((o) => o.value === res.decision)?.label || res.decision)}</b>
          ${res.decision === "include" ? ` · primary stage: <b>${esc(labelOf(res.primary))}</b>` : res.reason ? ` · ${esc(res.reason)}` : ""}</div>` : "";
      box.innerHTML = `
        <div class="qrow"><div class="muted" style="font-size:.9rem">Decision tree</div>
          <button id="tomanual" class="linkish">Decide without the tree</button></div>
        <div class="steps">${steps}</div>${cur}${out}
        ${res && res.decision === "include" ? chipsHtml(st.fields[pf]) : ""}${res ? extraChipsHtml() : ""}
        ${res ? noteHtml() : `<div class="nav2"><button id="prev">← Previous</button>
          <span class="muted" style="font-size:.85rem">y / n / u answer · Backspace undo</span><span></span></div>`}`;
      box.querySelectorAll("button.ansb").forEach((b) => b.onclick = () => answer(b.dataset.a));
      box.querySelectorAll("[data-edit]").forEach((b) => b.onclick = () => editFrom(b.dataset.edit));
      $("#tomanual").onclick = () => { st.manual = true; st.path = {}; render(); };
    }
    box.querySelectorAll("button.dec").forEach((b) => b.classList.toggle("sel", b.dataset.v === st.decision));
    box.querySelectorAll(".chips").forEach((c) => c.querySelectorAll(".chip").forEach((b) => {
      b.classList.toggle("sel", (st.fields[c.dataset.field] || []).includes(b.dataset.o));
      b.onclick = () => toggle(c.dataset.field, b.dataset.o);
    }));
    if ($("#save")) $("#save").onclick = save;
    if ($("#prev")) $("#prev").onclick = () => idx > 0 && go(cfg.order[idx - 1]);
    wireQmarks();
  }
  const order = () => treeQuestions(tree).map((n) => n.id);
  function answer(a) {
    const w = walkTree(tree, st.path);
    if (!w.current || locked) return;
    if (a === "unclear" && w.phase !== "inclusion") return;
    st.path[w.current.id] = a;
    render();
  }
  function editFrom(id) {
    const ids = order(); const i = ids.indexOf(id);
    ids.slice(i).forEach((k) => delete st.path[k]);
    render();
  }
  function undo() {
    const w = walkTree(tree, st.path);
    const last = w.answered[w.answered.length - 1];
    if (last) editFrom(last.node.id);
  }
  function toggle(field, o) {
    if (o === st.fields[pf]) return;
    const cur = new Set(st.fields[field] || []); cur.has(o) ? cur.delete(o) : cur.add(o);
    st.fields[field] = [...cur]; render();
  }
  async function save() {
    if (locked) return go(cfg.order[(idx + 1) % cfg.total]);
    if (!st.decision) return toast(st.manual ? "Choose a decision first" : "Answer the tree first");
    if ($("#note")) st.note = $("#note").value;
    const body = { decision: st.decision, fields: st.fields, note: st.note };
    if (!st.manual) body.path = st.path;
    try {
      await api("PUT", `/api/queues/${q}/records/${encodeURIComponent(rec.id)}/decision`, body);
      toast("Saved");
      const nxt = (await api("GET", `/api/queues/${q}/next?after=${encodeURIComponent(rec.id)}`)).record;
      location.hash = nxt ? `#/q/${q}/screen/${encodeURIComponent(nxt.id)}` : `#/q/${q}/screen`;
    } catch (e) { toast(e.message); }
  }
  document.onkeydown = (e) => {
    if (!$("#help").hidden) return;
    if (e.target.tagName === "TEXTAREA" || e.target.tagName === "SELECT" || e.metaKey || e.ctrlKey || e.altKey) {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) save();
      return;
    }
    const k = e.key.toLowerCase();
    if (st.manual) {
      const opt = cfg.options.find((o) => o.key === k);
      if (opt) { st.decision = opt.value; render(); return; }
    } else {
      if (k === "y") return answer("yes");
      if (k === "n") return answer("no");
      if (k === "u") return answer("unclear");
      if (e.key === "Backspace") { e.preventDefault(); return undo(); }
    }
    if (multi && /^[1-9]$/.test(e.key) && (st.manual || st.decision === "include")) {
      const o = multi.options[Number(e.key) - 1]; if (o) toggle(multiName, o); return;
    }
    if (e.key === "Enter") { e.preventDefault(); save(); }
    if (e.key === "ArrowLeft" && idx > 0) go(cfg.order[idx - 1]);
  };
  render();
  history.replaceState(null, "", `#/q/${q}/screen/${encodeURIComponent(rec.id)}`);
}

/* ---------------- reconciliation (admin) ---------------- */
async function viewReconcile(q) {
  const filter = store.get("recFilter") || "disagree";
  if ((await api("GET", `/api/queues/${q}`)).kind === "extraction") return viewExtractReconcile(q);
  const [cfg, data] = await Promise.all([api("GET", `/api/queues/${q}`), api("GET", `/api/queues/${q}/reconcile?filter=${filter}`)]);
  setGuide(cfg.guide);
  const F = cfg.fields || {};
  const fname = Object.keys(F).find((k) => F[k].type === "multi");
  const pf = Object.keys(F).find((k) => F[k].type === "single");
  const lab = (code) => (F[pf]?.labels || F[fname]?.labels || {})[code] || code;
  const fv = (d) => {
    const p = pf && d?.fields?.[pf] ? ` <b>${esc(d.fields[pf])}</b>` : "";
    const m = fname && d?.fields?.[fname]?.length ? ` <span class="muted">+ ${esc(d.fields[fname].join(", "))}</span>` : "";
    return p + m;
  };
  const pathStr = (d) => d?.path ? `<span class="path">${Object.entries(d.path).map(([k, v]) => `${esc(k)}&nbsp;${esc(v[0].toUpperCase())}`).join(" · ")}</span>` : `<span class="muted">no tree</span>`;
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
        <div class="qrow"><p class="title">${esc(it.record.title)}</p><span><span class="tag ${it.status}">${it.status}</span>${it.status === "agree" && it.fields_differ ? ` <span class="tag unsure">stages differ</span>` : ""}${it.ai_disagrees ? ` <span class="tag unsure">AI differs</span>` : ""}</span></div>
        <div class="meta">${[it.record.year, it.record.venue].filter(Boolean).map(esc).join(" · ")}
          ${it.record.doi ? ` · <a href="https://doi.org/${esc(it.record.doi)}" target="_blank" rel="noopener">${esc(it.record.doi)}</a>` : ""}</div>
        <details><summary class="muted">Abstract</summary><div class="abstract">${esc(it.record.abstract || "—")}</div></details>
        <table style="margin:.6rem 0"><tr><th>Who</th><th>Decision</th><th>Tree path</th><th>Note</th></tr>
          ${it.decisions.map((d) => `<tr><td>${esc(d.reviewer)}${d.ai ? ` <span class="tag">AI rater</span>` : ""}</td><td><span class="tag ${esc(d.decision)}">${esc(d.decision)}</span>${fv(d)}</td><td>${pathStr(d)}</td><td>${esc(d.note)}</td></tr>`).join("")}
          ${it.final ? `<tr><td><b>Final</b> (${esc(it.final.by)})</td><td><span class="tag ${esc(it.final.decision)}">${esc(it.final.decision)}</span>${fv(it.final)}</td><td></td><td>${esc(it.final.note)}</td></tr>` : ""}
        </table>
        <div class="grid2">
          <div><select class="fdec">${cfg.options.map((o) => `<option value="${esc(o.value)}">${esc(o.label)}</option>`).join("")}</select></div>
          <div><input class="fnote" placeholder="Reason for the final decision"></div>
        </div>
        ${pf ? `<div style="margin-top:.5rem"><label class="muted" style="font-size:.9rem">${esc(F[pf].label)}</label>
          <select class="fprim"><option value="">—</option>${F[pf].options.map((o) => `<option value="${esc(o)}">${esc(lab(o))}</option>`).join("")}</select></div>` : ""}
        ${fname ? `<div class="muted" style="font-size:.9rem;margin-top:.5rem">${esc(F[fname].label)}</div><div class="chips fchips">${F[fname].options.map((o) => `<button class="chip" data-o="${esc(o)}">${esc(lab(o))}</button>`).join("")}</div>` : ""}
        <button class="primary fsave">Save final decision</button>
      </div>`).join("") || `<p class="muted">Nothing to show.</p>`}`;
  $("#flt").onchange = (e) => { store.set("recFilter", e.target.value); viewReconcile(q); };
  document.querySelectorAll("[data-n]").forEach((card) => {
    const it = data.items[Number(card.dataset.n)];
    const hum = it.decisions.filter((d) => !d.ai);
    const seed = it.final || hum[0] || it.decisions[0];
    card.querySelector(".fdec").value = seed.decision;
    card.querySelector(".fnote").value = it.final?.note || "";
    if (pf) card.querySelector(".fprim").value = seed.fields?.[pf] || "";
    const chosen = new Set((fname && seed.fields?.[fname]) || []);
    if (!it.final && fname) hum.forEach((d) => (d.fields?.[fname] || []).forEach((s) => chosen.add(s)));
    if (pf) {
      const sync = () => { const v = card.querySelector(".fprim").value; chosen.delete(v);
        card.querySelectorAll(".fchips .chip").forEach((b) => { b.disabled = b.dataset.o === v; b.classList.toggle("sel", chosen.has(b.dataset.o)); }); };
      card.querySelector(".fprim").addEventListener("change", sync); setTimeout(sync);
    }
    card.querySelectorAll(".fchips .chip").forEach((b) => {
      b.classList.toggle("sel", chosen.has(b.dataset.o));
      b.onclick = () => { chosen.has(b.dataset.o) ? chosen.delete(b.dataset.o) : chosen.add(b.dataset.o); b.classList.toggle("sel"); };
    });
    card.querySelector(".fsave").onclick = async () => {
      try {
        await api("PUT", `/api/queues/${q}/records/${encodeURIComponent(it.record.id)}/final`, {
          decision: card.querySelector(".fdec").value,
          fields: { ...(fname ? { [fname]: [...chosen].filter((x) => !pf || x !== card.querySelector(".fprim").value) } : {}),
                    ...(pf ? { [pf]: card.querySelector(".fprim").value || null } : {}) },
          note: card.querySelector(".fnote").value });
        toast("Final decision saved"); viewReconcile(q);
      } catch (e) { toast(e.message); }
    };
  });
  const bulk = $("#bulk");
  if (bulk) bulk.onclick = async () => {
    bulk.disabled = true;
    for (const it of agreeIdentical) {
      const d = it.decisions.find((x) => !x.ai);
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
      <h2>Between raters (Cohen's κ)</h2>
      <p class="muted">${s.ai_raters.length ? `AI raters: ${s.ai_raters.map(esc).join(", ")}. They never count towards the required human decisions.` : ""}</p>
      <table><tr><th>Pair</th><th>n</th><th>Agreement (Wilson 95%)</th><th>κ (approx. 95%)</th></tr>
        ${s.pairwise_cohen.map((p) => `<tr><td>${esc(p.a)} × ${esc(p.b)}${p.involves_ai ? ` <span class="tag">AI</span>` : ""}</td><td>${p.n}</td><td>${p.agreement} (${ci(p.agreement_ci95_wilson)})</td><td>${p.kappa} (${ci(p.kappa_ci95_approx)})</td></tr>`).join("") || `<tr><td colspan="4" class="muted">Needs two reviewers with common records.</td></tr>`}</table>
      ${s.by_question && s.by_question.length ? `<h2>By question of the decision tree (Cohen's κ)</h2>
      <p class="muted">Each pair's agreement on each question, over the records where both answered it, and on the primary stage.</p>
      <table><tr><th>Question</th><th>Pair</th><th>n</th><th>Agreement</th><th>κ</th></tr>
        ${s.by_question.map((r) => `<tr><td title="${esc((s.questions || {})[r.question] || "")}">${esc(r.question)}</td><td>${esc(r.a)} × ${esc(r.b)}</td><td>${r.n}</td><td>${r.agreement}</td><td>${r.kappa}</td></tr>`).join("")}</table>` : ""}
      <p class="muted">Fleiss' κ, human reviewers: ${s.fleiss_humans ? `${s.fleiss_humans.kappa} (n=${s.fleiss_humans.n}, ${s.fleiss_humans.raters} raters)` : "—"}
        · all raters including AI: ${s.fleiss_all_raters ? `${s.fleiss_all_raters.kappa} (n=${s.fleiss_all_raters.n}, ${s.fleiss_all_raters.raters} raters)` : "—"}</p>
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
  } catch (e) {
    $("#view").innerHTML = `<div class="card">Could not start: ${esc(e.message)}
      <p><button id="startout">Sign out and sign in with another account</button></p></div>`;
    $("#startout").onclick = () => auth.logout();
  }
})();
