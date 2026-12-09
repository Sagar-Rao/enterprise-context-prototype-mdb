/* Enterprise Context prototype: single-page app over the JSON API in app.py. No build step, no external libs. */
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const view = () => $("#view");
const S = {status: null, asOf: localStorage.getItem("asOf") || "", libSel: null, runSel: null, feed: [], hops: 3};

const TYPE_COLORS = {product: "#0b7a55", platform: "#1d4ed8", module: "#7c3aed", service: "#0e7490", topic: "#c2410c",
  status: "#b42318", rule: "#a16207", decision: "#be185d", initiative: "#4d7c0f", incident: "#991b1b", api: "#475569",
  journey: "#6d28d9", step: "#64748b", variant: "#15803d", flag: "#9333ea", concept: "#57534e", role: "#0369a1",
  route: "#0f766e", allocation: "#0f766e", lifecycle: "#0f766e", class: "#0f766e", org: "#334155", action: "#a21caf", doc: "#6b7280"};
const tcolor = t => TYPE_COLORS[t] || "#64748b";
const etype = id => String(id).split(":")[0];
const short = (s, n = 42) => (s = String(s ?? "")).length > n ? s.slice(0, n - 1) + "…" : s;
const fmtD = d => d ? String(d).slice(0, 10) : "";
const fmtDT = d => d ? String(d).replace("T", " ").slice(0, 16) : "";
const chip = (t) => `<span class="chip" style="background:${tcolor(t)}18;color:${tcolor(t)}">${esc(t)}</span>`;
const elink = (id, name) => `<a href="#/explore/${encodeURIComponent(id)}" title="${esc(id)}">${esc(name || id)}</a>`;
const ilink = (id, label = "impact") => `<a class="small" href="#/impact/${encodeURIComponent(id)}">${label}</a>`;
const srcLink = s => `<a class="mono" href="#/library/${encodeURIComponent(s)}">${esc(s)}</a>`;

async function api(path, opts = {}) {
  const o = {method: opts.method || "GET", headers: {}};
  if (opts.body !== undefined) { o.method = opts.method || "POST"; o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(opts.body); }
  const r = await fetch(path, o);
  const j = await r.json().catch(() => ({error: `HTTP ${r.status}`}));
  if (!r.ok || (j && j.error && opts.throwOnError !== false)) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
const asOfQ = () => S.asOf ? `&asOf=${S.asOf}` : "";
function toast(msg, err) {
  const t = $("#toast"); t.textContent = msg; t.className = "toast" + (err ? " err" : "");
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.add("hidden"), err ? 6000 : 3000);
}
async function guard(fn) { try { await fn(); } catch (e) { console.error(e); toast(e.message, true); } }

/* ------------------------------------------------------------ status / header */
async function refreshStatus() {
  const s = S.status = await api("/api/status");
  const pb = $("#pendingBadge");
  pb.textContent = s.pending; pb.classList.toggle("hidden", !s.pending);
  $("#modeBar").innerHTML = `
    <span class="${s.mode.startsWith("offline") ? "offline" : ""}">Database: <b>${esc(s.mode)}</b></span>
    <span>Search: <b>${esc(s.search)}</b></span><span>Embeddings: <b>${esc(s.embedder)}</b></span>
    <span>LLM: <b>${esc(s.llmInfo || (s.llm ? "on" : "off (retrieval only)"))}</b></span><span>Tenant: <b>${esc(s.tenant)}</b></span>
    <span>Graph: <b>${s.overview.entities}</b> entities · <b>${s.overview.edgesOpen}</b> open edges · <b>${s.overview.chunks}</b> chunks</span>`;
  // keep polling while the search indexes or the LLM check are still settling
  const settling = (!s.searchReady && /for now/.test(s.search || "")) || /^checking/.test(s.llmInfo || "");
  clearTimeout(S._poll); if (settling) S._poll = setTimeout(() => refreshStatus().catch(() => {}), 5000);
  return s;
}
function setAsOf(v) {
  S.asOf = v || ""; localStorage.setItem("asOf", S.asOf);
  $("#asOf").value = S.asOf; $(".asof").classList.toggle("active", !!S.asOf);
}

/* ------------------------------------------------------------ SVG column graph */
function drawColumns(el, cols, edges, opts = {}) {
  const W = Math.max(el.clientWidth - 2, 760), n = cols.length;
  const colW = W / n, boxW = Math.min(colW - 46, 280), boxH = 26, gap = 8, top = 34, maxPer = opts.maxPer || 28;
  const pos = {}; let H = 0; const parts = [];
  cols.forEach((col, ci) => {
    const items = col.nodes.slice(0, maxPer);
    if (col.nodes.length > maxPer) items.push({id: `__more${ci}`, label: `+${col.nodes.length - maxPer} more`, type: "more"});
    const x = ci * colW + (colW - boxW) / 2;
    parts.push(`<text class="colh" x="${x}" y="18">${esc(col.title)}</text>`);
    items.forEach((nd, i) => { const y = top + i * (boxH + gap); pos[nd.id] = {x, y, nd}; H = Math.max(H, y + boxH); });
  });
  const eparts = [];
  edges.forEach((e, i) => {
    const a = pos[e.from], b = pos[e.to]; if (!a || !b) return;
    let d;
    if (b.x > a.x) { const x1 = a.x + boxW, y1 = a.y + boxH / 2, x2 = b.x, y2 = b.y + boxH / 2, mx = (x1 + x2) / 2;
      d = `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`;
    } else if (b.x < a.x) { const x1 = a.x, y1 = a.y + boxH / 2, x2 = b.x + boxW, y2 = b.y + boxH / 2, mx = (x1 + x2) / 2;
      d = `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`;
    } else { const x1 = a.x + boxW, y1 = a.y + boxH / 2, y2 = b.y + boxH / 2, bulge = 30 + Math.abs(y2 - y1) * .15;
      d = `M${x1},${y1} C${x1 + bulge},${y1} ${x1 + bulge},${y2} ${x1},${y2}`; }
    eparts.push(`<path class="edge ${e.soft ? "soft" : ""}" data-a="${esc(e.from)}" data-b="${esc(e.to)}" d="${d}"><title>${esc(e.title || e.label || "")}</title></path>`);
    if (opts.edgeLabels && e.label && b.x !== a.x) {
      const lx = (Math.min(a.x, b.x) + boxW + Math.max(a.x, b.x)) / 2, ly = (a.y + b.y) / 2 + boxH / 2 - 3;
      eparts.push(`<text class="elab" x="${lx}" y="${ly}" text-anchor="middle">${esc(short(e.label, 22))}</text>`);
    }
  });
  const nparts = Object.values(pos).map(({x, y, nd}) => {
    const c = nd.type === "more" ? "#94a3b8" : tcolor(nd.type), focus = nd.focus;
    return `<g class="node" data-id="${esc(nd.id)}" transform="translate(${x},${y})"><title>${esc(nd.id)}${nd.title ? "\n" + esc(nd.title) : ""}</title>
      <rect width="${boxW}" height="${boxH}" rx="6" fill="${focus ? c : c + "14"}" stroke="${c}"></rect>
      <rect width="4" height="${boxH}" rx="2" fill="${c}"></rect>
      <text x="10" y="${boxH / 2 + 4}" fill="${focus ? "#fff" : "#16211c"}">${esc(short(nd.label, Math.floor(boxW / 6.6)))}</text></g>`;
  });
  el.innerHTML = `<svg width="${W}" height="${H + 16}" viewBox="0 0 ${W} ${H + 16}">${eparts.join("")}${nparts.join("")}</svg>`;
  $$(".node", el).forEach(g => {
    const id = g.dataset.id;
    g.addEventListener("mouseenter", () => $$(".edge", el).forEach(p => p.classList.toggle("hl", p.dataset.a === id || p.dataset.b === id)));
    g.addEventListener("mouseleave", () => $$(".edge", el).forEach(p => p.classList.remove("hl")));
    g.addEventListener("click", () => { if (!id.startsWith("__more") && opts.onClick) opts.onClick(id); });
  });
}
function legend(types) {
  return `<div class="legend">${[...new Set(types)].map(t => `<span><i style="background:${tcolor(t)}"></i>${esc(t)}</span>`).join("")}</div>`;
}

