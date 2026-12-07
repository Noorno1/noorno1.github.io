"""Module 7 — graph.html: one self-contained offline page (vis-network inlined).

Design: a light table with a dossier sheet. Colour = status, shape = source
tier. Selecting a lead lights up its chain of custody back to the case root
and dims everything else; the dossier shows the chain, the saved copies of
its sources, and where it leads. The digital footprint is a cluster.
Fonts are macOS system faces (Charter / Iowan Old Style, Avenir Next), so the
page needs no network.
"""
from __future__ import annotations

import html
import json

import config
from store import safe_write

STATUS = {
    "verified": ("#1E7B5A", "Verified"),
    "open": ("#2C5BC7", "Open"),
    "expanding": ("#C98A12", "Expanding"),
    "needs-public-confirm": ("#B3261E", "Needs public confirmation"),
    "namesake?": ("#8A5A9E", "Possible namesake (not this person)"),
    "not-subject": ("#5B3A6B", "Namesake – not the subject (rejected)"),
    "dead": ("#9AA1AA", "Dead end"),
}
TIERS = {
    "T1": ("square", "Court or government record"),
    "T2": ("diamond", "Established news"),
    "T3": ("dot", "OSINT or other"),
    "T4": ("triangle", "Forum or dark web"),
}


def footprint_ids(case) -> set[str]:
    roots = [l.lead_id for l in case.leads.values() if l.found_by == "footprint"]
    out, stack = set(), list(roots)
    while stack:
        cur = stack.pop()
        if cur in out:
            continue
        out.add(cur)
        stack.extend(c.lead_id for c in case.children(cur) if c.type in ("account", "post")
                     or c.found_by in ("whatsmyname", "maigret", "wayback"))
    out |= {l.lead_id for l in case.leads.values() if l.type == "account"}
    return out


def _data(case) -> dict:
    fp = footprint_ids(case)
    root = min(case.leads) if case.leads else ""
    nodes, edges = [], []
    for l in case.leads.values():
        evs = [{"url": e.url, "tier": e.tier, "kind": e.kind, "raw": e.raw_file, "sha": e.raw_sha256[:12]}
               for e in case.evidence_for(l.lead_id)]
        nodes.append({"id": l.lead_id, "root": l.lead_id == root, "fp": l.lead_id in fp,
                      "summary": l.summary, "url": l.source_url, "tier": l.source_tier, "status": l.status,
                      "type": l.type, "conf": float(l.confidence), "by": l.found_by, "depth": l.depth,
                      "notes": l.notes[:500], "parents": [p for p in l.parents if p in case.leads],
                      "children": [c.lead_id for c in case.children(l.lead_id)], "ev": evs})
        for p in l.parents:
            if p in case.leads:
                edges.append({"from": p, "to": l.lead_id})
    m = case.meta
    return {"nodes": nodes, "edges": edges, "status": STATUS, "tiers": TIERS,
            "meta": {"case": m.get("case_name", case.slug), "subject": m["subject"]["name"],
                     "role": m["subject"].get("role", ""), "profile": m["profile"]}}


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>__TITLE__</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{
  --table:#E9EEF1; --grid:#CFD9E0; --ink:#18263A; --ink-2:#4C5D72; --ink-3:#7B8A9C;
  --sheet:#FBFCFD; --rule:#DCE3E9; --focus:#2C5BC7; --cluster:#6B4FA0;
  --serif:Charter,"Iowan Old Style","Palatino Linotype",Georgia,serif;
  --sans:"Avenir Next",Avenir,"Segoe UI",system-ui,-apple-system,sans-serif;
}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--table);color:var(--ink);font:15px/1.5 var(--sans);
  display:grid;grid-template-columns:minmax(0,1fr) 420px;overflow:hidden}
button,input{font:inherit;color:inherit}
:focus-visible{outline:2px solid var(--focus);outline-offset:2px}

/* ---------- light table ---------- */
#table{position:relative;min-height:0;display:flex;flex-direction:column;
  background-color:var(--table);
  background-image:radial-gradient(var(--grid) 1px,transparent 1.2px);
  background-size:22px 22px}
