/* The research protocol: versioned Markdown, read and edited here or through the researchers' MCP endpoint.
   Loaded after app.js; uses its helpers ($, esc, api, toast, CFG). */
"use strict";

/* Markdown to HTML for the protocol: headings, paragraphs, lists (nested by indent), tables, quotes, code, rules,
   **bold**, *italic*, `code` and [links](http…). Everything is escaped first; only http(s) and # links are kept. */
function mdDoc(text) {
  const inline = (s) => {
    const codes = [];
    let h = esc(s).replace(/`([^`]+)`/g, (_, c) => { codes.push(c); return `\u0000${codes.length - 1}\u0000`; });
    h = h.replace(/\\([\\`*_[\]#|>~-])/g, "$1")
      .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
      .replace(/(^|[^*\w])\*(?!\s)(.+?)\*(?!\w)/g, "$1<i>$2</i>")
      .replace(/\[([^\]]+)\]\(((?:https?:\/\/|#)[^)\s]+)\)/g, (_, t, u) => `<a href="${u}" ${u.startsWith("#") ? "" : 'target="_blank" rel="noopener"'}>${t}</a>`);
    return h.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codes[+i]}</code>`);
  };
  const lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
  const out = [];
  let i = 0;
  const isList = (l) => /^\s*([-*+]|\d+[.)])\s+/.test(l);
  while (i < lines.length) {
    const l = lines[i];
    if (!l.trim()) { i++; continue; }
    let m;
    if ((m = l.match(/^(#{1,6})\s+(.*)$/))) { out.push(`<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`); i++; continue; }
    if (/^```/.test(l)) {
      const buf = []; i++;
      while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]);
      i++; out.push(`<pre><code>${esc(buf.join("\n"))}</code></pre>`); continue;
    }
    if (/^\s*([-*_])\s*(\1\s*){2,}$/.test(l)) { out.push("<hr>"); i++; continue; }
    if (/^\s*\|/.test(l) && i + 1 < lines.length && /^\s*\|?\s*:?-{3,}/.test(lines[i + 1])) {
      const cells = (r) => r.trim().replace(/^\||\|$/g, "").split(/(?<!\\)\|/).map((c) => c.trim());
      const head = cells(l); i += 2;
      const rows = [];
      while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(cells(lines[i++]));
      out.push(`<table><tr>${head.map((c) => `<th>${inline(c)}</th>`).join("")}</tr>${rows.map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`).join("")}</table>`);
      continue;
    }
    if (/^>\s?/.test(l)) {
      const buf = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) buf.push(lines[i++].replace(/^>\s?/, ""));
      out.push(`<blockquote>${mdDoc(buf.join("\n"))}</blockquote>`); continue;
    }
    if (isList(l)) {
      const items = [];
      while (i < lines.length && (isList(lines[i]) || (/^\s{2,}\S/.test(lines[i]) && items.length))) {
        const x = lines[i].match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
        if (x) items.push({ ind: x[1].length, ord: /\d/.test(x[2]), text: x[3] });
        else items[items.length - 1].text += " " + lines[i].trim();
        i++;
      }
      const render = (arr, k) => {
        const ind = arr[k].ind, ord = arr[k].ord;
        let html = ord ? "<ol>" : "<ul>";
        while (k < arr.length && arr[k].ind >= ind) {
          if (arr[k].ind > ind) { const [h, nk] = render(arr, k); html = html.replace(/<\/li>$/, "") + h + "</li>"; k = nk; continue; }
          html += `<li>${inline(arr[k].text)}</li>`; k++;
        }
        return [html + (ord ? "</ol>" : "</ul>"), k];
      };
      out.push(render(items, 0)[0]); continue;
    }
    const buf = [];
    while (i < lines.length && lines[i].trim() && !/^(#{1,6}\s|```|>|\s*\|)/.test(lines[i]) && !isList(lines[i])) buf.push(lines[i++]);
    out.push(`<p>${buf.map(inline).join("<br>")}</p>`);
  }
  return out.join("\n");
}