/* ------------------------------------------------------------ entity search box */
function searchBox(el, placeholder, onPick) {
  el.innerHTML = `<div class="search"><input type="search" placeholder="${esc(placeholder)}" autocomplete="off"><div class="ac hidden"></div></div>`;
  const inp = $("input", el), ac = $(".ac", el); let items = [], on = -1, t;
  const render = () => { ac.innerHTML = items.map((e, i) => `<div class="${i === on ? "on" : ""}" data-i="${i}">${chip(e.type)} <b>${esc(e.name)}</b> <span class="muted small mono">${esc(e.id)}</span></div>`).join("");
    ac.classList.toggle("hidden", !items.length); $$("div", ac).forEach(d => d.onmousedown = () => pick(items[+d.dataset.i])); };
  const pick = e => { ac.classList.add("hidden"); inp.value = e.name; onPick(e.id); };
  inp.addEventListener("input", () => { clearTimeout(t); t = setTimeout(async () => { items = inp.value.trim() ? await api(`/api/entities?q=${encodeURIComponent(inp.value)}`) : []; on = -1; render(); }, 120); });
  inp.addEventListener("keydown", ev => {
    if (ev.key === "ArrowDown") { on = Math.min(on + 1, items.length - 1); render(); ev.preventDefault(); }
    else if (ev.key === "ArrowUp") { on = Math.max(on - 1, 0); render(); ev.preventDefault(); }
    else if (ev.key === "Enter" && items.length) pick(items[Math.max(on, 0)]);
    else if (ev.key === "Escape") ac.classList.add("hidden");
  });
  inp.addEventListener("blur", () => setTimeout(() => ac.classList.add("hidden"), 150));
  return inp;
}

/* ------------------------------------------------------------ Overview */
async function pageOverview() {
  const s = await refreshStatus(), o = s.overview, runs = await api("/api/runs");
  const k = o.edgeKinds, tot = k.STRUCT + k.CLAIM + k.SOFT || 1;
  view().innerHTML = `
  <h1>Enterprise Context: docs + vectors + knowledge graph in one MongoDB database</h1>
  <p class="sub">The library holds ${o.sources} documents (4 real FCU specs plus simulated SC, CC, OC, LEO, LoanGuard, Prism, product, meeting, incident and code docs).
   Every document becomes chunks with embeddings, entities, and typed edges carrying per-source evidence and validity dates.</p>
  <div class="grid g4">
    <div class="card kpi"><div class="l">Documents</div><div class="n">${o.sources}</div><div class="s">${s.runs} ingest runs</div></div>
    <div class="card kpi"><div class="l">Entities</div><div class="n">${o.entities}</div><div class="s">${Object.keys(o.entityTypes).length} types</div></div>
    <div class="card kpi"><div class="l">Open edges</div><div class="n">${o.edgesOpen}</div><div class="s">${o.edgesClosed} closed (kept for history)</div></div>
    <div class="card kpi"><div class="l">Chunks (vectors)</div><div class="n">${o.chunks}</div><div class="s">${o.changes} change-log entries</div></div>
  </div>
  <div class="grid g2" style="margin-top:16px">
    <div class="card"><h2>Guided demo</h2><ol class="steps">
      <li><b>Impact.</b> What breaks if the "Refer" manager-review rule changes? <a href="#/impact/status%3Arefer">Open →</a><div class="muted small">One $graphLookup, 3 hops, across product master, FCU specs, meetings and strategy.</div></li>
      <li><b>Explore.</b> UCL: every rule, who asserts it, with quotes. <a href="#/explore/product%3Aucl">Open →</a></li>
      <li><b>Quality.</b> Gaps, unknown integration hops, CC-vs-CDS producer. <a href="#/quality">Open →</a></li>
      <li><b>Change a document.</b> Edit a spec in the Library, or apply the bi-weekly drop (<code>v2</code>), then click <i>Ingest changes</i>. <a href="#/library">Open →</a></li>
      <li><b>What changed.</b> Edges closed or added, stale documents, impact of each changed rule, live via change stream. <a href="#/changes">Open →</a></li>
      <li><b>Time travel.</b> Set "As of" to 2026-11-01 and compare Gold Loan before and after. <a href="#/explore/product%3Agold-loan">Open →</a></li>
      <li><b>Ask.</b> Hybrid search plus graph facts, which an LLM answers from with citations. <a href="#/ask">Open →</a></li>
    </ol></div>
    <div class="card"><h2>Graph composition</h2>
      <div class="small muted">Edge kinds (open)</div>
      <div class="bar"><i style="width:${k.STRUCT / tot * 100}%;background:#1d4ed8"></i><i style="width:${k.CLAIM / tot * 100}%;background:#b42318"></i><i style="width:${k.SOFT / tot * 100}%;background:#9fb3aa"></i></div>
      <div class="legend"><span><i style="background:#1d4ed8"></i>STRUCT ${k.STRUCT}: services, APIs, topics, journeys, from YAML and code</span>
        <span><i style="background:#b42318"></i>CLAIM ${k.CLAIM}: business rules (route, lifecycle, manager review)</span>
        <span><i style="background:#9fb3aa"></i>SOFT ${k.SOFT}: one-line mentions in text</span></div>
      <h3 style="margin-top:16px">Entities by type</h3>
      <div>${Object.entries(o.entityTypes).map(([t, n]) => `<span class="pill" style="cursor:default">${chip(t)} ${n}</span>`).join("")}</div>
      <h3 style="margin-top:12px">Recent ingest runs</h3>
      <table><tr><th>Business date</th><th>Run</th><th>Docs</th><th>Edges +/−</th><th>Rule changes</th></tr>
      ${runs.slice(0, 6).map(r => `<tr><td>${fmtD(r.ts)}</td><td><a href="#/changes/${r.id}">${esc(r.label || r.id)}</a></td><td>${r.stats.sources}</td>
        <td><span class="c-edge_added">+${r.stats.edge_added}</span> / <span class="c-edge_closed">−${r.stats.edge_closed}</span></td><td>${r.claims}</td></tr>`).join("")}</table>
    </div>
  </div>`;
}

