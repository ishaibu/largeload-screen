"""Interactive results dashboard: one self-contained HTML file.

The dashboard shows the results of one `largeload-screen run`. It has no
internet dependencies (no web fonts, no libraries), so it opens offline and can
be emailed or attached to a study file. Every number in it comes from the same
ScreenResult that the JSON and CSV outputs are written from; the page only
arranges and draws them.

Views
    Overview            key numbers, network map colored by the MW one fault there would trip,
                        details of the selected fault bus
    Site strength       Screen 1 table and voltage-change chart
    Fault-dip exposure  Screen 2 retained-voltage grid (sites x fault buses)
    Common-mode trip    Screen 3 ranked faults and co-trip table
    Load-loss dynamics  Screen 4 frequency and voltage plots, with hand estimates
    Method & notes      settings, assumptions and limits
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict
from datetime import datetime, timezone
from html import escape
from pathlib import Path

import numpy as np

from . import __version__

MAX_POINTS = 1500          # time-series points kept for the plots
MAP_W = 1000.0


def dashboard_data(model, sites, result) -> dict:
    """Collect everything the page draws, as plain JSON-ready values."""
    d = result.dips
    data = {
        "tool": "LargeLoad-Screen",
        "version": __version__,
        "network": model.source,
        "run_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "settings": asdict(result.settings),
        "sites": [{"id": s.site_id, "bus": _plain(s.bus), "p_mw": s.p_mw, "q_mvar": round(s.q_mvar, 3),
                   "v_rt": s.ride_through_v_pu, "t_rt": s.ride_through_t_s, "frac": s.trip_fraction,
                   "trip_mw": round(s.trip_mw, 3), "name": s.name} for s in sites],
        "s1": [asdict(r) for r in result.strength],
        "s2": {"fault_buses": [_plain(b) for b in d.fault_buses], "kv": d.fault_kv,
               "retained": np.round(d.retained, 4).tolist(), "trips": d.trips.astype(int).tolist()},
        "s3": result.common.to_dict() if result.common is not None else None,
        "s4": result.dynamic.to_dict() if result.dynamic is not None else None,
        "s4_skipped": result.dynamic_skipped,
        "series": _series(result.dynamic),
        "map": network_map(model),
        "notes": list(result.notes) + (list(result.dynamic.notes) if result.dynamic is not None else []),
    }
    return json.loads(json.dumps(data, default=_plain))


def network_map(model) -> dict:
    """Bus positions (geodata when the network has it, otherwise a computed layout) and branches."""
    net = model.net
    live = [int(b) for b in net.bus.index[net.bus["in_service"]]]
    edges = []
    for df, a, b, kind in (("line", "from_bus", "to_bus", "line"), ("trafo", "hv_bus", "lv_bus", "trafo"),
                           ("impedance", "from_bus", "to_bus", "line")):
        if df in net and len(net[df]):
            for _, r in net[df].iterrows():
                if r["in_service"]:
                    edges.append((int(r[a]), int(r[b]), kind))
    if "switch" in net and len(net.switch):
        for _, s in net.switch.iterrows():
            if s["et"] == "b" and bool(s["closed"]):
                edges.append((int(s["bus"]), int(s["element"]), "tie"))
    pos = _geo_positions(net, live)
    source = "geodata"
    if pos is None:
        pos = _layout(live, edges)
        source = "computed"
    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    span = max(x1 - x0, y1 - y0, 1e-9)
    h = max((y1 - y0) / span * MAP_W, 0.35 * MAP_W)
    nodes = []
    for b in live:
        x, y = pos[b]
        name = net.bus.at[b, "name"]
        star = isinstance(name, str) and name.startswith("star ")
        nodes.append({"i": b, "id": _plain(model.bus_label(b)), "kv": float(net.bus.at[b, "vn_kv"]),
                      "x": round(40 + (x - x0) / span * (MAP_W - 80), 1),
                      "y": round(40 + (y1 - y) / span * (MAP_W - 80), 1) if source == "geodata"
                      else round(40 + (y - y0) / span * (MAP_W - 80), 1),
                      "star": star})
    keep = {n["i"] for n in nodes}
    return {"w": MAP_W, "h": round(h + 80, 1), "layout": source, "nodes": nodes,
            "edges": [[a, b, k] for a, b, k in edges if a in keep and b in keep and a != b]}


def render_dashboard(data: dict) -> str:
    payload = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    title = f"LargeLoad-Screen dashboard - {escape(str(data['network']))}"
    return (_HTML.replace("__TITLE__", title)
                 .replace("__CSS__", _CSS)
                 .replace("__JS__", _JS)
                 .replace("__DATA__", payload))


def write_dashboard(model, sites, result, path) -> Path:
    p = Path(path)
    if p.suffix.lower() not in (".html", ".htm"):
        from .errors import InputError
        raise InputError("--dashboard must end in .html")
    p.write_text(render_dashboard(dashboard_data(model, sites, result)), encoding="utf-8")
    return p


# --------------------------------------------------------------------------- helpers

def _series(dyn) -> dict | None:
    if dyn is None or not dyn.series:
        return None
    t = np.asarray(dyn.series["t_s"])
    step = max(1, int(math.ceil(len(t) / MAX_POINTS)))
    idx = np.arange(0, len(t), step)
    if idx[-1] != len(t) - 1:
        idx = np.append(idx, len(t) - 1)
    out = {"t": np.round(t[idx], 4).tolist(),
           "f": np.round(np.asarray(dyn.series["f_coi_hz"])[idx], 5).tolist(),
           "vmax": np.round(np.asarray(dyn.series["v_max_pu"])[idx], 4).tolist(), "v": {}}
    for k, v in dyn.series.items():
        if k.startswith("v_bus_"):
            out["v"][k[6:-3]] = np.round(np.asarray(v)[idx], 4).tolist()
    return out


def _geo_positions(net, live):
    if "geo" not in net.bus.columns:
        return None
    pos = {}
    for b in live:
        g = net.bus.at[b, "geo"]
        try:
            c = json.loads(g)["coordinates"] if isinstance(g, str) else None
        except (ValueError, KeyError, TypeError):
            c = None
        if not c or len(c) < 2:
            return None
        pos[b] = (float(c[0]), float(c[1]))
    return pos if len(set(pos.values())) == len(pos) else None


def _layout(live, edges):
    import networkx as nx

    g = nx.Graph()
    g.add_nodes_from(live)
    g.add_edges_from((a, b) for a, b, _ in edges)
    if len(live) <= 400:
        pos = nx.kamada_kawai_layout(g)
    else:
        pos = nx.spring_layout(g, seed=1, iterations=60)
    return {b: (float(p[0]), float(p[1])) for b, p in pos.items()}


def _plain(v):
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        f = float(v)
        return f if math.isfinite(f) else None
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, np.ndarray):
        return v.tolist()
    if isinstance(v, (np.bool_,)):
        return bool(v)
    return v if isinstance(v, (int, float, str, bool, type(None), list, dict)) else str(v)


# --------------------------------------------------------------------------- page

_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>__CSS__</style>
</head>
<body class="v-overview">
<div class="app">
<nav class="side" aria-label="Views">
  <div class="brand">LargeLoad-Screen<span class="tag">Large-load screening</span><small id="b-net"></small></div>
  <div class="nav" id="nav"></div>
  <div class="sfoot" id="sfoot"></div>
</nav>
<main class="main">
  <div class="dtop">
    <div class="dhead">
      <div><h1 id="h-title">Large-load screening results</h1><div class="sub" id="h-sub"></div></div>
      <div class="dbtns">
        <label class="phone-nav">View <select id="vsel" aria-label="Choose a view"></select></label>
        <button class="dbtn" id="b-json" type="button">Download data</button>
        <button class="dbtn" id="b-print" type="button">Print / PDF</button>
      </div>
    </div>
    <div class="kpis"><div class="cards" id="kpis"></div></div>
  </div>
  <div class="views">
    <section class="view" data-v="overview" data-label="Overview">
      <div class="ov">
        <div class="panel mapp"><h2>Network map</h2>
          <p class="hint">Each bus is colored by the MW that a fault <em>at that bus</em> would trip across all
          sites (Screen 3). Squares are sites, colored by their Screen 1 flag. Select a bus for details.</p>
          <div class="mapwrap" id="map"></div><div class="legend" id="maplegend"></div></div>
        <div class="panel"><h2 id="det-h">Selected fault</h2><div id="det"></div></div>
      </div>
    </section>
    <section class="view" data-v="s1" data-label="Site strength">
      <div class="panel"><h2>Screen 1 - site strength</h2><div class="tw" id="s1tab"></div></div>
      <div class="panel"><h2>Voltage change if each site trips</h2>
        <p class="hint">Steady-state change after the site trips (largest of the site bus and any other bus),
        against your watch and flag limits; the dot is the instantaneous estimate from the Thevenin impedance.</p>
        <div id="s1chart"></div></div>
    </section>
    <section class="view" data-v="s2" data-label="Fault-dip exposure">
      <div class="panel"><h2>Screen 2 - retained voltage during a fault at each bus</h2>
        <p class="hint">Rows are sites, columns are fault buses. <b class="c-vw">Red</b>: the site trips.
        <b class="c-wk">Amber</b>: within 0.1 pu above its threshold (the dip can deepen during a longer
        fault); not shown for sites whose ride-through time is longer than the clearing time. Hover or tap a cell for the value.</p>
        <div class="tools"><label>Order <select id="s2sort"><option value="bus">bus number</option>
        <option value="mw">MW tripped</option><option value="v">deepest dip</option></select></label></div>
        <div class="tw" id="s2grid"></div></div>
      <div class="panel"><h2>Exposure by site</h2><div class="tw" id="s2tab"></div></div>
    </section>
    <section class="view" data-v="s3" data-label="Common-mode trip">
      <div class="panel"><h2>Screen 3 - MW tripped by one fault</h2><div id="s3sum"></div><div id="s3chart"></div></div>
      <div class="panel"><h2>Sites that trip together</h2>
        <p class="hint">Number of bus faults that trip both sites. The diagonal is each site's own count.</p>
        <div class="tw" id="s3co"></div></div>
    </section>
    <section class="view" data-v="s4" data-label="Load-loss dynamics">
      <div class="panel"><h2>Screen 4 - time-domain simulation of the worst event</h2><div id="s4sum"></div></div>
      <div class="panel"><h2>Frequency (center of inertia)</h2><div id="s4f"></div></div>
      <div class="panel"><h2>Bus voltages</h2><div id="s4v"></div></div>
    </section>
    <section class="view" data-v="notes" data-label="Method &amp; notes">
      <div class="panel"><h2>Settings</h2><div class="tw" id="settab"></div></div>
      <div class="panel"><h2>Method, assumptions and limits</h2><ul id="notes"></ul>
        <p class="hint">LargeLoad-Screen is a screening tool. It shows where to look; it does not replace dynamic,
        EMT (electromagnetic transient) or protection studies, and it does not check compliance with any NERC
        standard or utility requirement. Thresholds and limits are the user's own values.</p></div>
    </section>
  </div>
</main>
</div>
<script id="data" type="application/json">__DATA__</script>
<script>__JS__</script>
</body>
</html>
"""