#head{padding:24px 28px 14px;max-width:820px}
#stage{position:relative;flex:1;min-height:0}
#net{position:absolute;inset:0}
h1{font:600 34px/1.1 var(--serif);letter-spacing:-.01em;margin:0 0 6px}
#tally{margin:0 0 16px;color:var(--ink-2);font-size:15px}
#tally b{color:var(--ink);font-weight:600}
#controls{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
#chips{display:inline-flex;flex-wrap:wrap;gap:6px}
#q{width:240px;padding:7px 12px;border:1px solid var(--rule);border-radius:8px;background:rgba(251,252,253,.92)}
#q::placeholder{color:var(--ink-3)}
.chip{display:inline-flex;align-items:center;gap:7px;padding:5px 11px 5px 9px;border-radius:999px;
  border:1px solid var(--rule);background:rgba(251,252,253,.92);cursor:pointer;font-size:13.5px}
.chip[aria-pressed="false"]{opacity:.42;background:transparent}
.chip .n{color:var(--ink-3);font-variant-numeric:tabular-nums}
.sw{width:10px;height:10px;border-radius:50%;flex:none}
#key{position:absolute;left:28px;bottom:22px;display:flex;flex-wrap:wrap;gap:6px 18px;
  font-size:13px;color:var(--ink-2);background:rgba(233,238,241,.85);padding:8px 10px;border-radius:8px}
#key span{display:inline-flex;align-items:center;gap:7px}
#key svg{flex:none}
#tools{position:absolute;right:20px;top:14px;display:flex;gap:6px}
.tool{border:1px solid var(--rule);background:var(--sheet);border-radius:8px;padding:6px 12px;cursor:pointer;font-size:13.5px}
.tool:hover{border-color:var(--ink-3)}
a.tool{color:inherit;text-decoration:none;display:inline-flex;align-items:center}
.tool.primary{background:var(--ink);border-color:var(--ink);color:var(--sheet);font-weight:600}
.tool.primary:hover{background:#2A3D57}
.tool:focus-visible{outline:2px solid #2C5BC7;outline-offset:2px}
div.vis-tooltip{font:13px/1.45 var(--sans)!important;color:var(--ink)!important;background:var(--sheet)!important;
  border:1px solid var(--rule)!important;border-radius:8px!important;padding:8px 10px!important;max-width:320px;
  white-space:normal!important;box-shadow:0 6px 24px rgba(24,38,58,.12)!important}

/* ---------- dossier ---------- */
#dossier{background:var(--sheet);border-left:1px solid var(--rule);overflow:auto;position:relative;
  box-shadow:-10px 0 30px rgba(24,38,58,.06)}
#dossier::before{content:"";position:absolute;left:0;top:0;bottom:0;width:5px;background:var(--edge,var(--rule));
  transition:background .25s}