/* ------------------------------------------------------------ Library */
async function pageLibrary(sel) {
  if (sel) S.libSel = sel;
  const lib = await api("/api/library"); await refreshStatus();
  const pending = lib.files.filter(f => f.status !== "unchanged");
  const groups = {};
  lib.files.forEach(f => { const g = f.path.includes("/") ? f.path.split("/")[0] : "(root)"; (groups[g] = groups[g] || []).push(f); });
  view().innerHTML = `
  <div class="row"><div><h1>Document library</h1><p class="sub">This folder is the source of truth (<code>./workspace</code>). Edit here, or change files with any editor or a git pull, then ingest. Only changed files are processed.</p></div></div>
  <div class="card" style="margin-bottom:16px"><div class="row">
    <b>${pending.length ? `${pending.length} pending change${pending.length > 1 ? "s" : ""}` : "Library and database are in sync"}</b>
    ${pending.map(f => `<span class="chip st-${f.status}">${f.status}: ${esc(f.path)}</span>`).join(" ")}
    <span class="spacer"></span>
    <label class="small muted">Business date <input type="text" id="ingDate" placeholder="today (YYYY-MM-DD)" style="width:150px"></label>
    <label class="small muted"><input type="checkbox" id="ingForce"> re-extract all</label>
    <button id="ingBtn" ${pending.length ? "" : "class='ghost'"}>Ingest changes</button>
  </div>
  <div class="row small" style="margin-top:10px">
    ${Object.entries(lib.drops).map(([k, files]) => `<button class="ghost sm" data-drop="${esc(k)}" title="${esc(files.join("\n"))}">Apply bi-weekly drop "${esc(k)}" (${files.length} files)</button>`).join("")}
    <button class="ghost sm" id="newBtn">New document</button>
    <label class="btn ghost sm" style="background:transparent;color:var(--brand)">Upload files<input type="file" id="upl" multiple accept=".yaml,.yml,.md,.txt,.json" class="hidden"></label>
    <span class="spacer"></span><button class="danger sm" id="resetBtn">Reset demo (reload docs/v1)</button>
  </div><div id="ingResult"></div></div>
  <div class="grid gside">
    <div class="card files">${Object.entries(groups).map(([g, fs]) => `<div class="folder">${esc(g)}</div>` + fs.map(f => `
      <div class="file ${f.path === S.libSel ? "sel" : ""}" data-p="${esc(f.path)}"><span class="p" title="${esc(f.path)}">${esc(f.path.split("/").slice(1).join("/") || f.path)}</span>
      ${f.simulated === false ? `<span class="chip" title="real customer spec">real</span>` : ""}
      ${f.status !== "unchanged" ? `<span class="chip st-${f.status}">${f.status}</span>` : `<span class="muted small">v${f.version ?? ""}</span>`}</div>`).join("")).join("")}</div>
    <div class="card" id="docPane"><div class="muted">Select a document.</div></div>
  </div>`;
  $$(".file").forEach(d => d.onclick = () => { location.hash = `#/library/${encodeURIComponent(d.dataset.p)}`; });
  $("#ingBtn").onclick = () => guard(async () => {
    $("#ingBtn").disabled = true; $("#ingBtn").textContent = "Ingesting…";
    const r = await api("/api/ingest", {body: {asOf: $("#ingDate").value.trim() || null, force: $("#ingForce").checked}});
    const st = r.stats;
    toast(`Ingested ${st.sources} docs: +${st.edge_added} / −${st.edge_closed} edges in ${st.durationMs} ms`);
    if (!st.sources && !st.errors.length) { $("#ingResult").innerHTML = `<div class="alert ok">Nothing to ingest: all files unchanged (hash match).</div>`; $("#ingBtn").disabled = false; $("#ingBtn").textContent = "Ingest changes"; return; }
    location.hash = `#/changes/${r.runId}`;
  });
  $$("[data-drop]").forEach(b => b.onclick = () => guard(async () => {
    const r = await api("/api/drop", {body: {name: b.dataset.drop}}); toast(`Copied ${r.copied.length} files into the library. Review, then Ingest.`); pageLibrary();
  }));
  $("#resetBtn").onclick = () => guard(async () => {
    if (!confirm("Wipe the PoC collections and reload docs/v1 as of 2026-10-20?")) return;
    $("#resetBtn").disabled = true; await api("/api/reset", {body: {}}); setAsOf(""); toast("Demo reset"); S.libSel = null; pageLibrary();
  });
  $("#newBtn").onclick = () => { const p = prompt("Path in library (e.g. meetings/mom_2026-11-20.txt or platforms/new_service.yaml)"); if (p) openEditor(p, "", true); };
  $("#upl").onchange = ev => guard(async () => {
    for (const f of ev.target.files) { const text = await f.text(); const folder = prompt(`Folder for ${f.name}`, "uploads"); if (folder === null) continue;
      const r = await api("/api/doc", {body: {path: `${folder.replace(/\/+$/, "")}/${f.name}`, content: text}, throwOnError: false});
      if (r.ok === false) toast(r.error, true); }
    pageLibrary();
  });
  if (S.libSel) openDoc(S.libSel);
}
async function openDoc(path) {
  const pane = $("#docPane"); if (!pane) return;
  let d; try { d = await api(`/api/doc?path=${encodeURIComponent(path)}`); } catch (e) { pane.innerHTML = `<div class="alert bad">${esc(e.message)}</div>`; return; }
  if (d.content === null) {
    pane.innerHTML = `<h2 class="mono">${esc(path)}</h2><div class="alert bad">Deleted from the library. ${d.versions.length ? "Last ingested version is still in MongoDB; ingest to retire its edges." : ""}</div>${versionsTable(path, d)}`;
    bindVersions(path); return;
  }
  openEditor(path, d.content, false, d);
}
function versionsTable(path, d) {
  if (!d || !d.versions || !d.versions.length) return "";
  return `<h3 style="margin-top:14px">Versions in MongoDB</h3><table><tr><th>v</th><th>Business date</th><th>Edges</th><th>Chunks</th><th></th></tr>
    ${d.versions.slice().reverse().map(v => `<tr><td>v${v.version}</td><td>${fmtD(v.ingestedAt)}</td><td>${v.edges}</td><td>${v.chunks}</td>
    <td>${v.deleted ? '<span class="chip st-deleted">deleted</span>' : v.version > 1 ? `<button class="ghost sm" data-diff="${v.version - 1}|${v.version}">diff v${v.version - 1}→v${v.version}</button>` : ""}</td></tr>`).join("")}</table>`;
}
function bindVersions(path) {
  $$("[data-diff]").forEach(b => b.onclick = () => guard(async () => { const [a, c] = b.dataset.diff.split("|"); showDiff(path, a, c); }));
}
async function showDiff(path, a, b) {
  const r = await api(`/api/diff?path=${encodeURIComponent(path)}${a ? `&a=${a}` : ""}&b=${b || "workspace"}`);
  const html = r.diff.length ? r.diff.map(l => `<span class="${l.startsWith("+") && !l.startsWith("+++") ? "a" : l.startsWith("-") && !l.startsWith("---") ? "d" : l.startsWith("@@") ? "h" : ""}">${esc(l)}</span>`).join("\n") : "(no differences)";
  $("#diffBox").innerHTML = `<pre class="diff">${html}</pre>`;
}
function openEditor(path, content, isNew, d) {
  const pane = $("#docPane");
  const file = S.status && d ? null : null;
  pane.innerHTML = `<div class="row"><h2 class="mono" style="margin:0">${esc(path)}</h2><span class="spacer"></span>
      ${d && d.owner ? `<span class="small muted">Owner: <b>${esc(d.owner)}</b></span>` : ""}
      <button class="ghost sm" id="diffBtn" ${isNew ? "disabled" : ""}>Diff vs ingested</button>
      <button class="danger sm" id="delBtn" ${isNew ? "disabled" : ""}>Delete</button><button id="saveBtn">Save</button></div>
    <div class="small muted" style="margin:6px 0">Saving writes to the library only. The graph updates when you click <i>Ingest changes</i>.</div>
    <textarea class="editor" id="ed" spellcheck="false">${esc(content)}</textarea>
    <div id="diffBox" style="margin-top:10px"></div>
    ${d ? `<details><summary>${d.edges.length} open edges asserted by this document · ${d.entities.length} entities mentioned</summary>
      <div class="small">${d.entities.map(e => `<span class="pill" onclick="location.hash='#/explore/${encodeURIComponent(e)}'">${chip(etype(e))} ${esc(e.split(":").slice(1).join(":"))}</span>`).join("")}</div>
      <table style="margin-top:8px">${d.edges.slice(0, 120).map(e => `<tr><td class="mono small">${esc(e.key)}</td><td><span class="chip">${e.kind}</span></td></tr>`).join("")}</table></details>` : ""}
    ${versionsTable(path, d)}`;
  $("#ed").addEventListener("keydown", ev => { if (ev.key === "Tab") { ev.preventDefault(); const t = ev.target, s = t.selectionStart; t.setRangeText("  ", s, t.selectionEnd, "end"); }
    if ((ev.metaKey || ev.ctrlKey) && ev.key === "s") { ev.preventDefault(); $("#saveBtn").click(); } });
  $("#saveBtn").onclick = () => guard(async () => {
    const r = await api("/api/doc", {body: {path, content: $("#ed").value}, throwOnError: false});
    if (r.ok === false) { toast(r.error, true); return; }
    toast("Saved to library. Click 'Ingest changes' to update the graph."); S.libSel = path; pageLibrary();
  });
  $("#delBtn").onclick = () => guard(async () => { if (!confirm(`Delete ${path} from the library?`)) return;
    await api(`/api/doc?path=${encodeURIComponent(path)}`, {method: "DELETE"}); toast("Deleted from library (ingest to retire its edges)"); pageLibrary(); });
  $("#diffBtn").onclick = () => guard(() => showDiff(path, null, "workspace"));
  bindVersions(path);
}