async function viewProtocol(ver) {
  const [cur, vs, locks] = await Promise.all([api("GET", "/api/protocol"), api("GET", "/api/protocol/versions"),
    api("GET", "/api/study/locks").catch(() => [])]);
  const doc = ver ? await api("GET", `/api/protocol/versions/${ver}`) : cur;
  const locked = (locks || []).some((l) => l && l.name === "reference");
  const when = (v) => (v.saved || "").replace("T", " ").slice(0, 16);
  const mcpUrl = `${CFG.apiUrl || ""}/mcp/research`;
  $("#view").innerHTML = `
    <div class="qrow"><div><h1 style="margin-bottom:.2rem">Research protocol</h1>
      <div class="muted">${doc.version ? `Version ${doc.version} · saved ${esc(when(doc))} UTC by ${esc(doc.by)} · ${esc(doc.note)}` : "No version saved yet"}
        ${ver && +ver !== cur.version ? ` · <b>an older version</b>; the newest is <a href="#/protocol">version ${cur.version}</a>` : ""}</div></div>
      <div style="display:flex;gap:.5rem;flex-shrink:0">${!ver || +ver === cur.version ? `<button class="primary" id="pedit">Edit</button>` : ""}<button id="phist">Versions (${vs.length})</button></div></div>
    <div class="card small muted">Every save is a new version with its author and a note; nothing is overwritten.
      ${locked ? "The reference set is locked, so a change is a deviation from the protocol: it also needs a reason and the expected effect, and it is entered in Deviations from the protocol (Appendix B)." :
        "After the reference set is locked, a change will also be entered as a deviation from the protocol."}
      You can also read and edit it from Claude: add a custom connector with the URL <code>${esc(mcpUrl)}</code> and sign in with your account for this app.</div>
    <div id="phistory" class="card" hidden><table><tr><th>Version</th><th>Saved (UTC)</th><th>By</th><th>Note</th><th>Via</th></tr>
      ${vs.map((v) => `<tr><td><a href="#/protocol/v/${v.version}">${v.version}</a></td><td>${esc(when(v))}</td><td>${esc(v.by)}</td>
        <td>${esc(v.note)}${v.deviation ? ` <span class="tag">deviation</span>` : ""}</td><td>${esc(v.via || "app")}</td></tr>`).join("")}</table></div>
    <div id="pbody" class="card protocol">${doc.markdown ? mdDoc(doc.markdown) : `<p class="muted">No protocol saved yet.</p>`}</div>`;
  $("#phist").onclick = () => { $("#phistory").hidden = !$("#phistory").hidden; };
  if ($("#pedit")) $("#pedit").onclick = () => editProtocol(cur, locked);
}

function editProtocol(cur, locked) {
  $("#pbody").classList.remove("protocol");
  $("#pbody").innerHTML = `<form id="pform">
    <label for="ptext">Markdown, starting from version ${cur.version}</label>
    <textarea id="ptext" class="protocol-edit">${esc(cur.markdown)}</textarea>
    <label for="pnote">What you changed *</label><input id="pnote" required maxlength="1000">
    ${locked ? `<label for="preason">Why (the reference set is locked, so this is a deviation) *</label><textarea id="preason" rows="2" required></textarea>
      <label for="peffect">Expected effect on the results *</label><textarea id="peffect" rows="2" required></textarea>` : ""}
    <div class="nav2"><button type="button" id="pcancel">Cancel</button><button class="primary" type="submit">Save as version ${cur.version + 1}</button></div></form>`;
  $("#pcancel").onclick = () => viewProtocol();
  $("#pform").onsubmit = async (e) => {
    e.preventDefault();
    const body = { base_version: cur.version, markdown: $("#ptext").value, note: $("#pnote").value };
    if (locked) Object.assign(body, { reason: $("#preason").value, effect: $("#peffect").value });
    try { const v = await api("PUT", "/api/protocol", body); toast(`Saved as version ${v.version}`); viewProtocol(); }
    catch (err) { toast(err.message); }
  };
}
