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
import re
from dataclasses import asdict
from datetime import datetime, timezone
from html import escape
from pathlib import Path

import numpy as np

from . import __version__

MAX_POINTS = 1500          # time-series points kept for the plots
MAX_FRAMES = 500           # frames kept for the animated playback map
MAP_W = 1000.0
LICENSE = "GPL-3.0-or-later"
#: Citation shown in the footer. Until the first Zenodo DOI exists, point to CITATION.cff.
CITE = "see the repository's CITATION.cff"
SHARED_LAYOUT = "layout_ieee39.yaml"


def footer_text() -> str:
    """The one-line footer every LargeLoad-Screen dashboard and report carries."""
    return (f"Screening only \u00b7 LargeLoad-Screen v{__version__} \u00b7 Developed by Shaibu Ibrahim, P.E. "
            f"\u00b7 Cite: {CITE} \u00b7 {LICENSE}")


def dashboard_data(model, sites, result) -> dict:
    """Collect everything the page draws, as plain JSON-ready values."""
    d = result.dips
    events = [_event(ev) for ev in result.dynamics]
    notes = list(result.notes)
    for ev in result.dynamics:
        notes += [n for n in ev.notes if n not in notes]
    data = {
        "tool": "LargeLoad-Screen",
        "version": __version__,
        "footer": footer_text(),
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
        "s4": events,
        "s4_skipped": result.dynamic_skipped,
        "map": network_map(model),
        "notes": notes,
    }
    return json.loads(json.dumps(data, default=_plain))


def network_map(model) -> dict:
    """Bus positions and branches for the map.

    Positions, in order of preference: the suite's shared IEEE 39-bus one-line
    drawing (when the network is the IEEE 39-bus system), geodata stored in the
    network, or a computed layout.
    """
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
    labels = {b: _plain(model.bus_label(b)) for b in live}
    shared = _shared_layout()
    if set(labels.values()) == set(shared):
        pos, source, y_down = {b: shared[labels[b]] for b in live}, "shared IEEE 39-bus one-line", True
    else:
        pos, source, y_down = _geo_positions(net, live), "geodata", False
        if pos is None:
            pos, source, y_down = _layout(live, edges), "computed", True
    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    span = max(x1 - x0, y1 - y0, 1e-9)
    h = max((y1 - y0) / span * (MAP_W - 80), 0.35 * MAP_W)
    gen_buses = _generator_buses(net)
    nodes = []
    for b in live:
        x, y = pos[b]
        name = net.bus.at[b, "name"]
        star = isinstance(name, str) and name.startswith("star ")
        yy = (y - y0) if y_down else (y1 - y)
        nodes.append({"i": b, "id": labels[b], "kv": float(net.bus.at[b, "vn_kv"]),
                      "x": round(40 + (x - x0) / span * (MAP_W - 80), 1), "y": round(40 + yy / span * (MAP_W - 80), 1),
                      "star": star, "gen": b in gen_buses})
    keep = {n["i"] for n in nodes}
    return {"w": MAP_W, "h": round(h + 80, 1), "layout": source, "nodes": nodes,
            "edges": [[a, b, k] for a, b, k in edges if a in keep and b in keep and a != b]}