/* ------------------------------------------------------------ Explore */
async function pageExplore(id) {
  view().innerHTML = `<div class="row"><div style="flex:1"><h1>Explore the graph</h1><p class="sub">Search any system, product, topic, API, rule or status. Click a node to move. Every edge shows who asserted it.</p></div></div>
    <div id="sb" style="max-width:640px;margin-bottom:16px"></div><div id="ex"></div>`;
  searchBox($("#sb"), "e.g. UCL, Credit Central, SFDC_CREATE_FCU, LoanGuard, Refer, fcu-sampler-service", eid => location.hash = `#/explore/${encodeURIComponent(eid)}`);
  if (!id) {
    $("#ex").innerHTML = `<div class="card"><h3>Start from</h3>${["product:ucl", "product:gold-loan", "platform:fcu", "service:fcu-service", "topic:sfdc-create-fcu", "status:refer", "platform:credit-central", "module:fcu-manager", "decision:mom-2026-10-15-d1"]
      .map(e => `<span class="pill" onclick="location.hash='#/explore/${encodeURIComponent(e)}'">${chip(etype(e))} ${esc(e)}</span>`).join("")}</div>`; return;
  }
  const v = await api(`/api/entity?id=${encodeURIComponent(id)}${asOfQ()}`), e = v.entity, nm = x => v.names[x] || x;
  const hard = v.in.filter(x => x.kind !== "SOFT"), soft = v.in.filter(x => x.kind === "SOFT");
  const inNodes = [...new Map([...hard, ...soft].map(x => [x.src, {id: x.src, label: nm(x.src), type: etype(x.src)}])).values()];
  const outNodes = [...new Map(v.out.map(x => [x.dst, {id: x.dst, label: nm(x.dst), type: etype(x.dst)}])).values()];
  const claims = v.out.filter(x => x.kind === "CLAIM");
  $("#ex").innerHTML = `
  <div class="card" style="margin-bottom:16px"><div class="row">${chip(e.type)}<h1 style="margin:0">${esc(e.name)}</h1><code class="muted">${esc(e.id)}</code>
    <span class="spacer"></span>${S.asOf ? `<span class="chip st-modified">as of ${esc(S.asOf)}</span>` : ""}<a class="btn" href="#/impact/${encodeURIComponent(e.id)}" style="color:#fff;text-decoration:none">What depends on this?</a></div>
    <div class="small muted" style="margin-top:6px">Aliases: ${e.aliases.map(a => `<code>${esc(a)}</code>`).join(", ") || "-"} · Defined in: ${e.definedIn.map(srcLink).join(", ") || "-"}
    ${Object.keys(e.attrs || {}).length ? " · " + Object.entries(e.attrs).filter(([k, v]) => v && typeof v !== "object").map(([k, v]) => `${esc(k)}: <b>${esc(v)}</b>`).join(" · ") : ""}</div></div>
  ${claims.length ? `<div class="card" style="margin-bottom:16px"><h2>Business rules ${S.asOf ? `as of ${esc(S.asOf)}` : "(current)"}</h2><table><tr><th>Rule</th><th>Value</th><th>Confidence</th><th>Since</th><th>Asserted by</th></tr>
    ${claims.map(c => `<tr><td><b>${esc(c.rel)}</b></td><td>${elink(c.dst, nm(c.dst))}</td><td class="conf-${c.confidence}">${c.confidence}</td><td>${fmtD(c.validFrom)}</td>
    <td>${c.evidence.map(x => `<div>${srcLink(x.sourceId)} <span class="muted small">v${x.v ?? ""}</span><div class="ev"><q>${esc(x.quote)}</q></div></div>`).join("")}
    ${!S.asOf && c.retired.length ? c.retired.map(x => `<div class="small c-evidence_removed">no longer stated by ${esc(x.sourceId)} since ${fmtD(x.retiredAt)}</div>`).join("") : ""}</td></tr>`).join("")}</table>
    ${v.history.length ? `<details><summary>${v.history.length} closed rule(s) (history)</summary><table>${v.history.map(c => `<tr><td>${esc(c.rel)}</td><td>${esc(nm(c.dst))}</td><td>${fmtD(c.validFrom)} → ${fmtD(c.validTo)}</td><td class="small">${c.retired.map(x => esc(x.sourceId)).join(", ")}</td></tr>`).join("")}</table></details>` : ""}</div>` : ""}
  <div class="card" style="margin-bottom:16px"><div class="row"><h2 style="margin:0">Neighbourhood</h2><span class="muted small">left: depends on ${esc(e.name)} (${hard.length} hard, ${soft.length} mentions) · right: ${esc(e.name)} depends on (${v.out.length})</span></div>
    <div class="graph" id="g" style="margin-top:10px"></div>${legend([...inNodes, ...outNodes, e].map(n => n.type))}</div>
  <div class="grid g2">
    <div class="card"><div class="tabs"><button class="on" data-t="out">Outgoing (${v.out.length})</button><button data-t="in">Incoming (${v.in.length})</button></div><div id="edgeTab"></div></div>
    <div class="card"><h2>Passages mentioning ${esc(e.name)}</h2>${v.chunks.map(c => `<div style="margin-bottom:10px"><div class="small">${srcLink(c.sourceId)} <span class="muted">v${c.v} › ${esc(c.path)}</span></div><div class="small">${esc(c.text)}</div></div>`).join("") || '<span class="muted">none</span>'}</div>
  </div>`;
  drawColumns($("#g"), [{title: `Depends on ${short(e.name, 24)}`, nodes: inNodes}, {title: "Entity", nodes: [{id: e.id, label: e.name, type: e.type, focus: true}]}, {title: `${short(e.name, 24)} depends on`, nodes: outNodes}],
    [...v.in.map(x => ({from: x.src, to: e.id, label: x.rel, soft: x.kind === "SOFT", title: `${x.src} ${x.rel} ${x.dst}`})),
     ...v.out.map(x => ({from: e.id, to: x.dst, label: x.rel, soft: x.kind === "SOFT", title: `${x.src} ${x.rel} ${x.dst}`}))],
    {edgeLabels: true, maxPer: 30, onClick: nid => location.hash = `#/explore/${encodeURIComponent(nid)}`});
  const tab = which => { $$(".tabs button").forEach(b => b.classList.toggle("on", b.dataset.t === which));
    const rows = which === "out" ? v.out : v.in;
    $("#edgeTab").innerHTML = `<table><tr><th>Relation</th><th>${which === "out" ? "Target" : "Source"}</th><th>Evidence</th></tr>${rows.map(x => { const o = which === "out" ? x.dst : x.src;
      return `<tr><td><span class="chip">${esc(x.kind)}</span> ${esc(x.rel)}</td><td>${chip(etype(o))} ${elink(o, nm(o))}</td>
      <td>${x.evidence.slice(0, 3).map(ev => `<div class="small">${srcLink(ev.sourceId)} <span class="conf-${ev.confidence}">${ev.confidence}</span>${ev.quote ? `<div class="ev"><q>${esc(short(ev.quote, 160))}</q></div>` : ""}</div>`).join("")}</td></tr>`; }).join("")}</table>`; };
  $$(".tabs button").forEach(b => b.onclick = () => tab(b.dataset.t)); tab("out");
}

