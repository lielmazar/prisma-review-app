/* Study pages: research progress (home), study records, outcomes, and the extraction forms.
   Loaded after app.js; uses its helpers ($, esc, api, toast, ME, setGuide). */
"use strict";

const STATUS_LABEL = { "done": "Done", "in progress": "In progress", "not started": "Not started", "ongoing": "Ongoing" };
const pct = (d, t) => (t ? Math.min(100, Math.round((100 * d) / t)) : 0);
let SCHEMA = null;
async function schema() { return SCHEMA || (SCHEMA = await api("GET", "/api/study/schema")); }

/* ---------------- home: research progress, as the work plan's timeline ---------------- */
const ACTOR = { human: "Human", script: "Script", ai: "AI" };
const money = (v) => (v == null ? "—" : `US$${Number(v).toLocaleString("en-US", { maximumFractionDigits: v < 10 ? 2 : 0 })}`);
function barStyle(actors) {
  if (actors.length === 1) return `background:var(--${actors[0]})`;
  const [a, b] = actors;
  return `background:repeating-linear-gradient(135deg,var(--${a}) 0 7px,var(--${b}) 7px 14px)`;
}

const AUTO_LABEL = { done: "done", running: "running", waiting: "waiting", ready: "ready to run", failed: "failed" };
function factInput(f, p) {
  const id = `fact_${f.name}`;
  if (f.type === "bool") return `<label class="check"><input type="checkbox" id="${id}" ${f.value ? "checked" : ""}> ${esc(f.label)}</label>`;
  if (f.name === "prompt_final") return `<label for="${id}">${esc(f.label)}</label> <select id="${id}"><option value=""></option>${
    p.prompt_versions.map((v) => `<option ${v === f.value ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>`;
  const t = { date: "date", int: "number", number: "number", url: "url" }[f.type] || "text";
  return `<label for="${id}">${esc(f.label)}</label> <input id="${id}" type="${t}" ${f.type === "number" ? 'step="any"' : ""} value="${esc(f.value ?? "")}">`;
}

async function viewHome() {
  const [p, qs, au] = await Promise.all([api("GET", "/api/study/plan"), api("GET", "/api/queues"), api("GET", "/api/auto").catch(() => ({ tasks: [] }))]);
  const autoBy = {};
  (au.tasks || []).forEach((t) => (autoBy[t.item] = autoBy[t.item] || []).push(t));
  const autoTag = (s) => {
    if (!s.auto) return "";
    const ts = autoBy[s.id] || [];
    const st = ["running", "failed", "ready"].find((x) => ts.some((t) => t.state === x));
    return st ? `<span class="autotag ${st}" title="A pipeline command a researcher runs from here">${st === "ready" ? "▶ ready to run" : st}</span>` : "";
  };
  const next = p.steps.filter((s) => s.status === "in progress").concat(
    p.steps.filter((s) => s.status === "not started" && s.after.every((a) => p.steps.find((x) => x.id === a).status === "done"))).slice(0, 4);
  const ready = p.paper.filter((x) => x.ready).length;
  const mine = qs.filter((q) => q.total && q.open_to_me && !q.locked);
  const byId = Object.fromEntries(p.steps.map((s) => [s.id, s]));
  const crit = new Set(p.critical_path);
  const W = (n) => `${(100 * n) / p.columns}%`;
  const row = (s) => `
    <div class="grow ${crit.has(s.id) ? "crit" : ""}" data-id="${esc(s.id)}" tabindex="0" role="button" aria-expanded="false">
      <div class="glabel"><span class="dot ${s.status.replace(" ", "-")}" title="${esc(STATUS_LABEL[s.status])}"></span>
        <span class="gtitle">${esc(s.title)}</span>
        <span class="actors">${s.actors.map((a) => `<span class="actor ${a}">${ACTOR[a]}</span>`).join("")}</span>${autoTag(s)}</div>
      <div class="gtrack" style="--col:${100 / p.columns}%">
        <div class="gbar" style="left:${W(s.start)};width:${W(s.end - s.start)};${barStyle(s.actors)};--f:${s.status === "done" ? 100 : s.total ? pct(s.done, s.total) : 0}%"
          title="${esc(STATUS_LABEL[s.status])}${s.total ? ` · ${s.done} of ${s.total}` : ""}"></div>
        ${s.cost ? `<span class="gcost" style="left:calc(${W(s.end)} + 4px)">${esc(s.cost.label)}${s.spent_usd ? ` · spent ${money(s.spent_usd)}` : ""}</span>` : ""}
      </div>
    </div>
    <div class="gdetail" id="gd-${esc(s.id)}" hidden>
      <div><b>${esc(STATUS_LABEL[s.status])}</b>${s.total ? ` · ${s.done} of ${s.total}` : ""} · ${esc(s.detail)}</div>
      <div><span class="muted">How:</span> <code>${esc(s.how)}</code></div>
      ${s.after.length ? `<div><span class="muted">Waits for:</span> ${s.after.map((a) => esc(byId[a].title)).join("; ")}</div>` : ""}
      ${s.cost ? `<div><span class="muted">Estimated AI cost:</span> ${esc(s.cost.label)}${s.spent_usd ? ` · spent so far ${money(s.spent_usd)}` : ""}</div>` : ""}
      ${s.last_job ? `<div><span class="muted">Last run:</span> <code>${esc(s.last_job.command)}</code> · ${esc(s.last_job.status)} ·
        ${esc((s.last_job.finished || s.last_job.started || "").replace("T", " ").slice(0, 16))} UTC${s.last_job.summary ? ` · ${esc(s.last_job.summary)}` : ""}</div>` : ""}
      <div><span class="muted">Feeds the paper:</span> ${s.paper.filter((x) => x !== "—").map((x) => `<span class="tag">§ ${esc(x)}</span>`).join(" ") || "—"}</div>
      ${s.auto && !autoBy[s.id] ? `<div class="autobox muted">Run from here: its commands appear once the models are recorded, and become ready when what they wait for is done${s.actors.includes("ai") ? " and the cost cap is recorded" : ""}.</div>` : ""}
      ${autoBy[s.id] ? `<div class="autobox"><div class="muted">Run from here: a command becomes ready when what it waits for is done${s.actors.includes("ai") ? " and the cost cap is recorded" : ""}.</div>
        ${autoBy[s.id].map((t) => `<div class="autorow"><code>${esc(t.title)}</code> <span class="tag auto-${esc(t.state)}">${esc(AUTO_LABEL[t.state] || t.state)}</span>
          <span class="small">${esc(t.why || "")}${t.last && t.last.log ? ` · <a href="${esc(t.last.log)}" target="_blank" rel="noopener">log</a>` : ""}${t.last && t.last.error ? ` · ${esc(t.last.error)}` : ""}</span>
          ${["ready", "failed"].includes(t.state) ? `<button class="small primary" data-run="${esc(t.key)}">${t.state === "failed" ? "Run again" : "Run"}</button>` : ""}</div>`).join("")}</div>` : ""}
      ${["lock", "freeze", "outcomes", "deposit"].includes(s.id) ? `<div><a href="#" data-files="${esc(s.id)}">Files</a> <span class="files" id="files-${esc(s.id)}"></span></div>` : ""}
      ${s.facts.length ? `<form class="facts" data-item="${esc(s.id)}">${s.facts.map((f) => `<span>${factInput(f, p)}</span>`).join(" ")}
        <button class="primary small" type="submit">Save</button></form>` : ""}
    </div>`;
  $("#view").innerHTML = `
    <div class="qrow"><div><h1 style="margin-bottom:.2rem">Research progress</h1>
      <div class="muted">LLM-guided PRISMA review on OpenAlex · for Renewable and Sustainable Energy Reviews
        ${p.settings.paper_url ? ` · <a href="${esc(p.settings.paper_url)}" target="_blank" rel="noopener">Paper draft</a>` : ""}</div></div>
      </div>
    <div class="summary">
      <div class="big"><b>${p.done_steps}</b> of ${p.counted_steps} work items done
        <div class="bar thick"><span style="width:${pct(p.done_steps, p.counted_steps)}%"></span></div></div>
      <div class="big"><b>${ready}</b> of ${p.paper.length} paper sections have their inputs
        <div class="bar thick"><span style="width:${pct(ready, p.paper.length)}%"></span></div></div>
      <div><div class="muted small">AI cost</div><div>estimate ${esc(p.cost_total.label)}</div>
        <div class="small">spent ${money(p.spent_usd)} · cap ${money(p.cost_cap_usd)}</div>
        <div class="muted small">pool of ${Number(p.pool || p.assumptions.pool).toLocaleString("en-US")} records${p.pool ? "" : " (drafted filter, not yet run)"}</div>
        <div class="muted small">pipeline: ${(au.tasks || []).filter((t) => t.state === "ready").length} ready to run · ${(au.tasks || []).filter((t) => t.state === "running").length} running</div></div>
    </div>
    <div class="card"><div class="muted small">Next</div>${next.map((s) => `<div>• ${esc(s.title)} <span class="actors">${s.actors.map((a) => `<span class="actor ${a}">${ACTOR[a]}</span>`).join("")}</span></div>`).join("") || "Nothing left"}</div>
    ${(au.tasks || []).some((t) => ["ready", "failed"].includes(t.state)) ? `<div class="card"><div class="small muted">Ready to run</div>${(au.tasks || []).filter((t) => ["ready", "failed"].includes(t.state)).map((t) =>
      `<div class="qrow" style="margin-top:.4rem"><span>${esc(p.steps.find((x) => x.id === t.item).title)} · <code>${esc(t.title)}</code>${t.state === "failed" ? ` <span class="tag auto-failed">last run failed</span>` : ""}</span>
        <button class="primary small" data-run="${esc(t.key)}">${t.state === "failed" ? "Run again" : "Run"}</button></div>`).join("")}</div>` : ""}
    ${mine.length ? `<div class="card"><div class="small muted">Your screening</div>${mine.map((q) =>
      `<div class="qrow" style="margin-top:.4rem"><span>${esc(q.title)} — you decided ${q.mine_done}; ${q.open_to_me} still open to you</span>
        <button class="primary" onclick="location.hash='#/q/${q.id}/screen'">Continue</button></div>`).join("")}</div>` : ""}
    <h2>Work plan</h2>
    <div class="card gantt">
      <div class="glegend"><span class="actor human">Human</span> <span class="actor script">Script</span> <span class="actor ai">AI</span> <span class="autotag ready">▶ ready to run</span>
        <span class="muted small">· ready to run: open the row and press Run · bars that share a column can run in parallel · no dates · the filled part is done ·
        <span class="critkey"></span> critical path · click a row for how to do it</span></div>
      ${p.phases.map((ph) => `<div class="gphase">${esc(ph)}</div>${p.steps.filter((s) => s.phase === ph).map(row).join("")}`).join("")}
      <div class="muted small" style="margin-top:.6rem">AI cost estimates: list prices of 12 Dec 2026 for a proprietary model through a batch
        service with the prompt cached (Claude Sonnet 5.5) and an open-weight model on Amazon Bedrock (Qwen3 Next 80B to DeepSeek v3.2);
        about ${p.assumptions.prompt_tokens.toLocaleString("en-US")} prompt tokens, ${p.assumptions.record_tokens} per abstract,
        ${p.assumptions.fulltext_tokens.toLocaleString("en-US")} per full text, ${p.assumptions.repeats} repeats. Screening grows with the pool.</div>
    </div>
    <h2>Paper sections and what they wait for</h2>
    <div class="card"><table><tr><th>Section</th><th>Status</th><th>Waits for</th></tr>
      ${p.paper.map((x) => `<tr><td>${esc(x.section)}</td><td>${x.ready ? `<span class="tag include">inputs ready</span>` : `<span class="tag unsure">placeholder</span>`}</td>
        <td class="small">${x.waiting_for.map(esc).join("; ") || "—"}</td></tr>`).join("")}</table></div>
    ${p.connectors && p.connectors.results ? `<h2>Connectors</h2><div class="card small">${Object.entries(p.connectors.results).map(([k, v]) =>
      `<div><span class="tag ${v.ok ? "include" : "exclude"}">${v.ok ? "works" : "failing"}</span> ${esc(k)} <span class="muted">${esc(v.detail)}</span></div>`).join("")}
      <div class="muted">Checked ${esc(p.connectors.checked.replace("T", " ").slice(0, 16))} UTC with <code>python -m pipeline check</code></div></div>` : ""}
    <p class="muted small">Updated ${esc(p.updated.replace("T", " ").slice(0, 16))} UTC. Counts come from the stored decisions, study records and pipeline job log; nobody's decisions are shown here.</p>`;
  document.querySelectorAll(".grow").forEach((r) => {
    const toggle = () => { const d = $(`#gd-${r.dataset.id}`); d.hidden = !d.hidden; r.setAttribute("aria-expanded", String(!d.hidden)); };
    r.onclick = toggle;
    r.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } };
  });
  document.querySelectorAll(".gdetail form.facts").forEach((f) => f.onsubmit = async (e) => {
    e.preventDefault();
    const step = p.steps.find((x) => x.id === f.dataset.item), vals = {};
    step.facts.forEach((x) => { const el = $(`#fact_${x.name}`); vals[x.name] = x.type === "bool" ? el.checked : el.value; });
    try { await api("PUT", "/api/study/settings", vals); toast("Saved"); viewHome(); } catch (err) { toast(err.message); }
  });
  document.querySelectorAll("[data-run]").forEach((b) => b.onclick = async (e) => {
    e.stopPropagation();
    b.disabled = true;
    try { await api("PUT", `/api/auto/${b.dataset.run}/run`, {}); toast("Started; it shows as running"); viewHome(); } catch (err) { toast(err.message); b.disabled = false; }
  });
  document.querySelectorAll("[data-files]").forEach((a) => a.onclick = async (e) => {
    e.preventDefault();
    const fs = await api("GET", `/api/files?item=${a.dataset.files}`);
    $(`#files-${a.dataset.files}`).innerHTML = fs.length ? fs.map((f) => f.url ? `<a href="${esc(f.url)}">${esc(f.name)}</a>` : esc(f.name)).join(" · ") : "none yet";
  });
}