def render_dashboard(data: dict) -> str:
    payload = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    title = f"LargeLoad-Screen dashboard - {escape(str(data['network']))}"
    return (_HTML.replace("__TITLE__", title)
                 .replace("__FOOTER__", escape(data.get("footer", footer_text())))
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

def _event(dyn) -> dict:
    """One Screen 4 event: its results, plot series and animation frames."""
    out = {"r": dyn.to_dict(), "series": None, "anim": None}
    if not dyn.series:
        return out
    t = np.asarray(dyn.series["t_s"])
    idx = _pick(t, MAX_POINTS)
    out["series"] = {"t": np.round(t[idx], 4).tolist(),
                     "f": np.round(np.asarray(dyn.series["f_coi_hz"])[idx], 5).tolist(),
                     "vmax": np.round(np.asarray(dyn.series["v_max_pu"])[idx], 4).tolist(),
                     "v": {k[6:-3]: np.round(np.asarray(v)[idx], 4).tolist()
                           for k, v in dyn.series.items() if k.startswith("v_bus_")}}
    if "_v_all" in dyn.series:
        fi = _pick(t, MAX_FRAMES)
        v_all = np.asarray(dyn.series["_v_all"])
        out["anim"] = {"t": np.round(t[fi], 4).tolist(),
                       "f": np.round(np.asarray(dyn.series["f_coi_hz"])[fi], 4).tolist(),
                       "v": {str(_plain(b)): np.round(v_all[fi, j], 3).tolist()
                             for j, b in enumerate(dyn.series["_bus_ids"])}}
    return out


def _pick(t, n_max):
    """Indices of at most about n_max points spread over t, always keeping the
    points just before and after the event and fault clearing (steps in time)."""
    step = max(1, int(math.ceil(len(t) / n_max)))
    idx = set(range(0, len(t), step))
    idx.add(len(t) - 1)
    jumps = np.flatnonzero(np.diff(t) < 1e-3)        # ANDES adds points just around events
    for j in jumps:
        idx.update((int(j), int(j) + 1))
    return np.array(sorted(i for i in idx if i < len(t)))


def _generator_buses(net) -> set:
    out = set()
    for table in ("gen", "sgen", "ext_grid"):
        if table in net and len(net[table]):
            df = net[table]
            for _, g in df.iterrows():
                if not g["in_service"]:
                    continue
                if table == "sgen" and not bool(g.get("fault_source", False)):
                    continue                     # inverter-based resources are not drawn as generators
                out.add(int(g["bus"]))
    return out


def _shared_layout() -> dict:
    """Bus positions of the suite's shared IEEE 39-bus one-line drawing (x right, y down)."""
    from importlib import resources

    text = (resources.files("largeload_screen") / "data" / SHARED_LAYOUT).read_text(encoding="utf-8")
    pos, inside = {}, False
    for line in text.splitlines():
        if line.startswith("positions:"):
            inside = True
            continue
        if inside:
            m = re.match(r"\s+(\d+):\s*\[\s*([-\d.]+)\s*,\s*([-\d.]+)\s*\]", line)
            if m:
                pos[int(m.group(1))] = (float(m.group(2)), float(m.group(3)))
            elif line.strip() and not line.startswith(" "):
                break
    return pos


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
      <div><h1>Large-load screening results</h1><div class="sub" id="h-sub"></div></div>
      <div class="dbtns">
        <label class="phone-nav">View <select id="vsel" aria-label="Choose a view"></select></label>
        <button class="dbtn" id="b-csv" type="button" title="Download the main table of this view as CSV">Download CSV</button>
        <button class="dbtn" id="b-json" type="button" title="Download all results as JSON">Download data</button>
        <button class="dbtn" id="b-print" type="button">Print / PDF</button>
      </div>
    </div>
    <div class="kpis"><div class="cards" id="kpis"></div></div>
  </div>
  <div class="views">
    <section class="view" data-v="overview" data-label="Overview">
      <div class="ov">
        <div class="panel"><h2>Network map</h2>
          <p class="hint">Each bus is colored and sized by the MW that a fault <em>at that bus</em> would trip across
          all sites (Screen 3). A pulsing ring marks a fault that trips two or more sites. Squares are generator
          buses, diamonds are sites (labeled with their flag). Select a bus for details.</p>
          <div class="mapwrap" id="map"></div><div class="legend" id="maplegend"></div></div>
        <div class="panel"><h2 id="det-h">Selected fault</h2><div id="det"></div></div>
      </div>
    </section>
    <section class="view" data-v="s1" data-label="Site strength">
      <div class="panel"><h2>Screen 1 - site strength</h2><div class="tw" id="s1tab"></div></div>
      <div class="panel"><h2>Voltage change if each site trips</h2>
        <p class="hint">Steady-state change after the site trips (largest of the site bus and any other bus),
        against the watch and flag limits; the dot is the instantaneous estimate from the Thevenin impedance.</p>
        <div id="s1chart"></div></div>
    </section>
    <section class="view" data-v="s2" data-label="Fault-dip exposure">
      <div class="panel"><h2>Screen 2 - retained voltage during a fault at each bus</h2>
        <p class="hint">Rows are sites, columns are fault buses; numbers are retained voltage in percent.
        <b class="c-vw">Red (T)</b>: the site trips. <b class="c-wk">Amber (N)</b>: within 0.1 pu above its
        threshold (the dip can deepen during a longer fault); not shown for sites whose ride-through time is
        longer than the clearing time. Hover or tap a cell for the value.</p>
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
      <div class="panel"><h2>Screen 4 - time-domain simulation of the worst events</h2>
        <div class="evtabs" id="evtabs" role="tablist" aria-label="Simulated events"></div><div id="s4sum"></div></div>
      <div class="panel" id="s4play"><h2>Playback</h2>
        <p class="hint">Bus voltages during the event. Circles grow and change color as the voltage moves away from
        1.0 pu; the faulted bus is ringed while the fault is on; tripped sites are crossed out.</p>
        <div class="player"><button class="dbtn" id="pp" type="button">&#9654; Play</button>
          <input type="range" id="pslider" min="0" value="0" aria-label="Time">
          <label>Speed <select id="pspeed"><option value="0.25">0.25x</option><option value="0.5">0.5x</option>
          <option value="1" selected>1x</option><option value="2">2x</option><option value="4">4x</option></select></label></div>
        <div class="readout" id="readout"></div>
        <div class="mapwrap" id="vmap"></div><div class="legend" id="vlegend"></div></div>
      <div class="panel"><h2>Frequency (center of inertia)</h2><div id="s4f"></div></div>
      <div class="panel"><h2>Bus voltages</h2><div id="s4v"></div></div>
      <div class="panel" id="s4cmp"><h2>Events compared</h2><div class="tw" id="s4tab"></div></div>
    </section>
    <section class="view" data-v="notes" data-label="Method &amp; notes">
      <div class="panel"><h2>Criteria and settings used</h2><div class="tw" id="settab"></div></div>
      <div class="panel"><h2>Method, assumptions and limits</h2><ul id="notes"></ul>
        <p class="hint">LargeLoad-Screen is a screening tool. It shows where to look; it does not replace dynamic,
        EMT (electromagnetic transient) or protection studies, and it does not check compliance with any NERC
        standard or utility requirement. Default criteria are common screening values, not any ISO, RTO or utility
        criteria; users can override them.</p></div>
    </section>
  </div>
  <footer class="foot">__FOOTER__</footer>
</main>
</div>
<script id="data" type="application/json">__DATA__</script>
<script>__JS__</script>
</body>
</html>
"""

_CSS = r"""
:root{--bg:#fff;--fg:#1d2939;--muted:#667085;--line:#e4e7ec;--card:#f8f9fb;--page:#eef1f4;
--vw:#d92d20;--wk:#dc6803;--ok:#079455;--vwbg:#fef3f2;--wkbg:#fffaeb;--okbg:#ecfdf3;--accent:#0a9396;
--side:#2a2f37;--side-on:#3b424d;--side-fg:#d0d5dd;--side-muted:#a4acb9;--side-mark:#2ec4c7;--grid:#eaecf0;
--node:#c3ccd5;--edge:#98a2b3;--hi:#7a5af8}
@media (prefers-color-scheme:dark){:root{--bg:#101828;--fg:#f2f4f7;--muted:#98a2b3;--line:#344054;--card:#1d2939;
--page:#0b1220;--vwbg:#3b1512;--wkbg:#3a2508;--okbg:#0b3321;--side:#1f232a;--side-on:#2e343d;--grid:#243045;
--node:#667085;--edge:#667085}}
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
.dbtn.on{border-color:var(--accent);color:var(--accent);font-weight:600}
.phone-nav{display:none;font-size:13px;gap:6px;align-items:center}
.kpis{padding:10px 22px 12px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:9px 14px;animation:rise .45s ease both}
.card:nth-child(2){animation-delay:.05s}.card:nth-child(3){animation-delay:.1s}.card:nth-child(4){animation-delay:.15s}.card:nth-child(5){animation-delay:.2s}.card:nth-child(6){animation-delay:.25s}
.card .k{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.card .v{font-size:21px;font-weight:700;font-variant-numeric:tabular-nums}
.card .v.vw{color:var(--vw)}.card .v.wk{color:var(--wk)}.card .v.ok{color:var(--ok)}
.card .s{font-size:12px;color:var(--muted)}
body:not(.v-overview) .card{padding:5px 12px}body:not(.v-overview) .card .v{font-size:16px}body:not(.v-overview) .card .s{display:none}
.views{padding:14px 22px 10px;flex:1}
.view{display:none}.view.on{display:block}
.panel{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:14px 16px;min-width:0}
.panel+.panel{margin-top:14px}
.ov{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(280px,1fr);gap:14px;align-items:start}
.ov>.panel+.panel{margin-top:0}
.foot{color:var(--muted);font-size:12px;padding:6px 22px 18px;overflow-wrap:anywhere}
.mapwrap{border-radius:8px;background:var(--card);overflow:hidden}
svg{display:block;max-width:100%;height:auto}
.netmap .br{stroke:var(--edge);stroke-width:2;stroke-opacity:.8}.netmap .br.trafo{stroke-dasharray:6 4}.netmap .br.tie{stroke-width:3}
.netmap .bus{cursor:pointer}.netmap .bus .shape{stroke:var(--bg);stroke-width:2;transition:fill .15s}
.netmap .bus.sel .shape{stroke:var(--fg);stroke-width:3.5}
.netmap .site{stroke:var(--bg);stroke-width:2}
.netmap .site.tripped{fill:var(--bg)!important;stroke:var(--vw);stroke-width:2.5}
.netmap .xmark{stroke:var(--vw);stroke-width:3;stroke-linecap:round}
.netmap text{font-size:13px;fill:var(--fg);paint-order:stroke;stroke:var(--card);stroke-width:3px;pointer-events:none}
.netmap text.vlab{font-size:12px;font-weight:700}
.netmap .bus:focus{outline:none}.netmap .bus:focus-visible .shape{stroke:var(--accent);stroke-width:4}
.netmap .halo{fill:none;stroke:var(--vw);stroke-width:2.5;transform-box:fill-box;transform-origin:center;animation:pulse 1.8s ease-out 1.1s infinite both;pointer-events:none}
.netmap .fring{fill:none;stroke:var(--vw);stroke-width:4;stroke-dasharray:4 3}
.netmap.anim .br{animation:fade .6s ease both}
.netmap.anim .bus{animation:pop .45s ease-out both;transform-box:fill-box;transform-origin:center}
@keyframes fade{from{opacity:0}}
@keyframes pop{from{opacity:0;transform:scale(.3)}}
@keyframes rise{from{opacity:0;transform:translateY(6px)}}
@keyframes pulse{0%{transform:scale(1);opacity:.9}100%{transform:scale(2.4);opacity:0}}
.legend{display:flex;gap:6px 14px;flex-wrap:wrap;font-size:12px;color:var(--muted);margin-top:8px;align-items:center}
.legend i{display:inline-block;width:12px;height:12px;border-radius:50%;margin-right:4px;vertical-align:-1px}
.legend i.sq{border-radius:2px}.legend i.dm{border-radius:2px;transform:rotate(45deg) scale(.85)}
.legend i.ring{background:none;border:2px solid var(--vw)}
.ramp{display:inline-block;width:110px;height:10px;border-radius:4px;vertical-align:-1px;margin:0 4px}
table{border-collapse:collapse;width:100%;font-size:13.5px}
th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}
th{font-size:11.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.03em;font-weight:600}
th.rowh{font-size:13.5px;text-transform:none;letter-spacing:0;color:var(--fg)}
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
.chart .cursor{stroke:var(--fg);stroke-width:1.5;opacity:.55}
.keyrow{display:flex;gap:6px 16px;flex-wrap:wrap;font-size:12.5px;color:var(--muted);margin:4px 0 0}
.keyrow i{display:inline-block;width:18px;height:3px;vertical-align:4px;margin-right:5px;border-radius:2px}
.evtabs{display:flex;gap:8px;flex-wrap:wrap;margin:2px 0 12px}
.player{display:flex;gap:10px;align-items:center;flex-wrap:wrap;font-size:13px;margin-bottom:6px}
.player input[type=range]{flex:1;min-width:160px;accent-color:var(--accent)}
.readout{font-size:13.5px;font-variant-numeric:tabular-nums;margin:2px 0 8px;min-height:1.5em}
ul#notes{padding-left:20px;margin:0 0 10px}ul#notes li{margin:4px 0;font-size:14px}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
@media (max-width:900px){
 .app{grid-template-columns:1fr}.side{display:none}.phone-nav{display:flex}
 .ov{grid-template-columns:1fr}.dhead,.kpis,.views,.foot{padding-left:12px;padding-right:12px}
 .cards{grid-template-columns:repeat(2,minmax(0,1fr))}
 .dtop{position:static}
}
@media print{
 body{background:#fff}.side,.dbtns,.tools,.player,#s4play{display:none!important}.app{display:block}*{animation:none!important}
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
function qa(s){return [].slice.call(document.querySelectorAll(s));}
function el(tag,attrs,html){var e=document.createElement(tag);if(attrs)for(var k in attrs)e.setAttribute(k,attrs[k]);if(html!=null)e.innerHTML=html;return e;}
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});}
function fmt(v,d){return (v==null||!isFinite(v))?'n/a':Number(v).toFixed(d);}
function fmtI(v){return (v==null||!isFinite(v))?'n/a':Math.round(v).toLocaleString('en-US');}
var REDUCED=window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;
var S2=D.s2,S3=D.s3,EV=D.s4||[],SITES=D.sites,SET=D.settings;
var mwByFault={},sitesByFault={};
S2.fault_buses.forEach(function(b,j){var mw=0,ids=[];SITES.forEach(function(s,i){if(S2.trips[i][j]){mw+=s.trip_mw;ids.push(s.id);}});mwByFault[b]=mw;sitesByFault[b]=ids;});
var worstMW=S3?S3.worst_mw:0;
function timeSaves(s){return SET.clearing_time_s<=s.t_rt;}
function isNear(s,v,tr){return !tr&&!timeSaves(s)&&v<s.v_rt+0.1;}
function hot(b){var n=(sitesByFault[b]||[]).length,mw=mwByFault[b]||0;return n>=2||(SET.loss_limit_mw!=null&&mw>SET.loss_limit_mw);}
var flagColor={flag:'var(--vw)',watch:'var(--wk)',ok:'var(--ok)'};
var siteAt={};SITES.forEach(function(s,i){(siteAt[String(s.bus)]=siteAt[String(s.bus)]||[]).push({s:s,r:D.s1[i]});});

/* ---------- header, kpis, navigation ---------- */
q('#b-net').textContent=D.network+' · v'+D.version;
var totMW=SITES.reduce(function(a,s){return a+s.p_mw;},0);
q('#h-sub').textContent=SITES.length+' site(s), '+fmtI(totMW)+' MW · '+D.network+' · '+D.run_utc;
q('#sfoot').innerHTML='Screening only: results do not replace interconnection studies.';
var flagged=D.s1.filter(function(r){return r.flag==='flag';}).length,watched=D.s1.filter(function(r){return r.flag==='watch';}).length;
var E0=EV.length?EV[0].r:null,has3=S3&&S3.worst_fault_bus!=null;
[['Sites screened',SITES.length,fmtI(totMW)+' MW',''],
 ['Screen 1 flags',flagged+' / '+watched,'flag / watch',flagged?'vw':(watched?'wk':'ok')],
 ['Worst single fault',has3?fmtI(worstMW)+' MW':'none',has3?('bus '+S3.worst_fault_bus+': '+S3.worst_sites.join(', ')):'no fault trips a site',has3?(S3.loss_limit_mw!=null&&worstMW>S3.loss_limit_mw?'vw':'wk'):'ok'],
 ['Faults tripping 2+ sites',S3?S3.faults_tripping_multiple_sites:'n/a','of '+S2.fault_buses.length+' bus faults',S3&&S3.faults_tripping_multiple_sites?'wk':'ok'],
 ['Frequency peak',E0?fmt(E0.f_max_hz,3)+' Hz':'not run',E0?('worst event; settled '+fmt(E0.f_end_hz,3)+' Hz'):'Screen 4 skipped',''],
 ['Highest voltage',E0?fmt(E0.v_max_post_pu,3)+' pu':'not run',E0&&E0.v_max_post_bus!=null?('after clearing, bus '+E0.v_max_post_bus):'',E0&&E0.v_max_post_pu>1.1?'wk':'']
].forEach(function(c){q('#kpis').appendChild(el('div',{'class':'card'},'<div class="k">'+esc(c[0])+'</div><div class="v '+c[3]+'">'+esc(c[1])+'</div><div class="s">'+esc(c[2])+'</div>'));});

var views=qa('.view'),nav=q('#nav'),vsel=q('#vsel'),cur='overview';
var nTrip=S2.trips.reduce(function(a,r){return a+r.reduce(function(x,y){return x+y;},0);},0);
var badges={s1:[flagged||watched||'',flagged?'vw':'wk'],s2:[nTrip||'','vw'],s3:[S3&&S3.faults_tripping_multiple_sites||'','wk'],
 s4:[EV.some(function(e){return !e.r.completed;})?'!':(EV.length>1?EV.length:''),EV.some(function(e){return !e.r.completed;})?'vw':'']};
views.forEach(function(v){var k=v.dataset.v,b=badges[k]||['',''];
 var btn=el('button',{type:'button','data-v':k},'<span>'+v.dataset.label+'</span><span class="badge '+b[1]+'">'+b[0]+'</span>');
 btn.addEventListener('click',function(){show(k);});nav.appendChild(btn);vsel.appendChild(el('option',{value:k},v.dataset.label));});
vsel.addEventListener('change',function(){show(vsel.value);});
function show(k){cur=k;views.forEach(function(v){v.classList.toggle('on',v.dataset.v===k);});
 [].forEach.call(nav.children,function(b){if(b.dataset.v===k)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current');});
 vsel.value=k;document.body.className='v-'+k;if(history.replaceState)history.replaceState(null,'','#'+k);window.scrollTo(0,0);
 if(k!=='s4')stopPlay();}
q('#b-print').addEventListener('click',function(){window.print();});
function download(name,text,type){var b=new Blob([text],{type:type});var a=el('a',{href:URL.createObjectURL(b),download:name});document.body.appendChild(a);a.click();a.remove();}
q('#b-json').addEventListener('click',function(){download('largeload-screen-results.json',JSON.stringify(D,null,1),'application/json');});

/* ---------- CSV of the current view's main table ---------- */
function csvCell(v){v=v==null?'':String(v);return /[",\n]/.test(v)?'"'+v.replace(/"/g,'""')+'"':v;}
function csv(rows){return rows.map(function(r){return r.map(csvCell).join(',');}).join('\r\n')+'\r\n';}
function faultRows(){var h=['fault_bus','kv','mw_tripped','sites_tripped'].concat(SITES.map(function(s){return 'retained_v_pu_'+s.id;}));
 return [h].concat(S2.fault_buses.map(function(b,j){return [b,S2.kv[j],mwByFault[b],sitesByFault[b].join(' ')].concat(SITES.map(function(_,i){return S2.retained[i][j];}));}));}
q('#b-csv').addEventListener('click',function(){var rows,name;
 if(cur==='s1'){var keys=Object.keys(D.s1[0]||{});rows=[keys].concat(D.s1.map(function(r){return keys.map(function(k){return r[k];});}));name='screen1_site_strength.csv';}
 else if(cur==='s3'&&S3){rows=[['rank','fault_bus','kv','mw_tripped','sites_tripped']].concat(S3.top_faults.map(function(f,i){return [i+1,f.fault_bus,f.kv,f.mw_tripped,f.sites_tripped.join(' ')];}));name='screen3_top_faults.csv';}
 else if(cur==='s4'&&EV.length&&EV[curEv].series){var T=EV[curEv].series,vk=Object.keys(T.v);rows=[['t_s','f_coi_hz','v_max_pu'].concat(vk.map(function(b){return 'v_bus_'+b+'_pu';}))].concat(T.t.map(function(t,i){return [t,T.f[i],T.vmax[i]].concat(vk.map(function(b){return T.v[b][i];}));}));name='screen4_event'+(curEv+1)+'_timeseries.csv';}
 else if(cur==='notes'){rows=[['setting','value']].concat(Object.keys(SET).map(function(k){return [k,SET[k]];}));name='settings.csv';}
 else {rows=faultRows();name='screen2_3_by_fault.csv';}
 download(name,csv(rows),'text/csv');});

/* ---------- network map (shared by the overview and the playback) ---------- */
var M=D.map,byI={},big=M.nodes.length>150;M.nodes.forEach(function(n){byI[n.i]=n;});
function heat(mw){if(!(mw>0))return 'var(--node)';var f=Math.min(mw/(worstMW||mw),1),a=[253,176,34],b=[217,45,32];
 return 'rgb('+[0,1,2].map(function(i){return Math.round(a[i]+(b[i]-a[i])*f);}).join(',')+')';}
function drawMap(target,mode,animate){
 var r=big?5:8,n0=M.nodes.length,ne=M.edges.length,stepE=Math.min(18,700/Math.max(ne,1)),stepB=Math.min(25,900/Math.max(n0,1));
 var s=['<svg class="netmap'+(animate&&!REDUCED?' anim':'')+'" viewBox="0 0 '+M.w+' '+M.h+'" role="img" aria-label="'+(mode==='risk'?'Network map: MW tripped by a fault at each bus':'Network map: bus voltages during the event')+'">'];
 M.edges.forEach(function(e,i){var a=byI[e[0]],b=byI[e[1]];s.push('<line class="br '+e[2]+'" x1="'+a.x+'" y1="'+a.y+'" x2="'+b.x+'" y2="'+b.y+'" style="animation-delay:'+Math.round(i*stepE)+'ms"/>');});
 M.nodes.forEach(function(n,i){
  var id=String(n.id),mw=mwByFault[n.id]||0,faulted=mwByFault.hasOwnProperty(n.id),st=siteAt[id],rr=n.star?3:(mode==='risk'&&mw>0?r+4*Math.min(mw/(worstMW||1),1):r);
  var t=(n.star?'Star point ':'Bus ')+n.id+' ('+n.kv+' kV)'+(n.gen?', generator bus':'')+(mode==='risk'&&faulted?(': a fault here trips '+fmtI(mw)+' MW'+(sitesByFault[n.id].length?' ('+sitesByFault[n.id].join(', ')+')':'')):'');
  s.push('<g class="bus" data-b="'+esc(id)+'" tabindex="'+(mode==='risk'?0:-1)+'"'+(mode==='risk'?' role="button"':'')+' aria-label="'+esc(t)+'" style="animation-delay:'+Math.round(300+i*stepB)+'ms"><title>'+esc(t)+'</title>');
  if(mode==='risk'&&hot(n.id))s.push('<circle class="halo" cx="'+n.x+'" cy="'+n.y+'" r="'+(rr+1)+'"/>');
  var fill=mode==='risk'?(faulted?heat(mw):'var(--node)'):'var(--node)';
  if(n.gen&&!n.star)s.push('<rect class="shape" x="'+(n.x-rr)+'" y="'+(n.y-rr)+'" width="'+(2*rr)+'" height="'+(2*rr)+'" rx="2" fill="'+fill+'" data-r="'+rr+'" data-cx="'+n.x+'" data-cy="'+n.y+'"/>');
  else s.push('<circle class="shape" cx="'+n.x+'" cy="'+n.y+'" r="'+rr+'" fill="'+fill+'"/>');
  if(st){var dx=n.x+r+9,dy=n.y-r-9,d=9;st.forEach(function(o,k){var cx=dx+k*20;
    s.push('<polygon class="site" data-site="'+esc(o.s.id)+'" points="'+cx+','+(dy-d)+' '+(cx+d)+','+dy+' '+cx+','+(dy+d)+' '+(cx-d)+','+dy+'" fill="'+flagColor[o.r.flag]+'"/>');
    s.push('<g class="xm" data-site="'+esc(o.s.id)+'" style="display:none"><line class="xmark" x1="'+(cx-6)+'" y1="'+(dy-6)+'" x2="'+(cx+6)+'" y2="'+(dy+6)+'"/><line class="xmark" x1="'+(cx+6)+'" y1="'+(dy-6)+'" x2="'+(cx-6)+'" y2="'+(dy+6)+'"/></g>');});
   s.push('<text x="'+(dx+st.length*20)+'" y="'+(dy+4)+'">'+esc(st.map(function(o){return o.s.id+(mode==='risk'?' · '+o.r.flag:'');}).join(', '))+'</text>');}
  if(mode==='volt')s.push('<circle class="fring" cx="'+n.x+'" cy="'+n.y+'" r="'+(r+8)+'" style="display:none"/>');
  if(!n.star&&(!big||st||(mode==='risk'&&mw>=worstMW*0.999)))s.push('<text x="'+(n.x+r+3)+'" y="'+(n.y+r+13)+'">'+esc(id)+'</text>');
  if(mode==='volt'&&(st||!big))s.push('<text class="vlab" data-vl="'+esc(id)+'" x="'+(n.x-r-3)+'" y="'+(n.y-r-4)+'" text-anchor="end"></text>');
  s.push('</g>');});
 s.push('</svg>');q(target).innerHTML=s.join('');}
function mapLegend(){var lay=M.layout==='computed'?'<span>layout computed (no coordinates in the case)</span>':'';
 q('#maplegend').innerHTML='<span>MW tripped by a fault here: 0 <span class="ramp" style="background:linear-gradient(90deg,'+heat(1e-9)+','+heat(worstMW)+')"></span>'+fmtI(worstMW)+' (bigger = more)</span>'+
 '<span><i class="ring"></i>pulsing ring: trips 2+ sites'+(SET.loss_limit_mw!=null?' or exceeds the loss limit':'')+'</span><span><i style="background:var(--node)"></i>trips nothing</span>'+
 '<span><i class="sq" style="background:var(--node)"></i>generator bus</span><span><i class="dm" style="background:var(--wk)"></i>site (label shows its Screen 1 flag)</span><span>dashed line: transformer</span>'+lay;}
function select(b){
 var sel=String(b);qa('#map .bus').forEach(function(g){g.classList.toggle('sel',g.dataset.b===sel);});
 var j=S2.fault_buses.map(String).indexOf(sel),out=[];q('#det-h').textContent='Fault at bus '+sel;
 if(j<0){q('#det').innerHTML='<p class="empty">This bus was not faulted in Screen 2 (filtered by voltage, or a transformer star point).</p>';return;}
 var fb=S2.fault_buses[j];
 out.push('<div class="dgrid"><div><span>MW tripped</span><b>'+fmtI(mwByFault[fb])+'</b></div><div><span>Sites tripped</span><b>'+sitesByFault[fb].length+' of '+SITES.length+'</b></div><div><span>Nominal voltage</span><b>'+S2.kv[j]+' kV</b></div></div>');
 out.push('<div class="tw"><table><thead><tr><th>Site</th><th class="n">Retained V</th><th class="n">Threshold</th><th>Result</th></tr></thead><tbody>');
 SITES.forEach(function(s,i){var v=S2.retained[i][j],tr=S2.trips[i][j],near=isNear(s,v,tr);
  out.push('<tr><td>'+esc(s.id)+' (bus '+esc(s.bus)+')</td><td class="n">'+fmt(v,3)+' pu</td><td class="n">'+fmt(s.v_rt,2)+' pu'+(s.t_rt>0?(' / '+s.t_rt+' s'):'')+'</td><td>'+
  (tr?'<span class="pill flag">trips</span>':(near?'<span class="pill watch">near</span>':((v<s.v_rt&&timeSaves(s))?'<span class="pill ok">rides through (time)</span>':'<span class="pill ok">rides through</span>')))+'</td></tr>');});
 out.push('</tbody></table></div>');
 var k=EV.map(function(e){return String(e.r.fault_bus);}).indexOf(sel);
 if(k>=0)out.push('<p class="hint" style="margin-top:10px">Simulated in Screen 4 as event '+(k+1)+'. <a href="#s4" id="goev">Open the playback</a></p>');
 q('#det').innerHTML=out.join('');var go=q('#goev');if(go)go.addEventListener('click',function(e){e.preventDefault();pickEvent(k);show('s4');});}
function wireMap(){qa('#map .bus').forEach(function(g){g.addEventListener('click',function(){select(g.dataset.b);});
 g.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();select(g.dataset.b);}});});}

/* ---------- Screen 1 ---------- */
function niceStep(mx){var raw=mx/6,p=Math.pow(10,Math.floor(Math.log10(raw))),n=raw/p;return (n<1.5?1:n<3?2:n<7?5:10)*p;}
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
 function X(v){return lab+(W-lab-60)*v/mx;}
 var s=['<svg class="chart" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Voltage change if each site trips">'];
 for(var g=0;g<=mx;g+=niceStep(mx)){s.push('<line class="gl" x1="'+X(g)+'" x2="'+X(g)+'" y1="10" y2="'+(H-26)+'"/><text x="'+X(g)+'" y="'+(H-10)+'" text-anchor="middle">'+g.toFixed(g<1?1:0)+'%</text>');}
 rows.forEach(function(r,i){var y=14+i*bh,v=Math.max(Math.abs(r.dv_trip_poi_pct),Math.abs(r.dv_trip_max_pct));
  s.push('<text x="'+(lab-8)+'" y="'+(y+13)+'" text-anchor="end" style="fill:var(--fg)">'+esc(r.site_id)+'</text>');
  s.push('<rect x="'+lab+'" y="'+(y+2)+'" width="'+Math.max(X(v)-lab,1)+'" height="'+(bh-10)+'" rx="3" fill="'+flagColor[r.flag]+'"><title>'+esc(r.site_id)+': '+v.toFixed(2)+'% ('+r.flag+')</title></rect>');
  s.push('<text x="'+(X(v)+5)+'" y="'+(y+13)+'">'+v.toFixed(2)+'% '+r.flag+'</text>');
  s.push('<circle cx="'+X(Math.abs(r.dv_inst_pct))+'" cy="'+(y+bh/2-3)+'" r="4" fill="var(--fg)"><title>instantaneous estimate '+fmt(r.dv_inst_pct,2)+'%</title></circle>');});
 [[SET.dv_watch_pct,'var(--wk)','watch'],[SET.dv_flag_pct,'var(--vw)','flag']].forEach(function(l){s.push('<line class="lim" x1="'+X(l[0])+'" x2="'+X(l[0])+'" y1="6" y2="'+(H-26)+'" stroke="'+l[1]+'"/><text x="'+(X(l[0])+3)+'" y="12" style="fill:'+l[1]+'">'+l[2]+' '+l[0]+'%</text>');});
 s.push('</svg>');q('#s1chart').innerHTML=s.join('');}

/* ---------- Screen 2 ---------- */
function s2(){
 var order=S2.fault_buses.map(function(_,j){return j;}),mode=q('#s2sort').value;
 if(mode==='mw')order.sort(function(a,b){return (mwByFault[S2.fault_buses[b]]-mwByFault[S2.fault_buses[a]])||a-b;});
 if(mode==='v'){var mean=function(j){return SITES.reduce(function(a,_,i){return a+S2.retained[i][j];},0);};order.sort(function(a,b){return mean(a)-mean(b)||a-b;});}
 var showNum=order.length<=60,h=['<table class="heat"><thead><tr><th></th>'];
 order.forEach(function(j){h.push('<th class="c">'+esc(S2.fault_buses[j])+'</th>');});h.push('</tr></thead><tbody>');
 SITES.forEach(function(s,i){h.push('<tr><th class="r">'+esc(s.id)+'</th>');
  order.forEach(function(j){var v=S2.retained[i][j],tr=S2.trips[i][j],own=String(S2.fault_buses[j])===String(s.bus),cls=own?'own':(tr?'t':(isNear(s,v,tr)?'m':'o'));
   h.push('<td class="'+cls+'" title="'+esc(s.id+', fault at bus '+S2.fault_buses[j]+': '+v.toFixed(3)+' pu (threshold '+s.v_rt+' pu)'+(tr?' - trips':(cls==='m'?' - near':'')))+'">'+(showNum?Math.round(v*100):(tr?'T':(cls==='m'?'N':'')))+'</td>');});
  h.push('</tr>');});
 h.push('</tbody></table>');q('#s2grid').innerHTML=h.join('')+'<p class="hint" style="margin-top:6px">'+(showNum?'Cell numbers are retained voltage in percent. ':'T = trips, N = near threshold. ')+'Striped: fault at the site\'s own bus (always trips).</p>';}
function s2tab(){var h=['<table><thead><tr><th>Site</th><th class="n">Threshold</th><th class="n">Faults that trip</th><th class="n">Share</th><th class="n">Within 0.1 pu</th><th>Lowest retained voltages (bus: pu)</th></tr></thead><tbody>'];
 SITES.forEach(function(s,i){var n=0,near=0,idx=S2.fault_buses.map(function(_,j){return j;});
  idx.forEach(function(j){if(S2.trips[i][j])n++;else if(isNear(s,S2.retained[i][j],0))near++;});
  idx.sort(function(a,b){return S2.retained[i][a]-S2.retained[i][b];});
  h.push('<tr><td>'+esc(s.id)+'</td><td class="n">'+s.v_rt+' pu'+(s.t_rt>0?' / '+s.t_rt+' s':'')+'</td><td class="n">'+n+' / '+S2.fault_buses.length+'</td><td class="n">'+
   (100*n/S2.fault_buses.length).toFixed(1)+'%</td><td class="n">'+near+'</td><td>'+idx.slice(0,5).map(function(j){return esc(S2.fault_buses[j])+': '+S2.retained[i][j].toFixed(3);}).join(', ')+'</td></tr>');});
 h.push('</tbody></table>');q('#s2tab').innerHTML=h.join('');}

/* ---------- Screen 3 ---------- */
function s3(){
 if(!has3){q('#s3sum').innerHTML='<p class="empty">No bus fault trips any site.</p>';q('#s3co').innerHTML='';return;}
 q('#s3sum').innerHTML='<div class="dgrid"><div><span>Worst fault</span><b>bus '+esc(S3.worst_fault_bus)+'</b></div><div><span>MW tripped</span><b>'+fmtI(S3.worst_mw)+' of '+fmtI(S3.total_site_mw)+
  '</b></div><div><span>Sites</span><b>'+esc(S3.worst_sites.join(', '))+'</b></div><div><span>Faults tripping any site</span><b>'+S3.faults_tripping_any+'</b></div><div><span>Loss limit</span><b>'+
  (S3.loss_limit_mw!=null?fmtI(S3.loss_limit_mw)+' MW ('+S3.faults_over_limit.length+' over)':'not set')+'</b></div></div>';
 var F=S3.top_faults,W=760,lab=80,bh=26,H=F.length*bh+64,mx=Math.max(S3.total_site_mw,S3.loss_limit_mw||0)*1.02;
 function X(v){return lab+(W-lab-190)*v/mx;}
 var s=['<svg class="chart" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="MW tripped by the worst faults">'];
 for(var g=0;g<=mx;g+=niceStep(mx)){s.push('<line class="gl" x1="'+X(g)+'" x2="'+X(g)+'" y1="10" y2="'+(H-44)+'"/><text x="'+X(g)+'" y="'+(H-28)+'" text-anchor="middle">'+fmtI(g)+'</text>');}
 F.forEach(function(f,i){var y=14+i*bh,over=S3.loss_limit_mw!=null&&f.mw_tripped>S3.loss_limit_mw;
  s.push('<text x="'+(lab-8)+'" y="'+(y+13)+'" text-anchor="end" style="fill:var(--fg)">bus '+esc(f.fault_bus)+'</text>');
  s.push('<rect x="'+lab+'" y="'+(y+2)+'" width="'+Math.max(X(f.mw_tripped)-lab,1)+'" height="'+(bh-10)+'" rx="3" fill="'+(over?'var(--vw)':'var(--wk)')+'"><title>'+fmtI(f.mw_tripped)+' MW: '+esc(f.sites_tripped.join(', '))+'</title></rect>');
  s.push('<text x="'+(X(f.mw_tripped)+6)+'" y="'+(y+13)+'">'+fmtI(f.mw_tripped)+' MW'+(over?' (over limit)':'')+' · '+esc(f.sites_tripped.join(', '))+'</text>');});
 if(S3.loss_limit_mw!=null)s.push('<line class="lim" x1="'+X(S3.loss_limit_mw)+'" x2="'+X(S3.loss_limit_mw)+'" y1="6" y2="'+(H-44)+'" stroke="var(--vw)"/><text x="'+(X(S3.loss_limit_mw)+4)+'" y="'+(H-46)+'" style="fill:var(--vw)">loss limit '+fmtI(S3.loss_limit_mw)+' MW</text>');
 s.push('<text x="'+((lab+W-190)/2)+'" y="'+(H-6)+'" text-anchor="middle">MW tripped (top '+F.length+' faults)</text></svg>');q('#s3chart').innerHTML=s.join('');
 var ids=Object.keys(S3.co_trip),h=['<table><thead><tr><th></th>'];ids.forEach(function(a){h.push('<th class="n">'+esc(a)+'</th>');});h.push('</tr></thead><tbody>');
 ids.forEach(function(a){h.push('<tr><th class="rowh">'+esc(a)+'</th>');ids.forEach(function(b){var v=S3.co_trip[a][b];h.push('<td class="n"'+(a!==b&&v>0?' style="color:var(--wk);font-weight:700"':'')+'>'+v+'</td>');});h.push('</tr>');});
 h.push('</tbody></table>');q('#s3co').innerHTML=h.join('');}

/* ---------- Screen 4: charts ---------- */
var PAL=['#0a9396','#ae2012','#ee9b00','#005f73','#9b2226','#2a9d8f','#ca6702','#3a0ca3'];
function lineChart(target,t,series,opt){
 var W=760,H=300,L=60,R=16,T=14,B=40,ys=[];series.forEach(function(s){s.y.forEach(function(v){if(v!=null&&isFinite(v))ys.push(v);});});
 (opt.hl||[]).forEach(function(h){if(h.v!=null&&isFinite(h.v))ys.push(h.v);});
 var y0=Math.min.apply(null,ys),y1=Math.max.apply(null,ys);if(y1-y0<1e-6){y0-=0.5;y1+=0.5;}var pad=(y1-y0)*0.08;y0-=pad;y1+=pad;
 var t0=t[0],t1=t[t.length-1];function X(v){return L+(W-L-R)*(v-t0)/((t1-t0)||1);}function Y(v){return T+(H-T-B)*(1-(v-y0)/(y1-y0));}
 var s=['<svg class="chart" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="'+esc(opt.label)+'">'],st=niceStep(y1-y0);
 for(var g=Math.ceil(y0/st)*st;g<=y1;g+=st){s.push('<line class="gl" x1="'+L+'" x2="'+(W-R)+'" y1="'+Y(g)+'" y2="'+Y(g)+'"/><text x="'+(L-6)+'" y="'+(Y(g)+4)+'" text-anchor="end">'+g.toFixed(opt.dec)+'</text>');}
 var ts=niceStep(t1-t0);for(var x=Math.ceil(t0/ts)*ts;x<=t1+1e-9;x+=ts){s.push('<text x="'+X(x)+'" y="'+(H-B+16)+'" text-anchor="middle">'+x.toFixed(ts<1?1:0)+'</text>');}
 s.push('<line class="ax" x1="'+L+'" x2="'+(W-R)+'" y1="'+(H-B)+'" y2="'+(H-B)+'"/><text x="'+((L+W)/2)+'" y="'+(H-6)+'" text-anchor="middle">time (s)</text>');
 s.push('<text x="14" y="'+(H/2)+'" transform="rotate(-90 14 '+(H/2)+')" text-anchor="middle">'+esc(opt.ylabel)+'</text>');
 if(opt.band&&opt.band.t1>t0){var bx=X(Math.max(opt.band.t0,t0)),bw=Math.max(X(opt.band.t1)-bx,2);s.push('<rect x="'+bx+'" y="'+T+'" width="'+bw+'" height="'+(H-T-B)+'" fill="var(--wk)" opacity=".18"/><text x="'+(bx+bw+4)+'" y="'+(T+10)+'">'+esc(opt.band.label)+'</text>');}
 (opt.hl||[]).forEach(function(h){if(h.v==null||!isFinite(h.v))return;s.push('<line class="lim" x1="'+L+'" x2="'+(W-R)+'" y1="'+Y(h.v)+'" y2="'+Y(h.v)+'" stroke="'+h.c+'"/><text x="'+(W-R-4)+'" y="'+(Y(h.v)-5)+'" text-anchor="end" style="fill:'+h.c+'">'+esc(h.label)+'</text>');});
 series.forEach(function(sr){var p=[];for(var i=0;i<t.length;i++){var v=sr.y[i];if(v==null||!isFinite(v))continue;p.push((p.length?'L':'M')+X(t[i]).toFixed(1)+','+Y(v).toFixed(1));}
  s.push('<path d="'+p.join('')+'" fill="none" stroke="'+sr.c+'" stroke-width="'+(sr.w||2)+'"'+(sr.dash?' stroke-dasharray="'+sr.dash+'"':'')+'/>');});
 s.push('<line class="cursor" x1="'+L+'" x2="'+L+'" y1="'+T+'" y2="'+(H-B)+'" style="display:none"/></svg>');
 var key=series.map(function(sr){return '<span><i style="background:'+sr.c+'"></i>'+esc(sr.name)+'</span>';}).concat((opt.hl||[]).filter(function(h){return h.v!=null&&isFinite(h.v);}).map(function(h){return '<span><i style="background:'+h.c+';height:2px"></i>'+esc(h.label)+'</span>';}));
 q(target).innerHTML=s.join('')+'<div class="keyrow">'+key.join('')+'</div>';
 var cur=q(target+' .cursor');return function(tt){if(tt==null||tt<t0||tt>t1){cur.style.display='none';return;}cur.style.display='';var xx=X(tt);cur.setAttribute('x1',xx);cur.setAttribute('x2',xx);};}

/* ---------- Screen 4: events, playback ---------- */
var curEv=0,cursorF=null,cursorV=null,vZoom=false;
function evBand(R){return R.mode==='fault'?{t0:1,t1:1+R.clearing_time_s,label:'fault, cleared at '+(1+R.clearing_time_s).toFixed(2)+' s'}:{t0:1,t1:1.02,label:'sites trip'};}
function s4(){
 if(!EV.length){q('#s4sum').innerHTML='<p class="empty">Screen 4 was not run. '+esc(D.s4_skipped||'')+'</p>';['#s4play','#s4cmp'].forEach(function(id){q(id).style.display='none';});
  q('#s4f').closest('.panel').style.display='none';q('#s4v').closest('.panel').style.display='none';return;}
 var tabs=q('#evtabs');EV.forEach(function(e,k){var b=el('button',{type:'button','class':'dbtn',role:'tab','data-k':k},'Event '+(k+1)+' · bus '+esc(e.r.fault_bus)+' · '+fmtI(e.r.mw_tripped)+' MW');
  b.addEventListener('click',function(){pickEvent(k);});tabs.appendChild(b);});
 if(EV.length<2)tabs.style.display='none';
 var h=['<table><thead><tr><th>Event</th><th class="n">Fault bus</th><th class="n">MW tripped</th><th>Sites</th><th class="n">f peak Hz</th><th class="n">f settled Hz</th><th class="n">RoCoF Hz/s</th><th class="n">V max after clearing pu</th><th class="n">Angle spread</th><th>Status</th></tr></thead><tbody>'];
 EV.forEach(function(e,k){var R=e.r;h.push('<tr><td>'+(k+1)+'</td><td class="n">'+esc(R.fault_bus==null?'-':R.fault_bus)+'</td><td class="n">'+fmtI(R.mw_tripped)+'</td><td>'+esc(R.sites_tripped.join(', '))+'</td><td class="n">'+fmt(R.f_max_hz,3)+'</td><td class="n">'+fmt(R.f_end_hz,3)+
  '</td><td class="n">'+fmt(R.rocof_max_hz_s,3)+'</td><td class="n">'+fmt(R.v_max_post_pu,3)+' (bus '+esc(R.v_max_post_bus)+')</td><td class="n">'+fmt(R.angle_spread_max_deg,1)+'°</td><td>'+(R.completed?'<span class="pill ok">completed</span>':'<span class="pill flag">not completed</span>')+'</td></tr>');});
 h.push('</tbody></table>');q('#s4tab').innerHTML=h.join('');if(EV.length<2)q('#s4cmp').style.display='none';
 q('#pp').addEventListener('click',function(){playing?stopPlay():startPlay();});
 q('#pslider').addEventListener('input',function(){stopPlay();frame(+this.value);});
 pickEvent(0);}
function pickEvent(k){stopPlay();curEv=k;var E=EV[k],R=E.r;
 qa('#evtabs button').forEach(function(b){var on=+b.dataset.k===k;b.classList.toggle('on',on);b.setAttribute('aria-selected',on?'true':'false');});
 var h=[];if(!R.completed)h.push('<p class="warn">'+esc(R.message)+'</p>');
 h.push('<p>'+(R.mode==='fault'?('Three-phase fault at bus <b>'+esc(R.fault_bus)+'</b> at t = 1 s, cleared in '+R.clearing_time_s+' s; '):('No fault simulated; the sites that trip for a fault at bus <b>'+esc(R.fault_bus)+'</b>: '))+
  '<b>'+fmtI(R.mw_tripped)+' MW</b> disconnected at t = 1 s ('+esc(R.sites_tripped.join(', ')||'none')+'). Loads: constant '+esc(R.load_model)+'.</p>');
 h.push('<div class="dgrid"><div><span>Frequency peak</span><b>'+fmt(R.f_max_hz,3)+' Hz</b></div><div><span>Settled</span><b>'+fmt(R.f_end_hz,3)+' Hz</b></div>'+
  '<div><span>Hand estimate, settled</span><b>'+fmt(R.f0_hz+R.df_end_hand_hz,3)+' Hz</b></div><div><span>Largest RoCoF</span><b>'+fmt(R.rocof_max_hz_s,3)+' Hz/s</b></div>'+
  '<div><span>Hand estimate, initial RoCoF</span><b>'+fmt(R.rocof_hand_hz_s,3)+' Hz/s</b></div><div><span>Highest V after clearing</span><b>'+fmt(R.v_max_post_pu,3)+' pu (bus '+esc(R.v_max_post_bus)+')</b></div>'+
  '<div><span>Highest V at end</span><b>'+fmt(R.v_end_max_pu,3)+' pu (bus '+esc(R.v_end_max_bus)+')</b></div><div><span>Rotor-angle spread</span><b>'+fmt(R.angle_spread_max_deg,1)+'°</b></div></div>');
 h.push('<p class="hint">Hand estimates assume constant-power loads and no damping (see Method &amp; notes).</p>');q('#s4sum').innerHTML=h.join('');
 var T=E.series;if(T){
  cursorF=lineChart('#s4f',T.t,[{name:'center-of-inertia frequency',y:T.f,c:'#0a9396'}],{label:'Frequency',ylabel:'Hz',dec:3,
   hl:[{v:R.f0_hz,c:'var(--muted)',label:'nominal'},{v:R.f0_hz+R.df_end_hand_hz,c:'var(--wk)',label:'hand estimate, settled'}],band:evBand(R)});
  drawV();}
 if(E.anim){q('#s4play').style.display='';drawMap('#vmap','volt',false);var sl=q('#pslider');sl.max=E.anim.t.length-1;sl.value=0;
  q('#vlegend').innerHTML='<span>Voltage: <span class="ramp" style="background:linear-gradient(90deg,#d92d20,#dc6803 45%,var(--node) 70%,var(--node) 80%,#7a5af8)"></span> 0 → 1.0 → 1.1+ pu (circles grow as voltage moves from 1.0 pu)</span>'+
   '<span><i class="ring"></i>faulted bus (dashed, while the fault is on)</span><span><i class="dm" style="background:var(--muted)"></i>site; × = disconnected</span><span>numbers: voltage in pu</span>';frame(0);}
 else{q('#s4play').style.display='none';}}
function drawV(){var E=EV[curEv],R=E.r,T=E.series,t0=vZoom?(R.mode==='fault'?1+R.clearing_time_s:1)+0.02:-1,ix=[];
 T.t.forEach(function(v,i){if(v>=t0)ix.push(i);});function pick(a){return ix.map(function(i){return a[i];});}
 var sv=[{name:'highest voltage at any bus',y:pick(T.vmax),c:'var(--muted)',w:1.5,dash:'5 3'}];Object.keys(T.v).forEach(function(b,i){
  var ids=SITES.filter(function(s){return String(s.bus)===b;}).map(function(s){return s.id;});sv.push({name:'bus '+b+(ids.length?' ('+ids.join(', ')+')':''),y:pick(T.v[b]),c:PAL[i%PAL.length]});});
 cursorV=lineChart('#s4v',pick(T.t),sv,{label:'Bus voltages',ylabel:'pu',dec:vZoom?3:2,hl:[],band:vZoom?null:evBand(R)});
 var bt=el('div',{'class':'tools',style:'margin:8px 0 0'},'<label><input type="checkbox" id="vzoom"'+(vZoom?' checked':'')+'> Show only after the fault is cleared (zoom on the voltage recovery)</label>');
 q('#s4v').appendChild(bt);q('#vzoom').addEventListener('change',function(e){vZoom=e.target.checked;drawV();});}
function vColor(v){if(v==null)return 'var(--node)';
 function mix(a,b,f){return 'rgb('+[0,1,2].map(function(i){return Math.round(a[i]+(b[i]-a[i])*f);}).join(',')+')';}
 var red=[217,45,32],amb=[220,104,3],gry=[195,204,213],vio=[122,90,248];
 if(v<0.5)return mix(red,red,0);if(v<0.85)return mix(red,amb,(v-0.5)/0.35);if(v<0.95)return mix(amb,gry,(v-0.85)/0.1);
 if(v<=1.05)return 'var(--node)';return mix(gry,vio,Math.min((v-1.05)/0.07,1));}
var fi=0,playing=false,raf=null,lastTs=0,simT=0;
function frame(i){var E=EV[curEv],A=E.anim;if(!A)return;fi=Math.max(0,Math.min(i,A.t.length-1));var t=A.t[fi],R=E.r;simT=t;
 var faultOn=R.mode==='fault'&&t>=1&&t<1+R.clearing_time_s,tripped=t>=1;
 qa('#vmap .bus').forEach(function(g){var id=g.dataset.b,vs=A.v[id],v=vs?vs[fi]:null,sh=g.querySelector('.shape'),r0=big?5:8,rr=r0+(v==null?0:Math.min(Math.abs(1-v)*14,8));
  sh.setAttribute('fill',vColor(v));
  if(sh.tagName==='rect'){var cx=+sh.dataset.cx,cy=+sh.dataset.cy;sh.setAttribute('x',cx-rr);sh.setAttribute('y',cy-rr);sh.setAttribute('width',2*rr);sh.setAttribute('height',2*rr);}else sh.setAttribute('r',rr);
  var fr=g.querySelector('.fring');if(fr)fr.style.display=(faultOn&&String(R.fault_bus)===id)?'':'none';
  var vl=g.querySelector('.vlab');if(vl)vl.textContent=(v==null?'':v.toFixed(2));
  qa('#vmap .bus[data-b="'+id+'"] .site').forEach(function(p){var trip=tripped&&R.sites_tripped.indexOf(p.dataset.site)>=0;p.classList.toggle('tripped',trip);});
  qa('#vmap .bus[data-b="'+id+'"] .xm').forEach(function(x){x.style.display=(tripped&&R.sites_tripped.indexOf(x.dataset.site)>=0)?'':'none';});});
 var low=null;SITES.forEach(function(s){var vs=A.v[String(s.bus)];if(vs&&(low==null||vs[fi]<low.v))low={v:vs[fi],id:s.id};});
 q('#readout').innerHTML='t = <b>'+t.toFixed(3)+' s</b> · frequency <b>'+A.f[fi].toFixed(3)+' Hz</b>'+(low?' · lowest site voltage <b>'+low.v.toFixed(3)+' pu</b> ('+esc(low.id)+')':'')+
  (faultOn?' · <b class="c-vw">fault on</b>':(t>=1+(R.mode==='fault'?R.clearing_time_s:0)&&t<1.6?' · fault cleared':''))+(tripped?' · '+fmtI(R.mw_tripped)+' MW disconnected':'');
 q('#pslider').value=fi;if(cursorF)cursorF(t);if(cursorV)cursorV(t);}
function startPlay(){var A=EV[curEv].anim;if(!A)return;if(fi>=A.t.length-1)frame(0);playing=true;q('#pp').innerHTML='&#10074;&#10074; Pause';lastTs=0;raf=requestAnimationFrame(tick);}
function stopPlay(){playing=false;if(raf)cancelAnimationFrame(raf);raf=null;var b=q('#pp');if(b)b.innerHTML='&#9654; Play';}
function tick(ts){if(!playing)return;var A=EV[curEv].anim;if(lastTs){var dt=(ts-lastTs)/1000*(+q('#pspeed').value);
 // slow down automatically around the event so the fault and recovery are visible
 var slow=(simT>=0.95&&simT<=2.0)?0.25:1;simT+=dt*slow;var j=fi;while(j<A.t.length-1&&A.t[j+1]<=simT)j++;if(j!==fi)frame(j);else simT=Math.max(simT,A.t[fi]);
 if(fi>=A.t.length-1){stopPlay();return;}}
 lastTs=ts;raf=requestAnimationFrame(tick);}

/* ---------- notes ---------- */
function notes(){var labels={clearing_time_s:'Fault clearing time (s)',dv_watch_pct:'Voltage-change "watch" limit (%)',dv_flag_pct:'Voltage-change "flag" limit (%)',
 fault_min_kv:'Lowest faulted voltage (kV)',prefault:'Pre-fault voltage (Screen 2)',loss_limit_mw:'Loss limit (MW, Screen 3)'};
 var h=['<table><tbody>'];Object.keys(SET).forEach(function(k){h.push('<tr><th class="rowh">'+esc(labels[k]||k)+'</th><td>'+esc(SET[k]==null?'not set':SET[k])+'</td></tr>');});
 SITES.forEach(function(s){h.push('<tr><th class="rowh">Site '+esc(s.id)+' (bus '+esc(s.bus)+')</th><td>'+fmtI(s.p_mw)+' MW; rides through at or above '+s.v_rt+' pu'+(s.t_rt>0?', or below it for up to '+s.t_rt+' s':'')+'; '+Math.round(s.frac*100)+'% of demand trips</td></tr>');});
 h.push('<tr><th class="rowh">Map layout</th><td>'+esc(M.layout)+'</td></tr><tr><th class="rowh">Network</th><td>'+esc(D.network)+'</td></tr><tr><th class="rowh">Tool version</th><td>'+esc(D.version)+'</td></tr></tbody></table>');
 q('#settab').innerHTML=h.join('');q('#notes').innerHTML=D.notes.map(function(n){return '<li>'+esc(n)+'</li>';}).join('');}

drawMap('#map','risk',true);mapLegend();wireMap();s1();q('#s2sort').addEventListener('change',s2);s2();s2tab();s3();s4();notes();
select(has3?S3.worst_fault_bus:S2.fault_buses[0]);
var start=(location.hash||'').slice(1);show(views.some(function(v){return v.dataset.v===start;})?start:'overview');
})();
"""