/* ------------------------------------------------------------ Impact */
async function pageImpact(id) {
  view().innerHTML = `<h1>Impact analysis</h1><p class="sub">Reverse traversal with <code>$graphLookup</code>: what depends on X through structural and business-rule edges, up to N hops. One-line text mentions are listed separately ("re-read", not "breaks").</p>
    <div class="row" style="margin-bottom:16px"><div id="sb" style="flex:1;max-width:560px"></div>
    <label>Hops <select id="hops">${[1, 2, 3, 4].map(h => `<option ${h === S.hops ? "selected" : ""}>${h}</option>`).join("")}</select></label>
    ${["status:refer", "topic:sfdc-create-fcu", "product:ucl", "platform:loanguard", "service:fcu-sampler-service", "topic:sc-document-uploaded"].map(e => `<span class="pill" data-e="${e}">${esc(e)}</span>`).join("")}</div><div id="im"></div>`;
  searchBox($("#sb"), "Entity to change…", eid => location.hash = `#/impact/${encodeURIComponent(eid)}`);
  $$("[data-e]").forEach(p => p.onclick = () => location.hash = `#/impact/${encodeURIComponent(p.dataset.e)}`);
  $("#hops").onchange = ev => { S.hops = +ev.target.value; if (id) pageImpact(id); };
  if (!id) { $("#im").innerHTML = `<div class="card muted">Pick an entity, e.g. <b>status:refer</b> ("what breaks if the Refer manager-review rule changes?").</div>`; return; }
  $("#im").innerHTML = `<div class="loading">Running $graphLookup…</div>`;
  const r = await api(`/api/impact?id=${encodeURIComponent(id)}&hops=${S.hops}${asOfQ()}`), nm = x => r.names[x] || x;
  const cols = [{title: "Changed", nodes: [{id, label: r.name, type: etype(id), focus: true}]}];
  for (let h = 1; h <= S.hops; h++) cols.push({title: `Hop ${h} (${r.impacted.filter(i => i.hop === h).length})`, nodes: r.impacted.filter(i => i.hop === h).map(i => ({id: i.entity, label: i.name, type: etype(i.entity), title: i.via.join("\n")}))});
  const docs = r.docs_to_review;
  $("#im").innerHTML = `
  <div class="grid g4" style="margin-bottom:16px">
    <div class="card kpi"><div class="l">Dependants</div><div class="n">${r.impacted.length}</div><div class="s">within ${S.hops} hops</div></div>
    <div class="card kpi"><div class="l">Also mention them</div><div class="n">${r.mentioned_by.length}</div><div class="s">re-read, no cascade</div></div>
    <div class="card kpi"><div class="l">Documents to review</div><div class="n">${docs.length}</div><div class="s">${new Set(docs.map(d => d.owner).filter(Boolean)).size} known owners</div></div>
    <div class="card kpi"><div class="l">Query time</div><div class="n">${r.ms} ms</div><div class="s">${r.rows} edge rows · ${S.asOf ? "as of " + esc(S.asOf) : "current graph"}</div></div></div>
  <div class="card" style="margin-bottom:16px"><div class="row"><h2 style="margin:0">Blast radius of a change to ${chip(etype(id))} ${esc(r.name)}</h2><span class="spacer"></span><a href="#/explore/${encodeURIComponent(id)}">explore entity →</a></div>
    <div class="graph" id="g" style="margin-top:10px"></div>${legend(cols.flatMap(c => c.nodes.map(n => n.type)))}
    <div class="small muted" style="margin-top:4px">Hover a node to trace its path. Click to open it.</div></div>
  <div class="grid g2">
    <div class="card"><h2>Dependants</h2><table><tr><th>Hop</th><th>Entity</th><th>Because</th><th>Sources</th></tr>
      ${r.impacted.map(i => `<tr><td>${i.hop}</td><td>${chip(etype(i.entity))} ${elink(i.entity, i.name)}</td><td class="small mono">${esc(i.via[0])}</td><td class="small">${i.sources.map(esc).join("<br>")}</td></tr>`).join("")}</table></div>
    <div><div class="card" style="margin-bottom:16px"><h2>Documents to review</h2><table><tr><th>Document</th><th>Owner</th><th>Affected</th></tr>
      ${docs.map(d => `<tr><td>${srcLink(d.sourceId)}</td><td>${esc(d.owner || "-")}</td><td>${d.entities}</td></tr>`).join("")}</table></div>
      <div class="card" style="margin-bottom:16px"><h2>Mentioned by (one-line links)</h2><table>${r.mentioned_by.map(m => `<tr><td>${chip(etype(m.entity))} ${elink(m.entity, m.name)}</td><td class="small">mentions ${m.mentions.map(x => esc(nm(x))).join(", ")}</td></tr>`).join("") || '<tr><td class="muted">none</td></tr>'}</table></div>
      <div class="card"><h2>The MongoDB query</h2><div class="small muted">Run this against the <code>entities</code> collection in mongosh or Compass.</div>
      <pre class="code">db.entities.aggregate(${esc(JSON.stringify(r.pipeline, null, 2))})</pre></div></div>
  </div>`;
  drawColumns($("#g"), cols, r.edges.map(e => ({from: e.from, to: e.to, label: e.rel, title: `${e.src} ${e.rel} ${e.dst}\n${e.quote}\n${e.sources.join(", ")}`})),
    {edgeLabels: S.hops <= 3, maxPer: 25, onClick: nid => location.hash = `#/explore/${encodeURIComponent(nid)}`});
}