/* ---------------- generic form in the dialog ---------------- */
function fieldHtml(f, v) {
  const id = `f_${f.name}`;
  const lab = `<label for="${id}">${esc(f.label)}${f.required ? " *" : ""}</label>`;
  if (f.type === "longtext") return `${lab}<textarea id="${id}" rows="4">${esc(v ?? "")}</textarea>`;
  if (f.type === "bool") return `<label class="check"><input type="checkbox" id="${id}" ${v ? "checked" : ""}> ${esc(f.label)}</label>`;
  if (f.type === "choice") return `${lab}<select id="${id}"><option value=""></option>${Object.entries(f.options).map(([k, l]) =>
    `<option value="${esc(k)}" ${k === v ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
  if (f.type && f.type.startsWith("ref:")) return `${lab}<select id="${id}" data-ref="${esc(f.type.slice(4))}" data-v="${esc(v ?? "")}"><option value=""></option></select>`;
  const t = { date: "date", int: "number", number: "number", url: "url" }[f.type] || "text";
  return `${lab}<input id="${id}" type="${t}" ${f.type === "number" ? 'step="any"' : ""} value="${esc(v ?? "")}">`;
}
async function openForm(title, fields, cur, onSave) {
  const box = $("#help");
  $("#help-title").textContent = title;
  $("#help-src").textContent = "";
  $("#help-nav").innerHTML = "";
  $("#help-card").innerHTML = `<form id="sform" class="sform">${fields.map((f) => `<div>${fieldHtml(f, (cur || {})[f.name])}</div>`).join("")}
    <div class="nav2"><span class="muted small">* required</span><button class="primary" type="submit">Save</button></div></form>`;
  for (const sel of document.querySelectorAll("#sform select[data-ref]")) {
    const items = await api("GET", `/api/study/c/${sel.dataset.ref}`);
    sel.innerHTML += items.map((it) => `<option value="${esc(it.id)}" ${it.id === sel.dataset.v ? "selected" : ""}>${esc(itemLabel(sel.dataset.ref, it))}</option>`).join("");
  }
  box.classList.add("form");
  box.hidden = false;
  $("#sform").onsubmit = async (e) => {
    e.preventDefault();
    const vals = {};
    fields.forEach((f) => { const el = $(`#f_${f.name}`); vals[f.name] = f.type === "bool" ? el.checked : el.value; });
    try { await onSave(vals); box.hidden = true; } catch (err) { toast(err.message); }
  };
}
function itemLabel(c, it) {
  if (c === "models") return `${it.name} ${it.version_id}`;
  if (c === "prompt_versions") return `${it.kind || "screening"} ${it.version}${it.frozen ? " (frozen)" : ""}`;
  if (c === "model_runs") return `${it.strategy} · ${it.model} · repeat ${it.repeat}`;
  return it.title || it.name || it.id;
}

/* ---------------- study records ---------------- */
const TABS = ["search_runs", "models", "prompt_versions", "model_runs", "nominations", "claims", "decision_log", "deviations"];
async function viewStudy(tab) {
  tab = TABS.includes(tab) ? tab : "search_runs";
  const sc = await schema();
  const spec = sc.collections[tab];
  const [rows, split, locks] = await Promise.all([api("GET", `/api/study/c/${tab}`), api("GET", "/api/study/split"), api("GET", "/api/study/locks")]);
  const canWrite = true;
  const shown = spec.fields.filter((f) => f.type !== "longtext" || ["claim", "text", "change"].includes(f.name)).slice(0, 6);
  const cell = (f, v) => {
    if (v == null || v === "") return "";
    if (f.type === "choice") return esc(f.options[v] || v);
    if (f.type === "bool") return v ? "yes" : "";
    return esc(String(v).length > 90 ? String(v).slice(0, 90) + "…" : v);
  };
  $("#view").innerHTML = `
    <h1>Study records</h1>
    <div class="tabs">${TABS.map((t) => `<a href="#/study/${t}" class="${t === tab ? "sel" : ""}">${esc(sc.collections[t].label)}</a>`).join("")}
      <a href="#/study/split" class="${tab === "split" ? "sel" : ""}">Split and lock</a></div>
    <div class="card">
      <div class="qrow"><div class="muted small">${rows.length} records · ${"researchers add and edit"} · every change is logged</div>
        ${canWrite ? `<button class="primary" id="add">Add</button>` : ""}</div>
      <table><tr>${shown.map((f) => `<th>${esc(f.label)}</th>`).join("")}<th></th></tr>
        ${rows.map((r, i) => `<tr>${shown.map((f) => `<td>${cell(f, r[f.name])}</td>`).join("")}
          <td class="small">${tab === "search_runs" ? `<a href="#" data-ids="${i}">IDs${r.n_ids ? ` (${r.n_ids})` : ""}</a> · ` : ""}
            ${tab === "model_runs" ? `<a href="#" data-out="${i}">Outputs${r.outputs ? " ✓" : ""}</a> · ` : ""}
            ${tab === "prompt_versions" && r.sha256 ? `<span class="path" title="SHA-256">${esc(r.sha256.slice(0, 10))}</span> · ` : ""}
            ${canWrite ? `<a href="#" data-edit="${i}">Edit</a>` : ""}</td></tr>`).join("") || `<tr><td colspan="${shown.length + 1}" class="muted">None yet.</td></tr>`}
      </table></div>
    <p class="muted small">${esc(STUDY_HELP[tab] || "")}</p>`;
  const save = (id) => async (vals) => { await api("PUT", `/api/study/c/${tab}/${id}`, vals); toast("Saved"); viewStudy(tab); };
  if ($("#add")) $("#add").onclick = () => openForm(`Add: ${spec.label}`, spec.fields, {}, save("new"));
  document.querySelectorAll("[data-edit]").forEach((a) => a.onclick = (e) => { e.preventDefault(); const r = rows[+a.dataset.edit]; openForm(`Edit: ${spec.label}`, spec.fields, r, save(r.id)); });
  document.querySelectorAll("[data-ids]").forEach((a) => a.onclick = (e) => { e.preventDefault(); uploadFile(`Work IDs for this search run`, "One OpenAlex ID or DOI per line, or a JSON list.",
    async (text) => { const ids = parseIds(text); const r = await api("PUT", `/api/study/c/search_runs/${rows[+a.dataset.ids].id}/ids`, { ids }); toast(`${r.n} IDs stored`); viewStudy(tab); }); });
  document.querySelectorAll("[data-out]").forEach((a) => a.onclick = (e) => { e.preventDefault(); uploadFile(`Outputs of this model run`,
    'JSON: {"screening": {"ts-00001": "include", ...}, "included": ["W123", "10.1016/..."], "extraction": {"ex-001": {"fuel": "...", ...}}}',
    async (text) => { const r = await api("PUT", `/api/study/c/model_runs/${rows[+a.dataset.out].id}/outputs`, JSON.parse(text)); toast(`Stored: ${r.screening} decisions, ${r.included} included, ${r.extraction} extractions`); viewStudy(tab); }); });
}
const STUDY_HELP = {
  search_runs: "One record per strategy run (strategy 5 once per model). Attach the retrieved OpenAlex IDs so the samples can be drawn and recall computed. Mark re-runs three months later as re-runs.",
  models: "The models under test (one proprietary, one open weights), the embedding model of strategy 3 (id: embedding), the two non-AI baselines, and any model that also rates the 254 domain reviews. The connection and prices drive the pipeline; keys stay in Secrets Manager or the environment.",
  prompt_versions: "Every version of every prompt and query, pushed from the repository's prompts/ folder (python -m pipeline prompt push). The text is hashed on save; a frozen version cannot be changed.",
  model_runs: "One record per run: 6 strategies × 2 models × 3 repeats, plus the baselines. Attach the run's outputs to compute the outcomes.",
  nominations: "Known studies nominated for stages with fewer than 20 known studies, before any search runs.",
  claims: "A random sample of synthesis claims, checked against the papers they cite.",
  decision_log: "Decisions on the method, in plain words, with their dates.",
  deviations: "Every change to the protocol after the lock, with its reason and expected effect. Reported in Appendix B of the paper.",
};
function parseIds(text) {
  const t = text.trim();
  if (t.startsWith("[")) return JSON.parse(t);
  return t.split(/[\s,;]+/).filter(Boolean);
}
function uploadFile(title, help, onText) {
  $("#help-title").textContent = title; $("#help-nav").innerHTML = ""; $("#help-src").textContent = "";
  $("#help-card").innerHTML = `<p class="muted">${esc(help)}</p><input type="file" id="upf"><p class="muted small">or paste:</p>
    <textarea id="upt" rows="8"></textarea><div class="nav2"><span></span><button class="primary" id="upgo">Store</button></div>`;
  $("#help").classList.add("form");
  $("#help").hidden = false;
  $("#upgo").onclick = async () => {
    try {
      const f = $("#upf").files[0];
      await onText(f ? await f.text() : $("#upt").value);
      $("#help").hidden = true;
    } catch (e) { toast(e.message); }
  };
}

async function viewSplit() {
  const [split, locks, plan] = await Promise.all([api("GET", "/api/study/split"), api("GET", "/api/study/locks"), api("GET", "/api/study/plan")]);
  const sc = await schema();
  const dom = plan.queues["domain-reviews"] || {};
  $("#view").innerHTML = `
    <h1>Study records</h1>
    <div class="tabs">${TABS.map((t) => `<a href="#/study/${t}">${esc(sc.collections[t].label)}</a>`).join("")}<a href="#/study/split" class="sel">Split and lock</a></div>
    <div class="card"><h2 style="margin-top:0">Seed and evaluation split of the confirmed domain reviews</h2>
      ${split.seed !== undefined ? `<p>Drawn on ${esc(split.drawn.slice(0, 10))} by ${esc(split.by)} with seed <b>${split.seed}</b>.</p>
        <table><tr><th>Stage</th><th>Seed reviews</th><th>Evaluation reviews</th></tr>${Object.entries(split.stages).map(([st, v]) =>
          `<tr><td>${esc(sc.stages[st] || st)}</td><td>${v.seed.length}</td><td>${v.evaluation.length}</td></tr>`).join("")}</table>`
      : `<p class="muted">Half of each stage's confirmed reviews become seeds (to build the searches), half evaluation reviews (their cited works become the known studies). It can be drawn once, after all ${dom.records || 254} candidates are reconciled (now ${dom.final || 0}).</p>
        <p class="muted small">Once every candidate is reconciled, draw it here, or run it from its row on the work plan (seed 20261212).</p>
        <div class="qrow"><input id="seed" type="number" placeholder="Seed, e.g. 20261212" style="max-width:16rem"><button class="primary" id="draw">Draw the split</button></div>`}
    </div>
    <div class="card"><h2 style="margin-top:0">Lock of the human reference set</h2>
      <p class="muted">Locking hashes the reconciled labels of all five reference queues, the split and the nominations (SHA-256), and stops any further human decision in those queues. Do it before the prompt sees any test record; it cannot be undone.</p>
      ${locks.length ? `<table><tr><th>Lock</th><th>When</th><th>SHA-256</th><th>Labels</th></tr>${locks.map((l) =>
        `<tr><td>${esc(l.name)}</td><td>${esc(l.locked.slice(0, 16).replace("T", " "))}</td><td class="path">${esc(l.sha256)}</td><td class="small">${Object.entries(l.counts).map(([q, n]) => `${esc(q)} ${n}`).join(" · ")}</td></tr>`).join("")}</table>`
      : `<button id="lock">Lock the reference set</button>`}
    </div>`;
  if ($("#draw")) $("#draw").onclick = async () => {
    try { await api("PUT", "/api/study/split", { seed: $("#seed").value }); toast("Split drawn"); viewSplit(); } catch (e) { toast(e.message); }
  };
  if ($("#lock")) $("#lock").onclick = async () => {
    if (prompt('Type LOCK to lock the reference set. This cannot be undone.') !== "LOCK") return;
    try { const l = await api("PUT", "/api/study/locks/reference", {}); toast(`Locked: ${l.sha256.slice(0, 12)}…`); viewSplit(); } catch (e) { toast(e.message); }
  };
}

/* ---------------- outcomes (admin) ---------------- */
async function viewOutcomes() {
  const o = await api("GET", "/api/study/outcomes");
  const r = (x) => (x && x.value != null ? `${x.value}${x.ci95 ? ` <span class="muted small">(${x.ci95[0]}–${x.ci95[1]})</span>` : ""}` : "—");
  const empty = (msg) => `<p class="muted">${esc(msg)}</p>`;
  $("#view").innerHTML = `
    <h1>Outcomes</h1>
    <p class="muted">Computed live from the model runs' outputs and the reconciled human labels. Proportions with Wilson 95% intervals. A missed study counts ${o.fn_weight} times a false inclusion in the cost-weighted MCC (the MCC of the matrix with false negatives counted ${o.fn_weight} times).</p>
    <h2>Agreement with the human reviewers (question 3)</h2>
    <div class="card"><p class="small muted">Test sample: ${o.test_sample.labelled} reconciled records, ${o.test_sample.include} included; ${o.test_sample.unsure_left_out} left as unsure and not scored.</p>
      ${o.validity.length ? `<table><tr><th>Run</th><th>n</th><th>Sensitivity</th><th>Specificity</th><th>Precision</th><th>MCC</th><th>Cost-weighted MCC</th><th>TP/FP/FN/TN</th></tr>
        ${o.validity.map((v) => `<tr><td>${esc(v.label)}</td><td>${v.n}</td><td>${r(v.sensitivity)}</td><td>${r(v.specificity)}</td><td>${r(v.precision)}</td><td>${v.mcc ?? "—"}</td><td>${v.mcc_cost_weighted ?? "—"}</td><td class="small">${v.tp}/${v.fp}/${v.fn}/${v.tn}</td></tr>`).join("")}</table>` : empty("No run has screening outputs on the test sample yet.")}</div>
    <h2>Model rating test on the 254 candidate reviews</h2>
    <div class="card">${o.rating_test.length ? `<table><tr><th>AI rater</th><th>n</th><th>Agreement</th><th>Cohen's κ</th></tr>${o.rating_test.map((x) =>
      `<tr><td>${esc(x.rater)}</td><td>${x.n ?? 0}</td><td>${x.agreement ?? "—"}</td><td>${x.kappa ?? "—"}</td></tr>`).join("")}</table>
      <p class="small muted">Against the reconciled human decision. Agreement per tree question is on each queue's Agreement page.</p>` : empty("No AI rating on a reconciled review yet.")}</div>
    <h2>Repeatability (question 1)</h2>
    <div class="card">${o.repeatability.length ? `<table><tr><th>Strategy</th><th>Model</th><th>Repeats</th><th>Records</th><th>Fleiss' κ</th><th>Decisions that changed</th><th>Mean Jaccard of included sets</th></tr>
      ${o.repeatability.map((x) => `<tr><td>${esc(x.strategy)}</td><td>${esc(x.model)}</td><td>${x.repeats}</td><td>${x.common_records}</td><td>${x.fleiss ? x.fleiss.kappa : "—"}</td><td>${r(x.changed)}</td><td>${x.jaccard_mean ?? "—"}</td></tr>`).join("")}</table>` : empty("Needs at least two repeats of one strategy and model.")}</div>
    <h2>Recall against the known studies (question 2)</h2>
    <div class="card"><p class="small muted">${o.known.total} known studies: ${Object.entries(o.known.by_stage).map(([k, v]) => `${esc(k)} ${v}`).join(" · ") || "none yet"}.</p>
      ${o.recall_searches.length ? `<h3>Retrieved by each search</h3><table><tr><th>Strategy</th><th>Retrieved</th><th>Recall</th><th>By stage</th></tr>${o.recall_searches.map((x) =>
        `<tr><td>${esc(x.strategy)}${x.rerun ? " (re-run)" : ""}</td><td>${x.retrieved}</td><td>${r(x.overall)}</td><td class="small">${Object.entries(x.by_stage).map(([k, v]) => `${esc(k)} ${v.value ?? "—"}`).join(" · ")}</td></tr>`).join("")}</table>` : ""}
      ${o.recall_runs.length ? `<h3>Included by each run</h3><table><tr><th>Run</th><th>Recall</th><th>By stage</th></tr>${o.recall_runs.map((x) =>
        `<tr><td>${esc(x.label)}</td><td>${r(x.overall)}</td><td class="small">${Object.entries(x.by_stage).map(([k, v]) => `${esc(k)} ${v.value ?? "—"}`).join(" · ")}</td></tr>`).join("")}</table>` : empty("No run has included works yet.")}</div>
    <h2>Extraction accuracy</h2>
    <div class="card">${o.extraction.length ? o.extraction.map((x) => `<h3>${esc(x.label)}</h3><table><tr><th>Field</th><th>Exact match</th></tr>${Object.entries(x.fields).map(([f, v]) =>
      `<tr><td>${esc(f)}</td><td>${r(v)}</td></tr>`).join("")}</table>`).join("") : empty("No run has extraction outputs yet.")}</div>
    <h2>Synthesis claims</h2>
    <div class="card"><p>${o.claims.checked} of ${o.claims.total} claims checked · supported: ${r(o.claims.supported)}
      ${Object.entries(o.claims.by_verdict).map(([k, v]) => ` · ${esc(k)} ${v}`).join("")}</p></div>`;
}

/* ---------------- extraction queues ---------------- */
function extractionForm(cfg, mine) {
  const F = cfg.extract_fields || [];
  const cur = (mine && mine.fields) || {};
  return `${F.map((f) => {
    const v = cur[f.name] || {};
    const input = f.type === "single"
      ? `<select data-f="${esc(f.name)}" class="xv"><option value=""></option>${f.options.map((o) => `<option value="${esc(o)}" ${o === v.value ? "selected" : ""}>${esc((cfg.stage_labels && f.name === "stage" && cfg.stage_labels[o]) || o)}</option>`).join("")}</select>`
      : `<input data-f="${esc(f.name)}" class="xv" value="${esc(v.value || "")}">`;
    return `<div class="xrow"><label>${esc(f.label)}${f.required ? " *" : ""}${f.help ? `<div class="muted small">${esc(f.help)}</div>` : ""}</label>
      <div>${input}<input data-q="${esc(f.name)}" class="xq" placeholder="Passage it comes from" value="${esc(v.quote || "")}"></div></div>`;
  }).join("")}`;
}
function readExtraction(root) {
  const out = {};
  root.querySelectorAll(".xv").forEach((el) => { out[el.dataset.f] = { value: el.value, quote: root.querySelector(`.xq[data-q="${el.dataset.f}"]`).value }; });
  return out;
}
async function viewExtract(q, rid) {
  const cfg = await api("GET", `/api/queues/${q}`);
  let rec, mine = null, locked = false;
  if (rid) ({ record: rec, mine, locked } = await api("GET", `/api/queues/${q}/records/${rid}`));
  else {
    rec = (await api("GET", `/api/queues/${q}/next`)).record;
    if (!rec) { $("#view").innerHTML = `<div class="card"><h1>All ${cfg.total} studies extracted</h1>${cfg.order.length ? `<p><a href="#/q/${q}/screen/${encodeURIComponent(cfg.order[0])}">Revisit from the first</a></p>` : ""}</div>`; return; }
  }
  const idx = cfg.order.indexOf(rec.id);
  const link = rec.doi ? `https://doi.org/${rec.doi}` : rec.url;
  $("#view").innerHTML = `
    <div class="meta">${esc(cfg.title)} · study ${idx + 1} of ${cfg.total} · you have done ${cfg.mine_done}${locked || cfg.locked ? ` · <span class="lock">read-only</span>` : ""}</div>
    <div class="card"><p class="title">${esc(rec.title)}</p>
      <div class="meta">${[rec.year, rec.venue].filter(Boolean).map(esc).join(" · ")}${link ? `${rec.year || rec.venue ? " · " : ""}<a href="${esc(link)}" target="_blank" rel="noopener">open the paper</a>` : ""}</div>
      <details><summary class="muted">Abstract</summary><div class="abstract">${esc(rec.abstract || "—")}</div></details></div>
    <div class="card" id="xbox">${extractionForm(cfg, mine)}
      <textarea id="note" placeholder="Note (optional)">${esc(mine?.note || "")}</textarea>
      <div class="nav2"><button id="prev">← Previous</button><span>${cfg.options.map((o) => `<button class="dec ${mine?.decision === o.value ? "sel" : ""}" data-v="${esc(o.value)}">${esc(o.label)}</button>`).join(" ")}</span></div></div>`;
  const go = (r) => { location.hash = `#/q/${q}/screen/${encodeURIComponent(r)}`; };
  $("#prev").onclick = () => idx > 0 && go(cfg.order[idx - 1]);
  document.querySelectorAll("#xbox .dec").forEach((b) => b.onclick = async () => {
    try {
      await api("PUT", `/api/queues/${q}/records/${encodeURIComponent(rec.id)}/decision`, { decision: b.dataset.v, fields: readExtraction($("#xbox")), note: $("#note").value });
      toast("Saved");
      const nx = await api("GET", `/api/queues/${q}/next?after=${encodeURIComponent(rec.id)}`);
      nx.record ? go(nx.record.id) : route();
    } catch (e) { toast(e.message); }
  });
}
async function viewExtractReconcile(q) {
  const [cfg, data] = await Promise.all([api("GET", `/api/queues/${q}`), api("GET", `/api/queues/${q}/reconcile?filter=open`)]);
  const F = cfg.extract_fields || [];
  $("#view").innerHTML = `<h1>Reconcile — ${esc(cfg.title)}</h1>
    <p class="muted">${data.items.length} studies with both extractions and no final yet · ${data.pending_records} still waiting for two extractions.</p>
    ${data.items.map((it, n) => `<div class="card" data-n="${n}"><p class="title">${esc(it.record.title)}</p>
      <table><tr><th>Field</th>${it.decisions.map((d) => `<th>${esc(d.reviewer)}</th>`).join("")}</tr>
        ${F.map((f) => { const vals = it.decisions.map((d) => (d.fields?.[f.name] || {}).value || ""); const differ = new Set(vals).size > 1;
          return `<tr class="${differ ? "differ" : ""}"><td>${esc(f.label)}</td>${it.decisions.map((d) => { const v = d.fields?.[f.name] || {};
            return `<td>${esc(v.value || "—")}${v.quote ? `<div class="muted small">“${esc(v.quote)}”</div>` : ""}</td>`; }).join("")}</tr>`; }).join("")}</table>
      <h3>Final values</h3><div class="xfinal">${extractionForm(cfg, it.final || it.decisions[0])}</div>
      <div class="nav2"><input class="fnote" placeholder="Reason, where the extractors differed"><button class="primary fsave">Save final</button></div></div>`).join("") || `<p class="muted">Nothing to reconcile.</p>`}`;
  document.querySelectorAll("[data-n]").forEach((card) => {
    const it = data.items[+card.dataset.n];
    card.querySelector(".fsave").onclick = async () => {
      try {
        await api("PUT", `/api/queues/${q}/records/${encodeURIComponent(it.record.id)}/final`,
          { decision: it.decisions[0].decision, fields: readExtraction(card.querySelector(".xfinal")), note: card.querySelector(".fnote").value });
        toast("Final saved"); viewExtractReconcile(q);
      } catch (e) { toast(e.message); }
    };
  });
}
