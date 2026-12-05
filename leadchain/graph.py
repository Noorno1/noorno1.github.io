"""Module 7 — graph.html: one self-contained offline page (vis-network inlined).

Colour = status, shape = source tier. Clicking a node shows its summary,
source link, parents and children. The digital footprint is collapsed into a
cluster (double-click it, or use the button, to open it).
"""
from __future__ import annotations

import html
import json

import config
from store import safe_write

STATUS_COLORS = {"verified": "#2e7d32", "open": "#1e88e5", "expanding": "#fb8c00",
                 "dead": "#9e9e9e", "needs-public-confirm": "#c62828"}
TIER_SHAPES = {"T1": "square", "T2": "diamond", "T3": "dot", "T4": "triangle"}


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
    # accounts anywhere are part of the footprint cluster
    out |= {l.lead_id for l in case.leads.values() if l.type == "account"}
    return out


def build(case) -> str:
    fp = footprint_ids(case)
    nodes, edges = [], []
    for l in case.leads.values():
        nodes.append({
            "id": l.lead_id,
            "label": f"{l.lead_id}\n{l.type}",
            "shape": TIER_SHAPES.get(l.source_tier, "dot"),
            "color": STATUS_COLORS.get(l.status, "#607d8b"),
            "size": 12 + 10 * float(l.confidence),
            "cluster": "footprint" if l.lead_id in fp else "",
            "d": {"summary": l.summary, "url": l.source_url, "tier": l.source_tier, "status": l.status,
                  "type": l.type, "confidence": l.confidence, "found_by": l.found_by, "depth": l.depth,
                  "notes": l.notes[:400], "parents": l.parents,
                  "children": [c.lead_id for c in case.children(l.lead_id)]},
        })
        for p in l.parents:
            if p in case.leads:
                edges.append({"from": p, "to": l.lead_id, "arrows": "to"})
    data = json.dumps({"nodes": nodes, "edges": edges}).replace("</", "<\\/")
    vis = (config.ROOT / "vendor" / "vis-network.min.js").read_text(encoding="utf-8").replace("</script", "<\\/script")
    title = html.escape(f"LeadChain — {case.meta.get('case_name')}")
    legend = "".join(f'<span><i style="background:{c}"></i>{s}</span>' for s, c in STATUS_COLORS.items())
    shapes = " · ".join(f"{t}={s}" for t, s in TIER_SHAPES.items())
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{{margin:0;font:14px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;display:flex;height:100vh;color:#222}}
#net{{flex:1;border-right:1px solid #ddd}}
#side{{width:380px;padding:14px;overflow:auto;background:#fafafa}}
h1{{font-size:16px;margin:0 0 6px}} .legend span{{margin-right:10px;white-space:nowrap}}
.legend i{{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:4px}}
.k{{color:#666}} a{{color:#1565c0;word-break:break-all}} button{{margin:6px 6px 6px 0}}
.lid{{cursor:pointer;color:#1565c0;text-decoration:underline;margin-right:6px}}
</style></head><body>
<div id="net"></div>
<div id="side">
<h1>{title}</h1>
<div class="legend">{legend}</div>
<div class="k">Shapes: {shapes}</div>
<button id="fp">Open footprint cluster</button><button id="fit">Fit</button>
<div class="k">{len(nodes)} leads · {sum(1 for n in nodes if n['d']['status'] == 'verified')} verified</div>
<hr><div id="info">Click a node.</div>
</div>
<script>{vis}</script>
<script>
const DATA = {data};
const byId = Object.fromEntries(DATA.nodes.map(n => [n.id, n]));
const nodes = new vis.DataSet(DATA.nodes.map(n => ({{...n, title: n.d.summary.slice(0,140)}})));
const edges = new vis.DataSet(DATA.edges);
const net = new vis.Network(document.getElementById('net'), {{nodes, edges}}, {{
  physics: {{stabilization: {{iterations: 250}}, barnesHut: {{gravitationalConstant: -6000, springLength: 120}}}},
  nodes: {{font: {{size: 11}}, borderWidth: 1}}, edges: {{color: '#bbb', smooth: false}},
  interaction: {{hover: true}}
}});
let clustered = false;
function clusterFootprint() {{
  if (!DATA.nodes.some(n => n.cluster === 'footprint')) return;
  net.cluster({{joinCondition: o => o.cluster === 'footprint',
    clusterNodeProperties: {{id: 'cluster:footprint', label: 'Digital footprint\\n(double-click)', shape: 'hexagon',
      color: '#6a1b9a', size: 30, font: {{color: '#222'}}}}}});
  clustered = !!net.body.nodes['cluster:footprint'];
  document.getElementById('fp').textContent = clustered ? 'Open footprint cluster' : 'Footprint (no cluster)';
}}
function esc(s) {{ return String(s ?? '').replace(/[&<>"]/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}})[c]); }}
function ids(list) {{ return list.length ? list.map(i => `<span class="lid" data-id="${{i}}">${{i}}</span>`).join('') : '—'; }}
function show(id) {{
  const n = byId[id]; if (!n) return; const d = n.d;
  const link = /^https?:/.test(d.url) ? `<a href="${{esc(d.url)}}" target="_blank" rel="noopener">${{esc(d.url)}}</a>` : '—';
  document.getElementById('info').innerHTML = `<b>${{id}}</b> · ${{d.type}} · ${{d.tier}} · <b>${{d.status}}</b> · conf ${{d.confidence}}
   <p>${{esc(d.summary)}}</p><div class="k">Source</div>${{link}}
   <div class="k">Found by</div>${{esc(d.found_by)}} (depth ${{d.depth}})
   <div class="k">Parents</div>${{ids(d.parents)}}<div class="k">Children</div>${{ids(d.children)}}
   <div class="k">Notes</div><small>${{esc(d.notes)}}</small>`;
  document.querySelectorAll('.lid').forEach(el => el.onclick = () => {{
    const t = el.dataset.id; if (clustered && byId[t].cluster && net.body.nodes['cluster:footprint']) {{ net.openCluster('cluster:footprint'); clustered = false; }}
    net.selectNodes([t]); net.focus(t, {{scale: 1.1, animation: true}}); show(t); }});
}}
net.on('click', p => {{ if (p.nodes.length && !String(p.nodes[0]).startsWith('cluster:')) show(p.nodes[0]); }});
net.on('doubleClick', p => {{ if (p.nodes.length && net.isCluster(p.nodes[0])) {{ net.openCluster(p.nodes[0]); clustered = false;
  document.getElementById('fp').textContent = 'Close footprint cluster'; }} }});
document.getElementById('fp').onclick = () => {{ if (clustered) {{ net.openCluster('cluster:footprint'); clustered = false;
  document.getElementById('fp').textContent = 'Close footprint cluster'; }} else clusterFootprint(); }};
document.getElementById('fit').onclick = () => net.fit();
clusterFootprint();
</script></body></html>"""


def write(case):
    return safe_write(case.dir / "graph.html", build(case))