/* ------------------------------------------------------------ Changes */
async function pageChanges(rid) {
  const runs = await api("/api/runs");
  rid = rid || S.runSel || (runs[0] && runs[0].id); S.runSel = rid;
  view().innerHTML = `<h1>Changes</h1><p class="sub">Each ingest run diffs the evidence per source: edges added, edges closed (no source states them any more), evidence removed while another doc still asserts it (a likely stale doc).</p>
  <div class="grid gside"><div><div class="card" style="margin-bottom:16px"><h2>Ingest runs</h2>${runs.map(r => `<div class="file ${r.id === rid ? "sel" : ""}" data-r="${r.id}"><span class="p" style="font-family:inherit">${fmtD(r.ts)} · ${esc(r.label || r.id)}</span>
      <span class="small"><span class="c-edge_added">+${r.stats.edge_added}</span> <span class="c-edge_closed">−${r.stats.edge_closed}</span></span></div>`).join("")}</div>
    <div class="card"><div class="row"><h2 style="margin:0">Live change feed</h2><span class="dot ${S.es ? "on" : ""}"></span></div><div class="small muted" id="feedVia">${S.feedVia || "connecting…"}</div><div class="feed" id="feed">${feedHtml()}</div></div></div>
    <div id="runPane"><div class="loading">Loading…</div></div></div>`;
  $$("[data-r]").forEach(d => d.onclick = () => location.hash = `#/changes/${d.dataset.r}`);
  if (!rid) { $("#runPane").innerHTML = `<div class="card muted">No runs yet.</div>`; return; }
  const d = await api(`/api/run?id=${encodeURIComponent(rid)}`), st = d.run.stats || {};
  const claims = d.changes.filter(c => c.kind === "CLAIM"), structs = d.changes.filter(c => c.kind !== "CLAIM");
  const row = c => `<tr><td class="c-${c.change}"><b>${esc(c.change.replace("_", " "))}</b></td><td>${elink(c.src)} <span class="muted">${esc(c.rel)}</span> ${elink(c.dst)}</td>
    <td class="small">${srcLink(c.sourceId)} v${c.fromVersion}→v${c.toVersion}${c.quote ? `<div class="ev"><q>${esc(short(c.quote, 140))}</q></div>` : ""}${c.remaining && c.remaining.length ? `<div class="small c-evidence_removed">still asserted by ${c.remaining.map(esc).join(", ")}</div>` : ""}</td></tr>`;
  $("#runPane").innerHTML = `
  <div class="card" style="margin-bottom:16px"><div class="row"><h2 style="margin:0">${esc(d.run.label || rid)}</h2><span class="muted small">business date ${fmtD(d.run.ts)} · <code>${esc(rid)}</code></span></div>
    <div class="row small" style="margin-top:8px">${["sources", "new", "modified", "deleted", "edge_added", "edge_closed", "evidence_added", "evidence_removed", "chunks"].map(k => `<span class="pill" style="cursor:default">${k.replace("_", " ")}: <b>${st[k] ?? 0}</b></span>`).join("")}<span class="pill" style="cursor:default">time: <b>${st.durationMs ?? "?"} ms</b></span></div>
    ${(st.errors || []).map(e => `<div class="alert bad"><b>${esc(e.sourceId)}</b> could not be parsed and kept its last good version: ${esc(e.error)}</div>`).join("")}
    ${d.changes.length ? "" : `<div class="alert info">First load or no structural changes: every edge is new, so there is nothing to compare yet. Apply the bi-weekly drop in the Library and ingest again.</div>`}</div>
  ${d.stale.length ? `<div class="card" style="margin-bottom:16px"><h2>Possibly stale documents</h2>${d.stale.map(s => `<div class="alert warn"><b>${s.stillAssertedBy.map(esc).join(", ")}</b> still assert <code>${esc(s.edge)}</code>, which <b>${esc(s.retractedBy)}</b> no longer states. Ask the owner to confirm or update.</div>`).join("")}</div>` : ""}
  ${d.impacts.length ? `<div class="card" style="margin-bottom:16px"><h2>Impact of the changed business rules</h2><table><tr><th>Changed entity</th><th>Dependants (3 hops)</th><th>Mentions</th><th>Notify owners of</th></tr>
    ${d.impacts.map(i => `<tr><td>${chip(etype(i.entity))} ${elink(i.entity, i.name)}<br>${ilink(i.entity, "open impact →")}</td><td>${i.dependants}</td><td>${i.mentions}</td><td class="small">${i.docs.map(x => `${srcLink(x.sourceId)} <span class="muted">${esc(x.owner || "")}</span>`).join("<br>")}</td></tr>`).join("")}</table></div>` : ""}
  ${claims.length ? `<div class="card" style="margin-bottom:16px"><h2>Business-rule changes (${claims.length})</h2><table>${claims.map(row).join("")}</table></div>` : ""}
  ${structs.length ? `<div class="card"><h2>Structural changes (${structs.length})</h2><table>${structs.map(row).join("")}</table></div>` : ""}`;
}
function feedHtml() {
  return S.feed.slice(-150).reverse().map(c => `<div><span class="c-${c.change}">${esc(c.change)}</span> ${esc(c.key)} <span class="muted">(${esc(c.sourceId)})</span></div>`).join("") || '<div class="muted">Waiting for changes. Ingest something.</div>';
}
function startFeed() {
  if (!window.EventSource) return;
  const es = new EventSource("/api/events");
  es.onmessage = ev => { const m = JSON.parse(ev.data);
    if (m.type === "hello") { S.es = true; S.feedVia = `via MongoDB ${m.via}`; $$(".dot").forEach(d => d.classList.add("on")); const f = $("#feedVia"); if (f) f.textContent = S.feedVia; }
    if (m.type === "change") { S.feed.push(m.change); const f = $("#feed"); if (f) f.innerHTML = feedHtml(); }
    if (m.type === "error") { S.feedVia = m.error; } };
  es.onerror = () => { S.es = false; $$(".dot").forEach(d => d.classList.remove("on")); };
}