#sheet{padding:30px 30px 40px 34px}
.empty{color:var(--ink-2);font:17px/1.55 var(--serif);max-width:32ch;margin-top:40vh;transform:translateY(-50%)}
.kind{font-size:14px;color:var(--ink-2);margin:0}
.seal{display:inline-block;margin:10px 0 0;padding:3px 10px;border-radius:999px;font-size:13px;font-weight:600;
  color:#fff;background:var(--edge)}
.lead-id{float:right;color:var(--ink-3);font-size:13px;font-variant-numeric:tabular-nums;margin-top:2px}
.text{font:19px/1.55 var(--serif);margin:18px 0 6px;color:var(--ink);hyphens:auto}
.text.claim::before{content:"\201C";margin-left:-.45em}
.text.claim::after{content:"\201D"}
.conf{display:flex;align-items:center;gap:10px;font-size:13px;color:var(--ink-2);margin:12px 0 0}
.conf i{display:block;height:4px;width:120px;background:var(--rule);border-radius:2px;overflow:hidden}
.conf i b{display:block;height:100%;background:var(--edge)}
h2{font:600 15px/1.3 var(--sans);margin:30px 0 10px;color:var(--ink)}
.src a{color:var(--ink);font-weight:600;text-decoration:none;border-bottom:1px solid var(--rule)}
.src a:hover{border-color:var(--ink)}
.src .full{display:block;color:var(--ink-3);font-size:12.5px;word-break:break-all;margin-top:2px}
.ev{list-style:none;padding:0;margin:10px 0 0;font-size:13.5px;color:var(--ink-2)}
.ev li{padding:6px 0;border-top:1px solid var(--rule)}
.ev a{color:var(--ink-2)}
.chain{list-style:none;margin:0;padding:0;position:relative}
.chain::before{content:"";position:absolute;left:6px;top:10px;bottom:10px;width:2px;background:var(--rule)}
.chain li{position:relative;padding:5px 0 9px 26px}
.chain li::before{content:"";position:absolute;left:1px;top:11px;width:12px;height:12px;border-radius:50%;
  background:var(--dot);border:2px solid var(--sheet)}
.chain li.here .step{font-weight:600;color:var(--ink)}
.step,.kid{all:unset;cursor:pointer;display:block;font-size:14px;line-height:1.4;color:var(--ink-2)}
.step:hover,.kid:hover{color:var(--ink)}
.step:focus-visible,.kid:focus-visible{outline:2px solid var(--focus);outline-offset:2px;border-radius:3px}
.step small,.kid small{color:var(--ink-3);font-variant-numeric:tabular-nums;margin-right:6px}
.kids{list-style:none;margin:0;padding:0}
.kids li{display:flex;gap:9px;align-items:baseline;padding:6px 0;border-top:1px solid var(--rule)}
.kids .sw{transform:translateY(1px)}
.notes{font-size:13px;color:var(--ink-3);white-space:pre-wrap}
.more{all:unset;cursor:pointer;color:var(--focus);font-size:13.5px;margin-top:6px;display:inline-block}

@media (max-width:900px){
  body{grid-template-columns:minmax(0,1fr);grid-template-rows:78vh auto;overflow-x:hidden;overflow-y:auto}
  #table,#head,#controls{min-width:0;max-width:100%}
  #dossier{border-left:0;border-top:1px solid var(--rule)}
  .empty{margin-top:24px;transform:none}
  #head{padding:18px 18px 10px}
  #q{width:100%}
  #chips{flex-wrap:nowrap;overflow-x:auto;width:100%;min-width:0;padding-bottom:2px;scrollbar-width:none}
  .chip{white-space:nowrap}
  #tools{right:12px;top:auto;bottom:12px;left:12px;flex-wrap:wrap;justify-content:flex-end}
  h1{font-size:26px}
  #key{display:none}
}
@media (prefers-reduced-motion:reduce){#dossier::before{transition:none}}
</style></head>
<body>
<main id="table" aria-label="Lead graph">
  <header id="head">
    <h1 id="case"></h1>
    <p id="tally"></p>
    <div id="controls">
      <input id="q" type="search" placeholder="Find a lead, name or domain" aria-label="Find a lead">
      <span id="chips" role="group" aria-label="Show statuses"></span>
    </div>
  </header>
  <div id="stage">
    <div id="net"></div>
    <div id="key" aria-label="Shape shows the source tier"></div>
    <div id="tools">
      <button class="tool" id="fp" type="button">Open footprint</button>
      <button class="tool" id="fit" type="button">Fit to screen</button>
      <a class="tool primary" id="pdf" href="dossier.pdf" download="__PDFNAME__"
         title="The complete case file: subject, record, facts, footprint, photos and every source">Download case file (PDF)</a>
    </div>
  </div>
</main>
<aside id="dossier" aria-live="polite"><div id="sheet"></div></aside>

<script>__VIS__</script>
<script>
const DATA = __DATA__;
const S = DATA.status, T = DATA.tiers, M = DATA.meta;
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
const byId = Object.fromEntries(DATA.nodes.map(n => [n.id, n]));
const rootId = (DATA.nodes.find(n => n.root) || {}).id;
const FONT = '"Avenir Next", Avenir, "Segoe UI", system-ui, sans-serif';
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
const short = (s, n) => (s = String(s || '')).length > n ? s.slice(0, n - 1).trimEnd() + '…' : s;
const host = u => { try { return new URL(u).hostname.replace(/^www\./, ''); } catch (e) { return ''; } };
const col = st => (S[st] || ['#607d8b'])[0];

/* ---------- header ---------- */
document.getElementById('case').textContent = M.case;
document.title = M.case + ' — LeadChain';
const count = st => DATA.nodes.filter(n => n.status === st).length;
const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
document.getElementById('tally').innerHTML =
  `${esc(M.subject)} is the subject. <b>${plural(DATA.nodes.length, 'lead')}</b>, ` +
  `<b>${count('verified')}</b> verified` +
  (count('needs-public-confirm') ? `, ${count('needs-public-confirm')} waiting on public confirmation` : '') +
  (count('namesake?') ? `, ${count('namesake?')} possible namesakes set aside` : '') +
  (count('not-subject') ? `, ${count('not-subject')} namesakes rejected (not the subject)` : '') + '.';

const shown = Object.fromEntries(Object.keys(S).map(k => [k, true]));
const chips = document.getElementById('chips');
Object.entries(S).forEach(([k, [c, label]]) => {
  if (!count(k)) return;
  const b = document.createElement('button');
  b.className = 'chip'; b.type = 'button'; b.setAttribute('aria-pressed', 'true');
  b.innerHTML = `<span class="sw" style="background:${c}"></span>${label} <span class="n">${count(k)}</span>`;
  b.onclick = () => { shown[k] = !shown[k]; b.setAttribute('aria-pressed', shown[k]); applyFilters(); };
  chips.appendChild(b);
});
const shapeSvg = (shape, c = '#18263A') => {
  const s = {square:'<rect x="2" y="2" width="10" height="10" rx="1"/>', diamond:'<path d="M7 1 13 7 7 13 1 7z"/>',
             dot:'<circle cx="7" cy="7" r="5.5"/>', triangle:'<path d="M7 1.5 13 12.5H1z"/>'}[shape];
  return `<svg width="14" height="14" viewBox="0 0 14 14" fill="${c}" aria-hidden="true">${s}</svg>`;
};
document.getElementById('key').innerHTML = Object.values(T).map(([sh, l]) => `<span>${shapeSvg(sh, '#4C5D72')}${l}</span>`).join('');

/* ---------- network ---------- */
function look(n, dim) {
  const c = n.root ? '#18263A' : col(n.status);
  return {
    color: {background: c, border: '#FBFCFD', highlight: {background: c, border: '#18263A'}, hover: {background: c, border: '#18263A'}},
    opacity: dim ? 0.13 : 1,
    font: {color: dim ? 'rgba(24,38,58,.18)' : (n.root ? '#18263A' : '#4C5D72'), size: n.root ? 17 : 11,
           face: FONT, strokeWidth: 3, strokeColor: '#E9EEF1', bold: {face: FONT}}
  };
}
const nodes = new vis.DataSet(DATA.nodes.map(n => Object.assign({
  id: n.id, fp: n.fp,
  label: n.root ? short(M.subject, 32) : n.id,
  shape: n.root ? 'dot' : (T[n.tier] || ['dot'])[0],
  size: n.root ? 26 : 9 + 9 * n.conf,
  borderWidth: 2, borderWidthSelected: 3,
  title: `${short(n.summary, 180)}`,
}, look(n, false))));
const EDGE = 'rgba(24,38,58,.22)';
const edges = new vis.DataSet(DATA.edges.map((e, i) => ({id: 'e' + i, from: e.from, to: e.to, color: {color: EDGE}, width: 1})));
const net = new vis.Network(document.getElementById('net'), {nodes, edges}, {
  layout: {improvedLayout: DATA.nodes.length < 400},
  physics: {solver: 'forceAtlas2Based', forceAtlas2Based: {gravitationalConstant: -60, springLength: 90, avoidOverlap: .4},
            stabilization: {iterations: 400, fit: true}},
  edges: {arrows: {to: {enabled: true, scaleFactor: .45}}, smooth: false, chosen: false},
  interaction: {hover: true, tooltipDelay: 140, keyboard: {enabled: true, bindToWindow: false}},
  nodes: {shadow: {enabled: true, color: 'rgba(24,38,58,.18)', size: 6, x: 0, y: 2}},
});
net.once('stabilizationIterationsDone', () => net.setOptions({physics: false}));

/* ---------- footprint cluster ---------- */
let clustered = false;
const fpBtn = document.getElementById('fp');
function closeFootprint() {
  if (!DATA.nodes.some(n => n.fp)) { fpBtn.hidden = true; return; }
  net.cluster({joinCondition: o => o.fp && !o.hidden,
    clusterNodeProperties: {id: 'cluster:fp', label: 'Digital footprint', shape: 'hexagon', size: 28,
      color: {background: '#6B4FA0', border: '#FBFCFD'}, borderWidth: 2,
      font: {face: FONT, size: 13, color: '#18263A', strokeWidth: 3, strokeColor: '#E9EEF1'},
      title: 'Accounts and profiles. Double-click to open.'}});
  clustered = !!net.body.nodes['cluster:fp'];
  fpBtn.textContent = clustered ? 'Open footprint' : 'Footprint';
  fpBtn.hidden = !clustered;
}
function openFootprint() {
  if (clustered && net.body.nodes['cluster:fp']) net.openCluster('cluster:fp');
  clustered = false; fpBtn.textContent = 'Group footprint';
}
fpBtn.onclick = () => clustered ? openFootprint() : closeFootprint();
net.on('doubleClick', p => { if (p.nodes.length && net.isCluster(p.nodes[0])) openFootprint(); });

/* ---------- chain of custody ---------- */
function ancestors(id) {
  const out = new Set([id]), stack = [id];
  while (stack.length) for (const p of (byId[stack.pop()] || {}).parents || []) if (!out.has(p)) { out.add(p); stack.push(p); }
  return out;
}
function firstChain(id) {
  const chain = [id], seen = new Set([id]);
  let cur = byId[id];
  while (cur && cur.parents.length && !seen.has(cur.parents[0])) { seen.add(cur.parents[0]); chain.unshift(cur.parents[0]); cur = byId[cur.parents[0]]; }
  return chain;
}
function light(id) {
  const lit = id ? ancestors(id) : null;
  if (id) byId[id].children.forEach(c => lit.add(c));
  nodes.update(DATA.nodes.map(n => Object.assign({id: n.id}, look(n, lit && !lit.has(n.id)))));
  edges.update(edges.get().map(e => {
    const onChain = lit && lit.has(e.from) && lit.has(e.to) && (ancestors(id).has(e.to) || e.from === id);
    return {id: e.id, width: onChain ? 3 : 1,
            color: {color: !lit ? EDGE : onChain ? col(byId[id].status) : 'rgba(24,38,58,.06)'}};
  }));
}

/* ---------- dossier ---------- */
const TYPE = {person:'Person', account:'Account', post:'Post', mention:'Mention', document:'Document', media:'Media item',
              place:'Place', date:'Date', claim:'Claim', company:'Company'};
const KIND = {source:'Source copy', corroboration:'Corroborated by', signal:'Confirming signal'};
const sheet = document.getElementById('sheet'), dossier = document.getElementById('dossier');
function emptySheet() {
  dossier.style.setProperty('--edge', 'var(--rule)');
  sheet.innerHTML = `<p class="empty">Select a lead to trace where it came from, what backs it up and where it points next.</p>`;
}
function stepBtn(id, cls) {
  const n = byId[id];
  return `<button class="${cls}" data-id="${id}"><small>${id}</small>${esc(short(n.root ? M.subject + ', case subject' : n.summary, 90))}</button>`;
}
function show(id) {
  const n = byId[id]; if (!n) return;
  const c = n.root ? '#18263A' : col(n.status);
  dossier.style.setProperty('--edge', c);
  const tierLabel = (T[n.tier] || [, 'Unknown source'])[1];
  const what = n.root ? `Case subject` : `${TYPE[n.type] || n.type} from ${tierLabel.toLowerCase()} (${n.tier})`;
  const src = /^https?:/.test(n.url)
    ? `<div class="src"><a href="${esc(n.url)}" target="_blank" rel="noopener">${esc(host(n.url))}</a><span class="full">${esc(n.url)}</span></div>`
    : `<div class="src"><span class="full">No source link. Added by ${esc(n.by)}.</span></div>`;
  const ev = n.ev.length ? `<ul class="ev">${n.ev.map(e => `<li>${KIND[e.kind] || e.kind}: <a href="${esc(e.url)}" target="_blank" rel="noopener">${esc(host(e.url))}</a> (${e.tier})` +
      (e.raw ? `, saved as <a href="${esc(e.raw)}">${esc(e.raw.replace('raw/', ''))}</a>` : '') + `</li>`).join('')}</ul>`
    : `<p class="notes">Not fetched yet, so nothing backs this lead up.</p>`;
  const chain = firstChain(id);
  const kids = n.children.slice(0, 40);
  sheet.innerHTML = `
    <span class="lead-id">${id}</span>
    <p class="kind">${what}</p>
    <span class="seal">${n.root ? 'Root' : (S[n.status] || [, n.status])[1]}</span>
    <p class="text ${n.type === 'claim' ? 'claim' : ''}">${esc(n.summary)}</p>
    <div class="conf">Confidence <i><b style="width:${Math.round(n.conf * 100)}%"></b></i> ${n.conf.toFixed(2)}</div>
    <h2>Source</h2>${src}${ev}
    ${chain.length > 1 ? `<h2>Chain of custody</h2><ol class="chain">${chain.map(x =>
        `<li class="${x === id ? 'here' : ''}" style="--dot:${byId[x].root ? '#18263A' : col(byId[x].status)}">${stepBtn(x, 'step')}</li>`).join('')}</ol>` : ''}
    ${n.parents.length > 1 ? `<h2>Also found through</h2><ul class="kids">${n.parents.slice(1).map(p => `<li><span class="sw" style="background:${col(byId[p].status)}"></span>${stepBtn(p, 'kid')}</li>`).join('')}</ul>` : ''}
    <h2>${kids.length ? `Leads from here (${n.children.length})` : 'Leads from here'}</h2>
    ${kids.length ? `<ul class="kids">${kids.map(k => `<li><span class="sw" style="background:${col(byId[k].status)}"></span>${stepBtn(k, 'kid')}</li>`).join('')}</ul>`
                  : `<p class="notes">Nothing yet. Run <em>expand</em> to follow this lead.</p>`}
    ${n.notes ? `<h2>Notes</h2><p class="notes">${esc(n.notes)}</p>` : ''}
    <p class="notes" style="margin-top:22px">Found by ${esc(n.by)} at depth ${n.depth}.</p>`;
  sheet.querySelectorAll('[data-id]').forEach(b => b.onclick = () => select(b.dataset.id, true));
}
function select(id, focus) {
  const n = byId[id]; if (!n) return;
  if (n.fp && clustered) openFootprint();
  if (n.hidden) { shown[n.status] = true; applyFilters(); syncChips(); }
  net.selectNodes([id]); light(id); show(id);
  if (focus) net.focus(id, {scale: Math.max(net.getScale(), 1), animation: reduce ? false : {duration: 450, easingFunction: 'easeInOutQuad'}});
}
net.on('click', p => {
  const id = p.nodes[0];
  if (!id || String(id).startsWith('cluster:')) { light(null); emptySheet(); return; }
  select(id, false);
});

/* ---------- filters & search ---------- */
function syncChips() { [...chips.querySelectorAll('.chip')].forEach((b, i) => b.setAttribute('aria-pressed', shown[Object.keys(S).filter(count)[i]])); }
function applyFilters() {
  const q = document.getElementById('q').value.trim().toLowerCase();
  const wasClustered = clustered; if (wasClustered) openFootprint();
  nodes.update(DATA.nodes.map(n => {
    const hit = !q || n.id.toLowerCase() === q || n.summary.toLowerCase().includes(q) || (n.url || '').toLowerCase().includes(q);
    n.hidden = !n.root && (!shown[n.status] || !hit);
    return {id: n.id, hidden: n.hidden};
  }));
  if (wasClustered) closeFootprint();
}
const qEl = document.getElementById('q');
qEl.addEventListener('input', applyFilters);
qEl.addEventListener('keydown', e => {
  if (e.key !== 'Enter') return;
  const first = DATA.nodes.find(n => !n.hidden && !n.root);
  if (first) select(first.id, true);
});
document.getElementById('fit').onclick = () => net.fit({animation: !reduce});

emptySheet();
closeFootprint();
</script></body></html>"""


def build(case) -> str:
    data = json.dumps(_data(case)).replace("</", "<\\/")
    vis = (config.ROOT / "vendor" / "vis-network.min.js").read_text(encoding="utf-8").replace("</script", "<\\/script")
    title = html.escape(f"{case.meta.get('case_name', case.slug)} — LeadChain")
    # replace the data placeholder last so text inside the data can never be mistaken for a placeholder
    pdfname = html.escape(f"{case.slug}-case-file.pdf", quote=True)
    return (TEMPLATE.replace("__TITLE__", title).replace("__PDFNAME__", pdfname).replace("__VIS__", vis)
            .replace("__DATA__", data))


def write(case):
    return safe_write(case.dir / "graph.html", case.redact_output(build(case)))