_CSS = r"""
:root{--bg:#fff;--fg:#1d2939;--muted:#667085;--line:#e4e7ec;--card:#f8f9fb;--page:#eef1f4;
--vw:#d92d20;--wk:#dc6803;--ok:#079455;--vwbg:#fef3f2;--wkbg:#fffaeb;--okbg:#ecfdf3;--accent:#0a9396;--accent2:#077a7d;
--side:#2a2f37;--side-on:#3b424d;--side-fg:#d0d5dd;--side-muted:#a4acb9;--side-mark:#2ec4c7;--grid:#eaecf0}
@media (prefers-color-scheme:dark){:root{--bg:#101828;--fg:#f2f4f7;--muted:#98a2b3;--line:#344054;--card:#1d2939;
--page:#0b1220;--vwbg:#3b1512;--wkbg:#3a2508;--okbg:#0b3321;--side:#1f232a;--side-on:#2e343d;--grid:#243045}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--fg);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif}
h1{font-size:19px;margin:0}h2{font-size:16px;margin:0 0 8px}
.sub,.hint{color:var(--muted);font-size:13px}.hint{margin:0 0 10px}
.c-vw{color:var(--vw)}.c-wk{color:var(--wk)}.c-ok{color:var(--ok)}
.app{display:grid;grid-template-columns:224px minmax(0,1fr);min-height:100vh}
.side{position:sticky;top:0;height:100vh;overflow:auto;background:var(--side);color:var(--side-fg);display:flex;flex-direction:column;padding:18px 0 0;z-index:6}
.brand{padding:0 18px 14px;font-weight:700;font-size:18px;color:#fff}
.brand .tag{display:block;font-weight:500;font-size:12.5px;color:var(--side-fg);margin-top:2px}
.brand small{display:block;font-weight:400;font-size:12px;color:var(--side-muted);margin-top:2px;overflow-wrap:anywhere}
.nav{display:flex;flex-direction:column}
.nav button{font:inherit;font-size:14px;text-align:left;display:flex;justify-content:space-between;align-items:center;gap:8px;
padding:9px 18px;border:0;border-left:3px solid transparent;background:none;color:var(--side-fg);cursor:pointer}
.nav button:hover{background:rgba(255,255,255,.06)}
.nav button[aria-current=page]{background:var(--side-on);border-left-color:var(--side-mark);color:#fff;font-weight:600}
.nav button:focus-visible,.dbtn:focus-visible,select:focus-visible{outline:2px solid var(--side-mark);outline-offset:-2px}
.badge{font-size:11px;font-weight:600;border-radius:999px;padding:1px 7px;background:#4b5563;color:#f2f4f7;font-variant-numeric:tabular-nums}
.badge.vw{background:var(--vw);color:#fff}.badge.wk{background:var(--wk);color:#101828}.badge:empty{display:none}
.sfoot{margin-top:auto;padding:14px 18px;font-size:11.5px;color:var(--side-muted);line-height:1.5}
.main{min-width:0;display:flex;flex-direction:column}
.dtop{position:sticky;top:0;z-index:5;background:var(--bg);border-bottom:1px solid var(--line)}
.dhead{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding:10px 22px;border-bottom:3px solid var(--accent)}
.dbtns{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.dbtn,select{font:inherit;font-size:13px;padding:6px 11px;border-radius:7px;border:1px solid var(--line);background:var(--bg);color:var(--fg);cursor:pointer}
.phone-nav{display:none;font-size:13px;gap:6px;align-items:center}
.kpis{padding:10px 22px 12px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:9px 14px}
.card .k{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.card .v{font-size:21px;font-weight:700;font-variant-numeric:tabular-nums}
.card .v.vw{color:var(--vw)}.card .v.wk{color:var(--wk)}.card .v.ok{color:var(--ok)}
.card .s{font-size:12px;color:var(--muted)}
body:not(.v-overview) .card{padding:5px 12px}body:not(.v-overview) .card .v{font-size:16px}body:not(.v-overview) .card .s{display:none}
.views{padding:14px 22px 26px;flex:1}
.view{display:none}.view.on{display:block}
.panel{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:14px 16px;min-width:0}
.panel+.panel{margin-top:14px}
.ov{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(280px,1fr);gap:14px;align-items:start}
.ov>.panel+.panel{margin-top:0}
.mapwrap{border-radius:8px;background:var(--card);overflow:hidden}
svg{display:block;max-width:100%;height:auto}
.netmap .br{stroke:#98a2b3;stroke-width:2}.netmap .br.trafo{stroke-dasharray:6 4}.netmap .br.tie{stroke-width:3}
.netmap .bus{cursor:pointer}
.netmap .bus circle{stroke:var(--bg);stroke-width:2}
.netmap .bus.sel circle,.netmap .bus.sel rect{stroke:var(--fg);stroke-width:3.5}
.netmap .site{stroke:var(--bg);stroke-width:2}
.netmap text{font-size:13px;fill:var(--fg);paint-order:stroke;stroke:var(--card);stroke-width:3px;pointer-events:none}
.netmap .bus:focus{outline:none}.netmap .bus:focus-visible circle{stroke:var(--accent);stroke-width:4}
.legend{display:flex;gap:6px 14px;flex-wrap:wrap;font-size:12px;color:var(--muted);margin-top:8px;align-items:center}
.legend i{display:inline-block;width:12px;height:12px;border-radius:50%;margin-right:4px;vertical-align:-1px}
.legend i.sq{border-radius:2px}
.ramp{display:inline-block;width:110px;height:10px;border-radius:4px;vertical-align:-1px;margin:0 4px}
table{border-collapse:collapse;width:100%;font-size:13.5px}
th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}
th.rowh{font-size:13.5px;text-transform:none;letter-spacing:0;color:var(--fg)}
th{font-size:11.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.03em;font-weight:600}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.tw{overflow-x:auto}
.pill{display:inline-block;font-size:11.5px;font-weight:600;border-radius:999px;padding:1px 8px}
.pill.flag{background:var(--vwbg);color:var(--vw)}.pill.watch{background:var(--wkbg);color:var(--wk)}.pill.ok{background:var(--okbg);color:var(--ok)}
.dgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px 12px;margin:6px 0 10px}
.dgrid span{display:block;font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.dgrid b{font-variant-numeric:tabular-nums;font-weight:600}
.empty{color:var(--muted);font-size:13px}
.warn{background:var(--wkbg);color:var(--wk);border-radius:8px;padding:8px 12px;font-weight:600;margin:0 0 10px}
.heat{border-collapse:separate;border-spacing:2px;width:auto}
.heat td,.heat th{border:0;padding:0;font-size:11px;text-align:center}
.heat th.r{text-align:right;padding-right:6px;font-size:12px;color:var(--fg);text-transform:none;letter-spacing:0}
.heat th.c{writing-mode:vertical-rl;transform:rotate(180deg);height:44px;font-size:11px;padding-bottom:2px;text-transform:none;letter-spacing:0}
.heat td{width:26px;height:24px;border-radius:3px;font-variant-numeric:tabular-nums;cursor:default}
.heat td.t{background:var(--vw);color:#fff}.heat td.m{background:var(--wk);color:#101828}.heat td.o{background:var(--okbg);color:var(--ok)}
.heat td.own{background:repeating-linear-gradient(45deg,var(--vw),var(--vw) 3px,#b42318 3px,#b42318 6px);color:#fff}
.tools{display:flex;gap:12px;flex-wrap:wrap;font-size:13px;margin:-2px 0 10px}
.chart .ax{stroke:var(--line)}.chart .gl{stroke:var(--grid)}
.chart text{font-size:12px;fill:var(--muted)}
.chart .lim{stroke-dasharray:5 4;stroke-width:1.5}
.keyrow{display:flex;gap:6px 16px;flex-wrap:wrap;font-size:12.5px;color:var(--muted);margin:4px 0 0}
.keyrow i{display:inline-block;width:18px;height:3px;vertical-align:4px;margin-right:5px;border-radius:2px}
ul#notes{padding-left:20px;margin:0 0 10px}ul#notes li{margin:4px 0;font-size:14px}
@media (max-width:900px){
 .app{grid-template-columns:1fr}.side{display:none}.phone-nav{display:flex}
 .ov{grid-template-columns:1fr}.dhead,.kpis,.views{padding-left:12px;padding-right:12px}
 .cards{grid-template-columns:repeat(2,minmax(0,1fr))}
 .dtop{position:static}
}
@media print{
 body{background:#fff}.side,.dbtns,.tools{display:none!important}.app{display:block}
 .dtop{position:static;border:0}.view{display:block!important}.view+.view{margin-top:18px;break-before:page}
 .panel{break-inside:avoid}.ov{grid-template-columns:1fr}.views{padding-top:6px}
 .tw{overflow:visible}table{font-size:10.5px}th,td{white-space:normal;padding:4px 5px}
 .heat td{width:auto;min-width:16px;height:18px;font-size:9px}.heat th.c{font-size:9px}
 .cards{grid-template-columns:repeat(3,1fr)}
 .view::before{content:attr(data-label);display:block;font-size:20px;font-weight:700;margin:6px 0 8px;color:#0a9396}
}
"""