/* ------------------------------------------------------------ Quality */
async function pageQuality() {
  view().innerHTML = `<div class="loading">Checking the graph…</div>`;
  const q = await api(`/api/quality?${asOfQ().slice(1)}`);
  const sev = {HIGH: 0, INFO: 1};
  view().innerHTML = `<h1>Knowledge quality</h1><p class="sub">Computed from the graph on every ingest${S.asOf ? `, shown as of ${esc(S.asOf)} where time-aware` : ""}. These are the review queues an SME team works from.</p>
  <div class="grid g4" style="margin-bottom:16px">
    <div class="card kpi"><div class="l">Rule conflicts</div><div class="n" style="color:${q.conflicts.length ? "var(--bad)" : "inherit"}">${q.conflicts.length}</div><div class="s">sources disagree</div></div>
    <div class="card kpi"><div class="l">Rule gaps</div><div class="n">${q.gaps.length}</div><div class="s">${q.gaps.filter(g => g.severity === "HIGH").length} high (live or pilot products)</div></div>
    <div class="card kpi"><div class="l">Unknown transports</div><div class="n">${q.transport.length}</div><div class="s">integration hops</div></div>
    <div class="card kpi"><div class="l">Docs vs code drift</div><div class="n" style="color:${q.topicDrift.length + q.codeDrift.length ? "var(--bad)" : "inherit"}">${q.topicDrift.length + q.codeDrift.length}</div><div class="s">topics and config</div></div></div>
  <div class="grid g2">
    <div class="card"><h2>Business-rule conflicts</h2>${q.conflicts.map(c => `<div class="alert bad"><b>${elink(c.entity)}</b> · ${esc(c.rel)}<table style="margin-top:6px">${Object.entries(c.bySource).map(([s, v]) => `<tr><td>${srcLink(s)}</td><td>${v.map(x => esc(x.split(":")[1])).join(", ")}</td></tr>`).join("")}</table></div>`).join("") || `<div class="alert ok">No conflicts${S.asOf ? "" : " (apply the v2 drop to create one)"}.</div>`}
      <h2 style="margin-top:18px">Same event, different producer</h2>${q.flows.map(f => `<div class="alert info">${elink(f.receiver)} is triggered by ${Object.entries(f.senders).map(([s, src]) => `${elink(s)} <span class="small muted">(per ${src.map(esc).join(", ")})</span>`).join(" vs ")}<div class="small">Resolved automatically: <code>${esc(f.detail)}</code>, a difference in detail, not a contradiction.</div></div>`).join("")}</div>
    <div class="card"><h2>FCU rule gaps</h2>${q.gaps.sort((a, b) => sev[a.severity] - sev[b.severity]).map(g => `<div style="margin-bottom:12px"><span class="chip sev-${g.severity}">${g.severity}</span> ${elink(g.product)} <span class="muted">(${esc(g.lifecycle.split(":")[1])})</span> is missing <b>${g.missing_rules.map(esc).join(", ")}</b>
      ${g.open_items_in_text.map(c => `<div class="ev">${srcLink(c.sourceId)}: <q>${esc(c.text)}</q></div>`).join("")}</div>`).join("")}</div>
    <div class="card"><h2>Integration hops with UNKNOWN transport</h2><div class="small muted" style="margin-bottom:8px">These are where a "what breaks" answer is uncertain today. Derive them from code, or ask the owners.</div>
      <table>${q.transport.map(t => `<tr><td>${srcLink(t.sourceId)}</td><td>${esc(t.trigger)}<div class="small muted">${t.senders.map(esc).join(", ")} → ${t.receivers.map(esc).join(", ")}</div></td></tr>`).join("")}</table></div>
    <div class="card"><h2>Docs vs code drift</h2>${q.topicDrift.map(d => `<div class="alert bad"><b>${esc(d.topic)}</b>: ${esc(d.issue)}<div class="small">${d.code_users ? "code: " + d.code_users.map(esc).join(", ") + " · dropped by " + d.dropped_by.map(esc).join(", ") : "docs: " + d.docs.map(esc).join(", ")}</div></div>`).join("")}
      ${q.codeDrift.map(d => `<div class="alert warn">${elink(d.product)}: ${esc(d.claim)} is ${esc(d.issue)} <div class="small">per ${d.docs.map(esc).join(", ")}</div></div>`).join("")}
      ${q.topicDrift.length + q.codeDrift.length ? "" : `<div class="alert ok">Docs and code agree on Kafka topics and Prism-only config.</div>`}</div>
  </div>`;
}

/* ------------------------------------------------------------ Ask */
async function pageAsk() {
  const samples = ["Which Agency statuses send a UCL case to FCU Manager review?", "What happens after LoanGuard screening completes?",
    "Who publishes SFDC_CREATE_FCU and who consumes it?", "What is still missing before the Gold Loan pilot?", "Why did FCU cases get stuck in September 2026?"];
  view().innerHTML = `<h1>Ask the enterprise context</h1><p class="sub">GraphRAG: hybrid retrieval (<code>$vectorSearch</code> + <code>$search</code>, fused with RRF) finds passages. The entities in those passages are expanded 2 hops with <code>$graphLookup</code> to add rules, with sources. ${S.status && S.status.llm ? "The LLM answers from that context only." : "Configure LLM_API_KEY, LLM_BASE_URL and LLM_MODEL to get a generated answer. Without them you see the context the LLM would receive."}</p>
  <div class="card" style="margin-bottom:16px"><div class="row"><input type="text" id="q" style="flex:1;font-size:15px" placeholder="Ask a question about the journeys, rules or systems…"><button id="go">Ask</button></div>
    <div style="margin-top:10px">${samples.map(s => `<span class="pill" data-q="${esc(s)}">${esc(s)}</span>`).join("")}</div></div><div id="ans"></div>`;
  const go = () => guard(async () => { const q = $("#q").value.trim(); if (!q) return; $("#ans").innerHTML = `<div class="loading">Retrieving…</div>`;
    const r = await api("/api/ask", {body: {q}});
    $("#ans").innerHTML = `${r.answer ? `<div class="card" style="margin-bottom:16px"><h2>Answer <span class="muted small">(${esc(r.answer.model)})</span></h2>${r.answer.error ? `<div class="alert bad">${esc(r.answer.error)}</div>` : `<div class="answer">${esc(r.answer.text).replace(/\[(P|F)(\d+)\]/g, '<span class="chip" style="cursor:pointer" data-jump="$1$2">$1$2</span>')}</div>`}</div>` : ""}
    <div class="grid g2"><div class="card"><h2>Passages (hybrid search) <span class="muted small">${r.ms} ms${r.retrieval ? ` · ${esc(r.retrieval)}` : ""}</span></h2>${r.passages.map((p, i) => `<div id="P${i + 1}" style="margin-bottom:12px"><span class="chip">P${i + 1}</span> ${srcLink(p.sourceId)} <span class="muted small">v${p.v} › ${esc(p.path)}</span><div class="small">${esc(p.text)}</div></div>`).join("")}</div>
    <div class="card"><h2>Graph facts (2 hops)</h2><table><tr><th></th><th>Fact</th><th>Confidence</th><th>Sources</th></tr>${r.graph_facts.map((f, i) => { const [s, rel, d] = f.fact.split(" ");
      return `<tr id="F${i + 1}"><td><span class="chip">F${i + 1}</span></td><td>${elink(s)} <b class="small">${esc(rel)}</b> ${elink(d)}</td><td class="conf-${f.confidence} small">${f.confidence}</td><td class="small">${f.sources.map(esc).join("<br>")}</td></tr>`; }).join("")}</table></div></div>`;
    $$("[data-jump]").forEach(c => c.onclick = () => { const t = document.getElementById(c.dataset.jump); if (t) { t.scrollIntoView({behavior: "smooth", block: "center"}); t.style.background = "#fff4e0"; } }); });
  $("#go").onclick = go; $("#q").addEventListener("keydown", e => { if (e.key === "Enter") go(); });
  $$("[data-q]").forEach(p => p.onclick = () => { $("#q").value = p.dataset.q; go(); });
}

/* ------------------------------------------------------------ router */
async function route() {
  const [r, ...rest] = location.hash.replace(/^#\/?/, "").split("/");
  const arg = rest.length ? decodeURIComponent(rest.join("/")) : null;
  $$("#nav a").forEach(a => a.classList.toggle("on", a.dataset.r === r));
  window.scrollTo(0, 0);
  await guard(async () => {
    if (!S.status) await refreshStatus();
    if (r === "library") await pageLibrary(arg);
    else if (r === "explore") await pageExplore(arg);
    else if (r === "impact") await pageImpact(arg);
    else if (r === "changes") await pageChanges(arg);
    else if (r === "quality") await pageQuality();
    else if (r === "ask") await pageAsk();
    else await pageOverview();
  });
  refreshStatus().catch(() => {});
}
$("#asOf").addEventListener("change", ev => { setAsOf(ev.target.value); route(); });
$("#asOfClear").onclick = () => { setAsOf(""); route(); };
window.addEventListener("hashchange", route);
setAsOf(S.asOf);
startFeed();
route();