_JS = r"""
(function(){
'use strict';
var D=JSON.parse(document.getElementById('data').textContent);
function q(s){return document.querySelector(s);}
function el(tag,attrs,html){var e=document.createElement(tag);if(attrs)for(var k in attrs)e.setAttribute(k,attrs[k]);if(html!=null)e.innerHTML=html;return e;}
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});}
function fmt(v,d){return (v==null||!isFinite(v))?'n/a':Number(v).toFixed(d);}
function fmtI(v){return (v==null||!isFinite(v))?'n/a':Math.round(v).toLocaleString('en-US');}
var S2=D.s2,S3=D.s3,S4=D.s4,SITES=D.sites,SET=D.settings;
var siteIdx={};SITES.forEach(function(s,i){siteIdx[s.id]=i;});
var mwByFault={},sitesByFault={};
S2.fault_buses.forEach(function(b,j){var mw=0,ids=[];SITES.forEach(function(s,i){if(S2.trips[i][j]){mw+=s.trip_mw;ids.push(s.id);}});mwByFault[b]=mw;sitesByFault[b]=ids;});
var worstMW=S3?S3.worst_mw:0;
function timeSaves(s){return SET.clearing_time_s<=s.t_rt;}
function isNear(s,v,tr){return !tr&&!timeSaves(s)&&v<s.v_rt+0.1;}

/* ---------- header, kpis, navigation ---------- */
q('#b-net').textContent=D.network+' · v'+D.version;
q('#h-sub').textContent=SITES.length+' site(s), '+fmtI(SITES.reduce(function(a,s){return a+s.p_mw;},0))+' MW · '+D.network+' · '+D.run_utc;
q('#sfoot').innerHTML='Screening results, not a study.<br>Thresholds are user values.';
var flagged=D.s1.filter(function(r){return r.flag==='flag';}).length, watched=D.s1.filter(function(r){return r.flag==='watch';}).length;
var cards=[
 ['Sites screened',SITES.length,fmtI(SITES.reduce(function(a,s){return a+s.p_mw;},0))+' MW',''],
 ['Screen 1 flags',flagged+' / '+watched,'flag / watch',flagged?'vw':(watched?'wk':'ok')],
 ['Worst single fault',S3&&S3.worst_fault_bus!=null?fmtI(worstMW)+' MW':'none',S3&&S3.worst_fault_bus!=null?('bus '+S3.worst_fault_bus+': '+S3.worst_sites.join(', ')):'no fault trips a site',S3&&S3.worst_fault_bus!=null?(S3.loss_limit_mw!=null&&worstMW>S3.loss_limit_mw?'vw':'wk'):'ok'],
 ['Faults tripping 2+ sites',S3?S3.faults_tripping_multiple_sites:'n/a','of '+S2.fault_buses.length+' bus faults',S3&&S3.faults_tripping_multiple_sites?'wk':'ok'],
 ['Frequency peak',S4?fmt(S4.f_max_hz,3)+' Hz':'not run',S4?('settled '+fmt(S4.f_end_hz,3)+' Hz'):'Screen 4 skipped',''],
 ['Highest voltage',S4?fmt(S4.v_max_post_pu,3)+' pu':'not run',S4&&S4.v_max_post_bus!=null?('after clearing, bus '+S4.v_max_post_bus):'',S4&&S4.v_max_post_pu>1.1?'wk':'']
];
var K=q('#kpis');cards.forEach(function(c){K.appendChild(el('div',{'class':'card'},'<div class="k">'+esc(c[0])+'</div><div class="v '+c[3]+'">'+esc(c[1])+'</div><div class="s">'+esc(c[2])+'</div>'));});

var views=[].slice.call(document.querySelectorAll('.view')),nav=q('#nav'),vsel=q('#vsel');
var badges={s1:[flagged||watched||'',flagged?'vw':'wk'],s2:[S2.trips.reduce(function(a,r){return a+r.reduce(function(x,y){return x+y;},0);},0)||'','vw'],
 s3:[S3&&S3.faults_tripping_multiple_sites||'','wk'],s4:[S4&&!S4.completed?'!':'', 'vw']};
views.forEach(function(v){var k=v.dataset.v,b=badges[k]||['',''];
 var btn=el('button',{type:'button','data-v':k},'<span>'+v.dataset.label+'</span><span class="badge '+b[1]+'">'+b[0]+'</span>');
 btn.addEventListener('click',function(){show(k);});nav.appendChild(btn);
 vsel.appendChild(el('option',{value:k},v.dataset.label));});
vsel.addEventListener('change',function(){show(vsel.value);});
function show(k){views.forEach(function(v){v.classList.toggle('on',v.dataset.v===k);});
 [].forEach.call(nav.children,function(b){if(b.dataset.v===k)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current');});
 vsel.value=k;document.body.className='v-'+k;if(history.replaceState)history.replaceState(null,'','#'+k);window.scrollTo(0,0);}
q('#b-print').addEventListener('click',function(){window.print();});
q('#b-json').addEventListener('click',function(){var b=new Blob([JSON.stringify(D,null,1)],{type:'application/json'});
 var a=el('a',{href:URL.createObjectURL(b),download:'largeload-screen-results.json'});document.body.appendChild(a);a.click();a.remove();});

/* ---------- network map ---------- */
function heat(mw){if(!(mw>0))return '#c3ccd5';var f=Math.min(mw/(worstMW||mw),1);
 var a=[253,176,34],b=[217,45,32];return 'rgb('+[0,1,2].map(function(i){return Math.round(a[i]+(b[i]-a[i])*f);}).join(',')+')';}
var flagColor={flag:'var(--vw)',watch:'var(--wk)',ok:'var(--ok)'};
var M=D.map,byI={},sel=null;M.nodes.forEach(function(n){byI[n.i]=n;});
var siteAt={};SITES.forEach(function(s,i){var r=D.s1[i];(siteAt[s.bus]=siteAt[s.bus]||[]).push({s:s,r:r});});
function drawMap(){
 var big=M.nodes.length>150, r=big?5:9, svg=['<svg class="netmap" viewBox="0 0 '+M.w+' '+M.h+'" role="img" aria-label="Network map">'];
 M.edges.forEach(function(e){var a=byI[e[0]],b=byI[e[1]];svg.push('<line class="br '+e[2]+'" x1="'+a.x+'" y1="'+a.y+'" x2="'+b.x+'" y2="'+b.y+'"/>');});
 M.nodes.forEach(function(n){
  var faulted=mwByFault.hasOwnProperty(n.id), mw=mwByFault[n.id]||0, st=siteAt[n.id];
  var t=esc((n.star?'Star point ':'Bus ')+n.id+' ('+n.kv+' kV)'+(faulted?(': a fault here trips '+fmtI(mw)+' MW'):''));
  svg.push('<g class="bus" tabindex="0" role="button" data-b="'+esc(n.id)+'" aria-label="'+t+'"><title>'+t+'</title>');
  svg.push('<circle cx="'+n.x+'" cy="'+n.y+'" r="'+(n.star?3:(mw>0?r+3*Math.min(mw/(worstMW||1),1):r))+'" fill="'+(faulted?heat(mw):'#e4e7ec')+'"/>');
  if(st){var w=r*2+4;svg.push('<rect class="site" x="'+(n.x+r)+'" y="'+(n.y-r-w+4)+'" width="'+w+'" height="'+w+'" rx="2" fill="'+flagColor[st[0].r.flag]+'"/>');}
  if(!n.star&&(!big||st||mw>=worstMW*0.999))svg.push('<text x="'+(n.x+r+3)+'" y="'+(n.y+r+12)+'">'+esc(n.id)+'</text>');
  svg.push('</g>');});
 svg.push('</svg>');q('#map').innerHTML=svg.join('');
 [].forEach.call(document.querySelectorAll('.netmap .bus'),function(g){
  g.addEventListener('click',function(){select(g.dataset.b);});
  g.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();select(g.dataset.b);}});});
 q('#maplegend').innerHTML='<span>MW tripped by a fault here: 0 <span class="ramp" style="background:linear-gradient(90deg,'+heat(0.001*worstMW+1e-9)+','+heat(worstMW)+')"></span>'+fmtI(worstMW)+'</span>'+
  '<span><i style="background:#c3ccd5"></i>trips nothing</span><span><i class="sq" style="background:var(--vw)"></i>site: flag</span>'+
  '<span><i class="sq" style="background:var(--wk)"></i>watch</span><span><i class="sq" style="background:var(--ok)"></i>ok</span>'+
  '<span>dashed line: transformer</span>'+(M.layout==='computed'?'<span>layout computed (no coordinates in the case)</span>':'');}
function select(b){
 sel=String(b);[].forEach.call(document.querySelectorAll('.netmap .bus'),function(g){g.classList.toggle('sel',g.dataset.b===sel);});
 var j=S2.fault_buses.map(String).indexOf(sel),out=[];
 q('#det-h').textContent='Fault at bus '+sel;
 if(j<0){q('#det').innerHTML='<p class="empty">This bus was not faulted in Screen 2 (filtered by voltage, or a transformer star point).</p>';return;}
 out.push('<div class="dgrid"><div><span>MW tripped</span><b>'+fmtI(mwByFault[S2.fault_buses[j]])+'</b></div><div><span>Sites tripped</span><b>'+
  sitesByFault[S2.fault_buses[j]].length+' of '+SITES.length+'</b></div><div><span>Nominal voltage</span><b>'+S2.kv[j]+' kV</b></div></div>');
 out.push('<div class="tw"><table><thead><tr><th>Site</th><th class="n">Retained V</th><th class="n">Threshold</th><th>Result</th></tr></thead><tbody>');
 SITES.forEach(function(s,i){var v=S2.retained[i][j],tr=S2.trips[i][j],near=isNear(s,v,tr);
  out.push('<tr><td>'+esc(s.id)+' (bus '+esc(s.bus)+')</td><td class="n">'+fmt(v,3)+' pu</td><td class="n">'+fmt(s.v_rt,2)+' pu'+(s.t_rt>0?(' / '+s.t_rt+' s'):'')+
  '</td><td>'+(tr?'<span class="pill flag">trips</span>':(near?'<span class="pill watch">near</span>':((v<s.v_rt&&timeSaves(s))?'<span class="pill ok">rides through (time)</span>':'<span class="pill ok">rides through</span>')))+'</td></tr>');});
 out.push('</tbody></table></div>');
 if(S4&&String(S4.fault_bus)===sel)out.push('<p class="hint" style="margin-top:10px">This is the event simulated in Screen 4.</p>');
 q('#det').innerHTML=out.join('');}

/* ---------- Screen 1 ---------- */
function s1(){
 var h=['<table><thead><tr><th>Site</th><th class="n">Bus</th><th class="n">MW</th><th class="n">SC MVA</th><th class="n">X/R</th><th class="n">SCR</th>',
  '<th class="n">dV/dP %/100 MW</th><th class="n">dV/dQ %/100 Mvar</th><th class="n">V before pu</th><th class="n">dV inst. %</th><th class="n">dV trip at site %</th>',
  '<th class="n">dV trip max %</th><th class="n">at bus</th><th>Flag</th></tr></thead><tbody>'];
 D.s1.forEach(function(r){h.push('<tr><td>'+esc(r.site_id)+'</td><td class="n">'+esc(r.bus)+'</td><td class="n">'+fmtI(r.p_mw)+'</td><td class="n">'+fmtI(r.scmva)+
  '</td><td class="n">'+fmt(r.x_over_r,1)+'</td><td class="n">'+fmt(r.scr_load,1)+'</td><td class="n">'+fmt(r.dv_dp_pct_per_100mw,2)+'</td><td class="n">'+fmt(r.dv_dq_pct_per_100mvar,2)+
  '</td><td class="n">'+fmt(r.v_pre_pu,3)+'</td><td class="n">'+fmt(r.dv_inst_pct,2)+'</td><td class="n">'+fmt(r.dv_trip_poi_pct,2)+'</td><td class="n">'+fmt(r.dv_trip_max_pct,2)+
  '</td><td class="n">'+esc(r.dv_trip_max_bus)+'</td><td><span class="pill '+r.flag+'">'+r.flag+'</span></td></tr>');});
 h.push('</tbody></table>');q('#s1tab').innerHTML=h.join('');
 var rows=D.s1,W=760,lab=110,bh=26,H=rows.length*bh+46,mx=Math.max(SET.dv_flag_pct*1.25,Math.max.apply(null,rows.map(function(r){return Math.max(Math.abs(r.dv_trip_poi_pct),Math.abs(r.dv_trip_max_pct),Math.abs(r.dv_inst_pct));})))*1.08;
 function X(v){return lab+(W-lab-20)*v/mx;}
 var s=['<svg class="chart" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Voltage change if each site trips">'];
 for(var g=0;g<=mx;g+=niceStep(mx)){s.push('<line class="gl" x1="'+X(g)+'" x2="'+X(g)+'" y1="10" y2="'+(H-26)+'"/><text x="'+X(g)+'" y="'+(H-10)+'" text-anchor="middle">'+g.toFixed(g<1?1:0)+'%</text>');}
 rows.forEach(function(r,i){var y=14+i*bh,v=Math.max(Math.abs(r.dv_trip_poi_pct),Math.abs(r.dv_trip_max_pct));
  s.push('<text x="'+(lab-8)+'" y="'+(y+13)+'" text-anchor="end" style="fill:var(--fg)">'+esc(r.site_id)+'</text>');
  s.push('<rect x="'+lab+'" y="'+(y+2)+'" width="'+Math.max(X(v)-lab,1)+'" height="'+(bh-10)+'" rx="3" fill="'+flagColor[r.flag]+'"><title>'+esc(r.site_id)+': '+v.toFixed(2)+'%</title></rect>');
  s.push('<circle cx="'+X(Math.abs(r.dv_inst_pct))+'" cy="'+(y+bh/2-3)+'" r="4" fill="var(--fg)"><title>instantaneous estimate '+fmt(r.dv_inst_pct,2)+'%</title></circle>');});
 [[SET.dv_watch_pct,'var(--wk)','watch'],[SET.dv_flag_pct,'var(--vw)','flag']].forEach(function(l){s.push('<line class="lim" x1="'+X(l[0])+'" x2="'+X(l[0])+'" y1="6" y2="'+(H-26)+'" stroke="'+l[1]+'"/><text x="'+(X(l[0])+3)+'" y="12" style="fill:'+l[1]+'">'+l[2]+' '+l[0]+'%</text>');});
 s.push('</svg>');q('#s1chart').innerHTML=s.join('');}
function niceStep(mx){var raw=mx/6,p=Math.pow(10,Math.floor(Math.log10(raw))),n=raw/p;return (n<1.5?1:n<3?2:n<7?5:10)*p;}

/* ---------- Screen 2 ---------- */
function s2(){
 var order=S2.fault_buses.map(function(_,j){return j;}),mode=q('#s2sort').value;
 if(mode==='mw')order.sort(function(a,b){return (mwByFault[S2.fault_buses[b]]-mwByFault[S2.fault_buses[a]])||a-b;});
 if(mode==='v'){var mean=function(j){return SITES.reduce(function(a,_,i){return a+S2.retained[i][j];},0);};order.sort(function(a,b){return mean(a)-mean(b)||a-b;});}
 var showNum=order.length<=60,h=['<table class="heat"><thead><tr><th></th>'];
 order.forEach(function(j){h.push('<th class="c">'+esc(S2.fault_buses[j])+'</th>');});
 h.push('</tr></thead><tbody>');
 SITES.forEach(function(s,i){h.push('<tr><th class="r">'+esc(s.id)+'</th>');
  order.forEach(function(j){var v=S2.retained[i][j],tr=S2.trips[i][j],own=String(S2.fault_buses[j])===String(s.bus),cls=own?'own':(tr?'t':(isNear(s,v,tr)?'m':'o'));
   h.push('<td class="'+cls+'" title="'+esc(s.id+', fault at bus '+S2.fault_buses[j]+': '+v.toFixed(3)+' pu (threshold '+s.v_rt+' pu)'+(tr?' - trips':''))+'">'+(showNum?Math.round(v*100):'')+'</td>');});
  h.push('</tr>');});
 h.push('</tbody></table>');q('#s2grid').innerHTML=h.join('')+(showNum?'<p class="hint" style="margin-top:6px">Cell numbers are retained voltage in percent. Striped: fault at the site\'s own bus.</p>':'');}
function s2tab(){var h=['<table><thead><tr><th>Site</th><th class="n">Threshold</th><th class="n">Faults that trip</th><th class="n">Share</th><th class="n">Within 0.1 pu</th><th>Lowest retained voltages (bus: pu)</th></tr></thead><tbody>'];
 SITES.forEach(function(s,i){var n=0,near=0,idx=S2.fault_buses.map(function(_,j){return j;});
  idx.forEach(function(j){if(S2.trips[i][j])n++;else if(isNear(s,S2.retained[i][j],0))near++;});
  idx.sort(function(a,b){return S2.retained[i][a]-S2.retained[i][b];});
  h.push('<tr><td>'+esc(s.id)+'</td><td class="n">'+s.v_rt+' pu'+(s.t_rt>0?' / '+s.t_rt+' s':'')+'</td><td class="n">'+n+' / '+S2.fault_buses.length+'</td><td class="n">'+
   (100*n/S2.fault_buses.length).toFixed(1)+'%</td><td class="n">'+near+'</td><td>'+idx.slice(0,5).map(function(j){return esc(S2.fault_buses[j])+': '+S2.retained[i][j].toFixed(3);}).join(', ')+'</td></tr>');});
 h.push('</tbody></table>');q('#s2tab').innerHTML=h.join('');}

/* ---------- Screen 3 ---------- */
function s3(){
 if(!S3||S3.worst_fault_bus==null){q('#s3sum').innerHTML='<p class="empty">No bus fault trips any site.</p>';q('#s3co').innerHTML='';return;}
 q('#s3sum').innerHTML='<div class="dgrid"><div><span>Worst fault</span><b>bus '+esc(S3.worst_fault_bus)+'</b></div><div><span>MW tripped</span><b>'+fmtI(S3.worst_mw)+' of '+fmtI(S3.total_site_mw)+
  '</b></div><div><span>Sites</span><b>'+esc(S3.worst_sites.join(', '))+'</b></div><div><span>Faults tripping any site</span><b>'+S3.faults_tripping_any+'</b></div><div><span>Loss limit</span><b>'+
  (S3.loss_limit_mw!=null?fmtI(S3.loss_limit_mw)+' MW ('+S3.faults_over_limit.length+' over)':'not set')+'</b></div></div>';
 var F=S3.top_faults,W=760,lab=80,bh=26,H=F.length*bh+64,mx=Math.max(S3.total_site_mw,S3.loss_limit_mw||0)*1.02;
 function X(v){return lab+(W-lab-150)*v/mx;}
 var s=['<svg class="chart" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="MW tripped by the worst faults">'];
 for(var g=0;g<=mx;g+=niceStep(mx)){s.push('<line class="gl" x1="'+X(g)+'" x2="'+X(g)+'" y1="10" y2="'+(H-44)+'"/><text x="'+X(g)+'" y="'+(H-28)+'" text-anchor="middle">'+fmtI(g)+'</text>');}
 F.forEach(function(f,i){var y=14+i*bh,over=S3.loss_limit_mw!=null&&f.mw_tripped>S3.loss_limit_mw;
  s.push('<text x="'+(lab-8)+'" y="'+(y+13)+'" text-anchor="end" style="fill:var(--fg)">bus '+esc(f.fault_bus)+'</text>');
  s.push('<rect x="'+lab+'" y="'+(y+2)+'" width="'+Math.max(X(f.mw_tripped)-lab,1)+'" height="'+(bh-10)+'" rx="3" fill="'+(over?'var(--vw)':'var(--wk)')+'"><title>'+fmtI(f.mw_tripped)+' MW: '+esc(f.sites_tripped.join(', '))+'</title></rect>');
  s.push('<text x="'+(X(f.mw_tripped)+6)+'" y="'+(y+13)+'">'+fmtI(f.mw_tripped)+' MW · '+esc(f.sites_tripped.join(', '))+'</text>');});
 if(S3.loss_limit_mw!=null)s.push('<line class="lim" x1="'+X(S3.loss_limit_mw)+'" x2="'+X(S3.loss_limit_mw)+'" y1="6" y2="'+(H-44)+'" stroke="var(--vw)"/><text x="'+(X(S3.loss_limit_mw)+4)+'" y="'+(H-46)+'" style="fill:var(--vw)">loss limit '+fmtI(S3.loss_limit_mw)+' MW</text>');
 s.push('<text x="'+((lab+W-150)/2)+'" y="'+(H-6)+'" text-anchor="middle">MW tripped (top '+F.length+' faults)</text></svg>');q('#s3chart').innerHTML=s.join('');
 var ids=Object.keys(S3.co_trip),h=['<table><thead><tr><th></th>'];ids.forEach(function(a){h.push('<th class="n">'+esc(a)+'</th>');});h.push('</tr></thead><tbody>');
 ids.forEach(function(a){h.push('<tr><th class="rowh">'+esc(a)+'</th>');ids.forEach(function(b){var v=S3.co_trip[a][b];h.push('<td class="n"'+(a!==b&&v>0?' style="color:var(--wk);font-weight:700"':'')+'>'+v+'</td>');});h.push('</tr>');});
 h.push('</tbody></table>');q('#s3co').innerHTML=h.join('');}

/* ---------- Screen 4 ---------- */
var PAL=['#0a9396','#ae2012','#ee9b00','#005f73','#9b2226','#94d2bd','#ca6702','#3a0ca3'];
function lineChart(target,t,series,opt){
 var W=760,H=300,L=60,R=16,T=14,B=40,ys=[];series.forEach(function(s){s.y.forEach(function(v){if(v!=null&&isFinite(v))ys.push(v);});});
 (opt.hl||[]).forEach(function(h){if(h.v!=null&&isFinite(h.v))ys.push(h.v);});
 var y0=Math.min.apply(null,ys),y1=Math.max.apply(null,ys);if(y1-y0<1e-6){y0-=0.5;y1+=0.5;}var pad=(y1-y0)*0.08;y0-=pad;y1+=pad;
 var t0=t[0],t1=t[t.length-1];function X(v){return L+(W-L-R)*(v-t0)/(t1-t0);}function Y(v){return T+(H-T-B)*(1-(v-y0)/(y1-y0));}
 var s=['<svg class="chart" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="'+esc(opt.label)+'">'],st=niceStep(y1-y0);
 for(var g=Math.ceil(y0/st)*st;g<=y1;g+=st){s.push('<line class="gl" x1="'+L+'" x2="'+(W-R)+'" y1="'+Y(g)+'" y2="'+Y(g)+'"/><text x="'+(L-6)+'" y="'+(Y(g)+4)+'" text-anchor="end">'+g.toFixed(opt.dec)+'</text>');}
 var ts=niceStep(t1-t0);for(var x=Math.ceil(t0/ts)*ts;x<=t1;x+=ts){s.push('<text x="'+X(x)+'" y="'+(H-B+16)+'" text-anchor="middle">'+x.toFixed(ts<1?1:0)+'</text>');}
 s.push('<line class="ax" x1="'+L+'" x2="'+(W-R)+'" y1="'+(H-B)+'" y2="'+(H-B)+'"/><text x="'+((L+W)/2)+'" y="'+(H-6)+'" text-anchor="middle">time (s)</text>');
 s.push('<text x="14" y="'+(H/2)+'" transform="rotate(-90 14 '+(H/2)+')" text-anchor="middle">'+esc(opt.ylabel)+'</text>');
 if(opt.band){var bx=X(Math.max(opt.band.t0,t0)),bw=Math.max(X(opt.band.t1)-bx,2);s.push('<rect x="'+bx+'" y="'+T+'" width="'+bw+'" height="'+(H-T-B)+'" fill="var(--wk)" opacity=".18"/><text x="'+(bx+bw+4)+'" y="'+(T+10)+'">'+esc(opt.band.label)+'</text>');}
 (opt.hl||[]).forEach(function(h){if(h.v==null||!isFinite(h.v))return;s.push('<line class="lim" x1="'+L+'" x2="'+(W-R)+'" y1="'+Y(h.v)+'" y2="'+Y(h.v)+'" stroke="'+h.c+'"/><text x="'+(W-R-4)+'" y="'+(Y(h.v)-5)+'" text-anchor="end" style="fill:'+h.c+'">'+esc(h.label)+'</text>');});
 series.forEach(function(sr){var p=[];for(var i=0;i<t.length;i++){var v=sr.y[i];if(v==null||!isFinite(v))continue;p.push((p.length?'L':'M')+X(t[i]).toFixed(1)+','+Y(v).toFixed(1));}
  s.push('<path d="'+p.join('')+'" fill="none" stroke="'+sr.c+'" stroke-width="'+(sr.w||2)+'"'+(sr.dash?' stroke-dasharray="'+sr.dash+'"':'')+'/>');});
 s.push('</svg>');var key=series.map(function(sr){return '<span><i style="background:'+sr.c+'"></i>'+esc(sr.name)+'</span>';}).concat((opt.hl||[]).filter(function(h){return h.v!=null&&isFinite(h.v);}).map(function(h){return '<span><i style="background:'+h.c+';height:2px"></i>'+esc(h.label)+'</span>';}));
 q(target).innerHTML=s.join('')+'<div class="keyrow">'+key.join('')+'</div>';}
function s4(){
 if(!S4){q('#s4sum').innerHTML='<p class="empty">Screen 4 was not run. '+esc(D.s4_skipped||'')+'</p>';q('#s4f').closest('.panel').style.display='none';q('#s4v').closest('.panel').style.display='none';return;}
 var h=[];if(!S4.completed)h.push('<p class="warn">'+esc(S4.message)+'</p>');
 h.push('<p>'+(S4.mode==='fault'?('Three-phase fault at bus <b>'+esc(S4.fault_bus)+'</b> at t = 1 s, cleared in '+S4.clearing_time_s+' s; '):'No fault; ')+
  '<b>'+fmtI(S4.mw_tripped)+' MW</b> disconnected at t = 1 s ('+esc(S4.sites_tripped.join(', ')||'none')+'). Loads: constant '+esc(S4.load_model)+'.</p>');
 h.push('<div class="dgrid"><div><span>Frequency peak</span><b>'+fmt(S4.f_max_hz,3)+' Hz</b></div><div><span>Settled</span><b>'+fmt(S4.f_end_hz,3)+' Hz</b></div>'+
  '<div><span>Hand estimate, settled</span><b>'+fmt(S4.f0_hz+S4.df_end_hand_hz,3)+' Hz</b></div><div><span>Largest RoCoF</span><b>'+fmt(S4.rocof_max_hz_s,3)+' Hz/s</b></div>'+
  '<div><span>Hand estimate, initial RoCoF</span><b>'+fmt(S4.rocof_hand_hz_s,3)+' Hz/s</b></div><div><span>Highest V after clearing</span><b>'+fmt(S4.v_max_post_pu,3)+' pu (bus '+esc(S4.v_max_post_bus)+')</b></div>'+
  '<div><span>Highest V at end</span><b>'+fmt(S4.v_end_max_pu,3)+' pu (bus '+esc(S4.v_end_max_bus)+')</b></div><div><span>Rotor-angle spread</span><b>'+fmt(S4.angle_spread_max_deg,1)+'°</b></div></div>');
 h.push('<p class="hint">Hand estimates assume constant-power loads and no damping (see Method &amp; notes).</p>');
 q('#s4sum').innerHTML=h.join('');
 var T=D.series;if(!T){return;}
 lineChart('#s4f',T.t,[{name:'center-of-inertia frequency',y:T.f,c:'#0a9396'}],{label:'Frequency',ylabel:'Hz',dec:3,
  hl:[{v:S4.f0_hz,c:'var(--muted)',label:'nominal'},{v:S4.f0_hz+S4.df_end_hand_hz,c:'var(--wk)',label:'hand estimate, settled'}],
  band:evBand()});
 drawV();}
function evBand(){return S4.mode==='fault'?{t0:1,t1:1+S4.clearing_time_s,label:'fault, cleared at '+(1+S4.clearing_time_s).toFixed(2)+' s'}:{t0:1,t1:1.02,label:'sites trip'};}
var vZoom=false;
function drawV(){var T=D.series,t0=vZoom?(S4.mode==='fault'?1+S4.clearing_time_s:1)+0.02:-1,ix=[];
 T.t.forEach(function(v,i){if(v>=t0)ix.push(i);});function pick(a){return ix.map(function(i){return a[i];});}
 var sv=[{name:'highest voltage at any bus',y:pick(T.vmax),c:'var(--muted)',w:1.5,dash:'5 3'}];Object.keys(T.v).forEach(function(b,i){
  var ids=SITES.filter(function(s){return String(s.bus)===b;}).map(function(s){return s.id;});sv.push({name:'bus '+b+(ids.length?' ('+ids.join(', ')+')':''),y:pick(T.v[b]),c:PAL[i%PAL.length]});});
 lineChart('#s4v',pick(T.t),sv,{label:'Bus voltages',ylabel:'pu',dec:vZoom?3:2,hl:[],band:vZoom?null:evBand()});
 var bt=el('div',{'class':'tools',style:'margin:8px 0 0'},'<label><input type="checkbox" id="vzoom"'+(vZoom?' checked':'')+'> Show only after the fault is cleared (zoom on the voltage recovery)</label>');
 q('#s4v').appendChild(bt);q('#vzoom').addEventListener('change',function(e){vZoom=e.target.checked;drawV();});}

/* ---------- notes ---------- */
function notes(){var labels={clearing_time_s:'Fault clearing time (s)',dv_watch_pct:'Voltage-change "watch" limit (%)',dv_flag_pct:'Voltage-change "flag" limit (%)',
 fault_min_kv:'Lowest faulted voltage (kV)',prefault:'Pre-fault voltage (Screen 2)',loss_limit_mw:'Loss limit (MW, Screen 3)'};
 var h=['<table><tbody>'];Object.keys(SET).forEach(function(k){h.push('<tr><th style="text-transform:none;letter-spacing:0">'+esc(labels[k]||k)+'</th><td>'+esc(SET[k]==null?'not set':SET[k])+'</td></tr>');});
 h.push('<tr><th style="text-transform:none;letter-spacing:0">Network</th><td>'+esc(D.network)+'</td></tr><tr><th style="text-transform:none;letter-spacing:0">Tool version</th><td>'+esc(D.version)+'</td></tr></tbody></table>');
 q('#settab').innerHTML=h.join('');q('#notes').innerHTML=D.notes.map(function(n){return '<li>'+esc(n)+'</li>';}).join('');}

drawMap();s1();q('#s2sort').addEventListener('change',s2);s2();s2tab();s3();s4();notes();
var first=S3&&S3.worst_fault_bus!=null?S3.worst_fault_bus:(S2.fault_buses[0]);select(first);
var start=(location.hash||'').slice(1);show(views.some(function(v){return v.dataset.v===start;})?start:'overview');
})();
"""
