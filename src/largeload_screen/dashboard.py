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
EDITOR_BUS_LIMIT = 300     # the site editor carries the full impedance matrix up to this many nodes
MAX_FRAMES = 500           # frames kept for the animated playback map
MAP_W = 1000.0
LICENSE = "GPL-3.0-or-later"
#: Citation shown in the footer: the Zenodo DOI for all versions (resolves to the latest).
CITE = "doi:10.5281/zenodo.24873744"
CITE_URL = "https://doi.org/10.5281/zenodo.24873744"   # opens the tool's Zenodo page
SHARED_LAYOUT = "layout_ieee39.yaml"


def _footer_html(text: str) -> str:
    """The footer for the page: the DOI is a link to the tool's Zenodo page."""
    html = escape(text)
    link = f'<a href="{CITE_URL}" target="_blank" rel="noopener">{escape(CITE)}</a>'
    return html.replace(escape(CITE), link, 1)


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
        "sites": [_site(s) for s in sites],
        "s1": [asdict(r) for r in result.strength],
        "s2": {"fault_buses": [_plain(b) for b in d.fault_buses], "kv": d.fault_kv,
               "retained": np.round(d.retained, 4).tolist(), "trips": d.trips.astype(int).tolist(),
               "info": _fault_info(model, d)},
        "s3": result.common.to_dict() if result.common is not None else None,
        "s4": events,
        "s4_skipped": result.dynamic_skipped,
        "dyn": _dyn_settings(result),
        "map": network_map(model),
        "notes": notes,
        "ed": editor_data(model, result),
    }
    return json.loads(json.dumps(data, default=_plain))


def _site(s) -> dict:
    pf = s.p_mw / math.hypot(s.p_mw, s.q_mvar) if s.p_mw else 1.0
    return {"id": s.site_id, "bus": _plain(s.bus), "p_mw": s.p_mw, "q_mvar": round(s.q_mvar, 3),
            "pf": round(pf, 6), "lead": s.q_mvar < 0, "v_rt": s.ride_through_v_pu, "t_rt": s.ride_through_t_s,
            "frac": s.trip_fraction, "trip_mw": round(s.trip_mw, 3), "name": s.name,
            "curve": [[v, t] for v, t in s.curve], "ret": s.return_delay_s, "rfrac": s.return_fraction,
            "solar": s.solar_mw, "bess": s.bess_mw, "brate": s.bess_rating_mw, "droop": s.bess_droop_pct,
            "mode": s.onsite_on_trip}


def _dyn_settings(result) -> dict | None:
    d = result.dyn_settings
    if not d:
        return None
    return {"mode": d["mode"], "load_model": d["load_model"], "t_end_s": d["t_end_s"],
            "bess": [[_plain(b), float(mw)] for b, mw in d.get("bess", ())],
            "bess_droop_pct": d.get("bess_droop_pct"), "bess_deadband_hz": d.get("bess_deadband_hz"),
            "bess_compare": d.get("bess_compare", True)}


def _fault_info(model, d) -> list:
    """Fault locations for the page, with pandapower bus indices of line ends for the map."""
    out = []
    for f in d.fault_info or [{"id": b, "kind": "bus", "bus": b} for b in d.fault_buses]:
        g = {"id": _plain(f["id"]), "kind": f["kind"]}
        if f["kind"] == "line":
            g.update({"from": _plain(f["from"]), "to": _plain(f["to"]), "pct": f["pct"],
                      "circuit": f.get("circuit", 1), "fi": int(model.bus_index(f["from"])),
                      "ti": int(model.bus_index(f["to"]))})
        out.append(g)
    return out


def editor_data(model, result) -> dict | None:
    """What the page needs to recompute Screens 1 to 3 for edited sites: the full Z-bus of the
    classical model (small networks only) and how each Screen 2 fault column is built from it."""
    from .zbus import build_model

    if result.settings.prefault != "flat":
        return {"off": "The site editor uses the flat 1.0 pu pre-fault voltage; run without --prefault powerflow "
                       "to use it."}
    zm = build_model(model.net)
    if zm.n > EDITOR_BUS_LIMIT:
        return {"off": f"The site editor is available for networks up to {EDITOR_BUS_LIMIT} buses (this one has "
                       f"{zm.n}); edit the sites file and rerun instead."}
    net = model.net
    eye = np.eye(zm.n, dtype=complex)
    z = zm._lu.solve(eye)
    labels = [None] * zm.n
    for b, p in sorted(zm.pos.items()):
        name = net.bus.at[b, "name"]
        if isinstance(name, str) and name.startswith("star "):
            continue
        if labels[p] is None:
            labels[p] = _plain(model.bus_label(b))
    pos = {str(lab): p for p, lab in enumerate(labels) if lab is not None}
    for b, p in zm.pos.items():            # buses merged by a bus-tie switch share a position
        lab = str(_plain(model.bus_label(b)))
        name = net.bus.at[b, "name"]
        if not (isinstance(name, str) and name.startswith("star ")):
            pos.setdefault(lab, p)
    lines = {li[0]: li for li in zm.lines}
    cols = []
    for f in result.dips.fault_info:
        if f["kind"] == "bus":
            cols.append({"k": "b", "p": pos[str(_plain(f["bus"]))]})
        else:
            idx, fb, tb, zc, _ = lines[f["line"]]
            cols.append({"k": "l", "i": zm.pos[fb], "j": zm.pos[tb], "a": f["pct"] / 100.0,
                         "zr": _g(zc.real), "zi": _g(zc.imag)})
    return {"n": zm.n, "pos": pos, "zr": [_g(x) for x in z.real.ravel()], "zi": [_g(x) for x in z.imag.ravel()],
            "cols": cols}


def _g(x: float) -> float:
    """Seven significant digits: enough for the editor, half the file size."""
    return float(f"{x:.7g}")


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
                 .replace("__FOOTER__", _footer_html(data.get("footer", footer_text())))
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
    if "f_coi_no_bess_hz" in dyn.series:
        out["series"]["f0b"] = np.round(np.asarray(dyn.series["f_coi_no_bess_hz"])[idx], 5).tolist()
    if "bess_mw" in dyn.series:
        out["series"]["pb"] = np.round(np.asarray(dyn.series["bess_mw"])[idx], 2).tolist()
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
<script>try{var t=localStorage.getItem('lls-theme');if(t==='light'||t==='dark')document.documentElement.setAttribute('data-theme',t);}catch(e){}</script>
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
      <div class="dtitle"><h1>Large-load screening results</h1><div class="sub" id="h-sub"></div></div>
      <div class="dbtns">
        <label class="phone-nav"><span class="vh">View</span><select id="vsel" aria-label="Choose a view"></select></label>
        <div class="theme" id="theme" role="group" aria-label="Color theme"><button type="button" data-th="auto" title="Follow the device setting">Auto</button><button type="button" data-th="light">Light</button><button type="button" data-th="dark">Dark</button></div>
        <button class="dbtn" id="b-csv" type="button" title="Download the main table of this view as CSV">CSV</button>
        <button class="dbtn" id="b-json" type="button" title="Download all results as JSON">Data</button>
        <button class="dbtn" id="b-print" type="button" title="Print or save as PDF">Print</button>
      </div>
    </div>
    <div class="edban" id="edban" hidden></div>
    <div class="kpis"><div class="cards" id="kpis"></div></div>
  </div>
  <div class="views">
    <section class="view" data-v="overview" data-label="Overview">
      <div class="grid2 ov">
        <div class="panel"><h2>Network map</h2>
          <p class="hint">Each bus is colored and sized by the MW that a fault <em>at that bus</em> would trip across
          all sites. A pulsing ring marks a fault that trips two or more sites. Squares are generator buses,
          diamonds are sites. Select a bus for details; drag or use + / &minus; to zoom.</p>
          <div class="mapbox" id="map"></div><div class="legend" id="maplegend"></div></div>
        <div class="panel"><h2 id="det-h">Selected fault</h2><div id="det"></div></div>
      </div>
      <div class="panel" id="edpanel"><div class="edhead"><h2>Sites</h2><div class="edbtns">
        <button class="dbtn" id="ed-add" type="button">Add site</button><button class="dbtn" id="ed-reset" type="button">Reset to the run</button>
        <button class="dbtn" id="ed-dl" type="button">Download sites file</button><button class="dbtn" id="ed-dlc" type="button">Download curves file</button></div></div>
        <p class="hint" id="ed-hint"></p><div id="ed-msg" aria-live="polite"></div><div class="rerun" id="ed-rerun" hidden></div><div class="tw" id="ed-tab"></div></div>
    </section>
    <section class="view" data-v="s1" data-label="Site strength">
      <div class="panel"><h2>Screen 1 - site strength</h2><div class="tw" id="s1tab"></div></div>
      <div class="panel"><h2>Voltage change if each site trips</h2>
        <p class="hint">Steady-state change after the site trips (largest of the site bus and any other bus),
        against the watch and flag limits; the dot is the instantaneous estimate from the Thevenin impedance.</p>
        <div class="chartbox" id="s1chart"></div></div>
    </section>
    <section class="view" data-v="s2" data-label="Fault-dip exposure">
      <div class="panel"><h2>Screen 2 - retained voltage during each fault</h2>
        <p class="hint">Rows are sites, columns are faults (at buses, and along lines); numbers are retained voltage in percent.
        <b class="c-vw">Red (T)</b>: the site trips. <b class="c-wk">Amber (N)</b>: within 0.1 pu above its
        threshold (a dip 0.1 pu deeper would trip it; the dip can deepen during a longer fault). Hover or tap a cell for the value.</p>
        <div class="tools"><label>Faults <select id="s2kind"><option value="all">all</option><option value="bus">at buses</option>
        <option value="line">along lines</option></select></label><label>Order <select id="s2sort"><option value="bus">location</option>
        <option value="mw">MW tripped</option><option value="v">deepest dip</option></select></label></div>
        <div class="tw" id="s2grid"></div></div>
      <div class="grid2 rtg"><div class="panel"><h2>Exposure by site</h2><div class="tw" id="s2tab"></div></div>
      <div class="panel"><h2>Ride-through curves</h2><p class="hint">Each site rides through dips above and to the left of
        its line. Sites without a curve have one step (threshold and duration). Dots: the selected fault's retained voltage at
        the clearing time.</p><div class="chartbox" id="rtchart"></div></div></div>
    </section>
    <section class="view" data-v="s3" data-label="Common-mode trip">
      <div class="panel"><h2>Screen 3 - MW tripped by one fault</h2><div id="s3sum"></div>
        <div class="grid2 s3g"><div><div class="chartbox" id="s3chart"></div>
        <h3 class="mt">Distinct trip sets</h3><p class="hint">Faults that trip exactly the same sites; Screen 4
        simulates the worst fault of each set.</p><div class="tw" id="s3sets"></div></div>
        <div><h3>Sites that trip together</h3><p class="hint">Number of faults that trip both sites; the diagonal is
        each site's own count.</p><div class="tw" id="s3co"></div></div></div></div>
    </section>
    <section class="view" data-v="s4" data-label="Load-loss dynamics">
      <div class="panel"><div class="s4head"><h2>Screen 4 - time-domain simulation of the worst events</h2>
        <div class="evtabs" id="evtabs" role="tablist" aria-label="Simulated events"></div></div>
        <div id="s4sum"></div><p class="hint" id="evhint"></p></div>
      <div class="grid2 s4g">
        <div class="panel" id="s4play"><h2>Playback</h2>
          <div class="player"><button class="dbtn pbtn" id="pp" type="button" aria-label="Play">&#9654;</button>
            <input type="range" id="pslider" min="0" value="0" aria-label="Time">
            <label class="spd"><span class="vh">Speed</span><select id="pspeed" aria-label="Playback speed"><option value="0.25">0.25x</option><option value="0.5">0.5x</option>
            <option value="1" selected>1x</option><option value="2">2x</option><option value="4">4x</option></select></label></div>
          <div class="readout" id="readout"></div>
          <div class="mapbox" id="vmap"></div><div class="legend" id="vlegend"></div></div>
        <div class="panel"><h2>Frequency (center of inertia)</h2><div class="chartbox" id="s4f"></div>
          <h2 class="h2b">Bus voltages</h2><div class="chartbox" id="s4v"></div>
          <label class="tools zoomck"><input type="checkbox" id="vzoom"> Only after the fault is cleared (zoom on the recovery)</label>
          <div id="s4bwrap" hidden><h2 class="h2b">BESS output</h2><p class="hint">Total output of the BESS with frequency response (negative = charging).</p><div class="chartbox" id="s4b"></div></div></div>
      </div>
      <div class="panel" id="s4cmp"><h2>Events compared</h2><div class="tw" id="s4tab"></div></div>
    </section>
    <section class="view" data-v="notes" data-label="Method &amp; notes">
      <div class="grid2 nt">
      <div class="panel"><h2>Criteria and settings used</h2><div class="tw" id="settab"></div></div>
      <div class="panel"><h2>Method, assumptions and limits</h2><ul id="notes"></ul>
        <p class="hint">LargeLoad-Screen is a screening tool. It shows where to look; it does not replace dynamic,
        EMT (electromagnetic transient) or protection studies, and it does not check compliance with any NERC
        standard or utility requirement. Default criteria are common screening values, not any ISO, RTO or utility
        criteria; users can override them.</p></div></div>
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
--node:#c3ccd5;--edge:#98a2b3;--shadow:0 1px 2px rgba(16,24,40,.05)}
:root{color-scheme:light}
@media screen and (prefers-color-scheme:dark){:root:not([data-theme=light]){color-scheme:dark;--bg:#101828;--fg:#f2f4f7;--muted:#98a2b3;--line:#344054;--card:#1d2939;
--page:#0b1220;--vwbg:#3b1512;--wkbg:#3a2508;--okbg:#0b3321;--side:#1f232a;--side-on:#2e343d;--grid:#243045;
--node:#667085;--edge:#667085}}
@media screen{:root[data-theme=dark]{color-scheme:dark;--bg:#101828;--fg:#f2f4f7;--muted:#98a2b3;--line:#344054;--card:#1d2939;
--page:#0b1220;--vwbg:#3b1512;--wkbg:#3a2508;--okbg:#0b3321;--side:#1f232a;--side-on:#2e343d;--grid:#243045;
--node:#667085;--edge:#667085}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--fg);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif;-webkit-text-size-adjust:100%}
h1{font-size:19px;margin:0;line-height:1.25}h2{font-size:16px;margin:0 0 8px}h3{font-size:14px;margin:0 0 4px}
.h2b{margin-top:14px}
.vh{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.sub,.hint{color:var(--muted);font-size:13px}.hint{margin:0 0 10px}
.c-vw{color:var(--vw)}.c-wk{color:var(--wk)}.c-ok{color:var(--ok)}
.app{display:grid;grid-template-columns:224px minmax(0,1fr);min-height:100vh}
.side{position:sticky;top:0;height:100vh;overflow:auto;background:var(--side);color:var(--side-fg);display:flex;flex-direction:column;padding:18px 0 0;z-index:6}
.brand{padding:0 18px 14px;font-weight:700;font-size:18px;color:#fff}
.brand .tag{display:block;font-weight:500;font-size:12.5px;color:var(--side-fg);margin-top:2px}
.brand small{display:block;font-weight:400;font-size:12px;color:var(--side-muted);margin-top:2px;overflow-wrap:anywhere}
.nav{display:flex;flex-direction:column}
.nav button{font:inherit;font-size:14px;text-align:left;display:flex;justify-content:space-between;align-items:center;gap:8px;
padding:9px 18px;border:0;border-left:3px solid transparent;background:none;color:var(--side-fg);cursor:pointer;transition:background .15s}
.nav button:hover{background:rgba(255,255,255,.06)}
.nav button[aria-current=page]{background:var(--side-on);border-left-color:var(--side-mark);color:#fff;font-weight:600}
.nav button:focus-visible,.dbtn:focus-visible,select:focus-visible,.mz button:focus-visible{outline:2px solid var(--side-mark);outline-offset:-2px}
.badge{font-size:11px;font-weight:600;border-radius:999px;padding:1px 7px;background:#4b5563;color:#f2f4f7;font-variant-numeric:tabular-nums}
.badge.vw{background:var(--vw);color:#fff}.badge.wk{background:var(--wk);color:#101828}.badge:empty{display:none}
.sfoot{margin-top:auto;padding:14px 18px;font-size:11.5px;color:var(--side-muted);line-height:1.5}
.main{min-width:0;display:flex;flex-direction:column}
.dtop{position:sticky;top:0;z-index:5;background:var(--bg);border-bottom:1px solid var(--line)}
.dhead{display:flex;justify-content:space-between;align-items:center;gap:8px 12px;flex-wrap:wrap;padding:10px 22px;border-bottom:3px solid var(--accent)}
.dtitle{min-width:0}
.dbtns{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.dbtn,select{font:inherit;font-size:13px;padding:6px 11px;border-radius:7px;border:1px solid var(--line);background:var(--bg);color:var(--fg);cursor:pointer;transition:border-color .15s,background .15s}
.dbtn:hover{border-color:var(--accent)}
.dbtn.on{border-color:var(--accent);background:rgba(10,147,150,.08);color:var(--accent);font-weight:600}
.phone-nav{display:none}
.theme{display:inline-flex;border:1px solid var(--line);border-radius:7px;overflow:hidden;background:var(--bg)}
.theme button{font:inherit;font-size:12.5px;padding:5px 9px;border:0;border-left:1px solid var(--line);background:none;color:var(--muted);cursor:pointer}
.theme button:first-child{border-left:0}.theme button:hover{color:var(--fg)}
.theme button[aria-pressed=true]{background:#077a7d;color:#fff;font-weight:600}
.theme button:focus-visible{outline:2px solid var(--accent);outline-offset:-2px}
.rerun{background:var(--wkbg);border:1px solid var(--line);border-left:4px solid var(--wk);border-radius:8px;padding:9px 12px;margin:0 0 10px;font-size:13.5px}
.rerun[hidden]{display:none}.rerun ol{margin:4px 0 6px;padding-left:20px}.rerun li{margin:2px 0}
.rerun code{display:block;font-size:12.5px;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:6px 8px;margin:4px 0 8px;overflow-wrap:anywhere;user-select:all;-webkit-user-select:all}
.rerun .ok{color:var(--ok);font-weight:600;margin-left:6px}
.bessbox{margin-top:10px;padding-top:8px;border-top:1px solid var(--line)}
.netmap .bessm rect{fill:var(--bg);stroke:var(--fg);stroke-width:1.5;vector-effect:non-scaling-stroke}.netmap .bessm .nub{fill:var(--fg);stroke:none}
.legend i.batt{width:14px;height:9px;border-radius:2px;border:1.5px solid var(--fg);background:var(--bg)}
.keyrow i.dash{background:none!important;border-top:2px dashed var(--muted);height:0!important;vertical-align:3px}
.kpis{padding:10px 22px 12px}
.cards{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:9px 14px;animation:rise .45s ease both;min-width:0}
.card:nth-child(2){animation-delay:.05s}.card:nth-child(3){animation-delay:.1s}.card:nth-child(4){animation-delay:.15s}.card:nth-child(5){animation-delay:.2s}.card:nth-child(6){animation-delay:.25s}
.card .k{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.card .v{font-size:21px;font-weight:700;font-variant-numeric:tabular-nums;white-space:nowrap}
.card .v.vw{color:var(--vw)}.card .v.wk{color:var(--wk)}.card .v.ok{color:var(--ok)}
.card .s{font-size:12px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
body.v-s3 .kpis,body.v-s4 .kpis{display:none}
body:not(.v-overview) .card{padding:5px 12px}body:not(.v-overview) .card .v{font-size:16px}body:not(.v-overview) .card .s{display:none}
.views{padding:14px 22px 10px;flex:1}
.view{display:none}.view.on{display:block;animation:fadein .25s ease}
.panel{background:var(--bg);border:1px solid var(--line);border-radius:12px;padding:14px 16px;min-width:0;box-shadow:var(--shadow)}
.view>.panel+.panel,.view>.grid2+.panel,.view>.panel+.grid2{margin-top:14px}
.grid2{display:grid;gap:14px;align-items:start}
.ov{grid-template-columns:minmax(0,1.55fr) minmax(300px,1fr)}
.s3g{grid-template-columns:minmax(0,1.6fr) minmax(260px,1fr);margin-top:4px}
.rtg{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.view>.panel+.grid2.rtg{margin-top:14px}
.s4g{grid-template-columns:minmax(0,1.1fr) minmax(0,1fr)}
.nt{grid-template-columns:minmax(0,1fr) minmax(0,1.3fr)}
.foot{color:var(--muted);font-size:12px;padding:6px 22px 18px;overflow-wrap:anywhere}
.foot a{color:var(--accent)}
.mapbox{position:relative;height:clamp(300px,58vh,560px);border-radius:10px;background:var(--card);overflow:hidden;touch-action:none;user-select:none;-webkit-user-select:none}
.mapbox svg{width:100%;height:100%;display:block;cursor:grab}.mapbox svg.drag{cursor:grabbing}
.mz{position:absolute;right:10px;top:10px;display:flex;flex-direction:column;gap:6px;z-index:2}
.mz button{width:34px;height:34px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--fg);font:600 17px/1 system-ui,sans-serif;cursor:pointer;box-shadow:var(--shadow)}
.mz button:hover{border-color:var(--accent);color:var(--accent)}
.mz button.fit{font-size:11px}
.msearch{position:absolute;left:10px;top:10px;z-index:2;display:flex;align-items:center;gap:6px;margin:0;max-width:calc(100% - 70px)}
.msearch input{width:190px;max-width:100%;height:34px;padding:0 10px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--fg);font:inherit;font-size:13.5px;box-shadow:var(--shadow)}
.msearch input:focus{outline:2px solid var(--accent);outline-offset:-1px}
.msearch input[aria-invalid=true]{border-color:var(--vw)}
.msearch .nf{font-size:12px;color:var(--vw);font-weight:600;background:var(--bg);border-radius:4px;padding:0 3px}
.msearch .nf:empty{display:none}
.findring{fill:none;stroke:var(--accent);stroke-width:3;stroke-dasharray:5 3;animation:findp 1s ease-in-out infinite alternate}
@keyframes findp{from{stroke-opacity:1}to{stroke-opacity:.35}}
.mt{margin-top:12px}
.netmap .lf{cursor:pointer}.netmap .lf .lshape{stroke:var(--bg);stroke-width:1.5;vector-effect:non-scaling-stroke}
.netmap .lf.sel .lshape{stroke:var(--fg);stroke-width:3}.netmap .lf:focus{outline:none}.netmap .lf:focus-visible .lshape{stroke:var(--accent);stroke-width:3}
.netmap .lfdot{fill:var(--vw)}
.view>.grid2+.panel#edpanel{margin-top:14px}
.edhead{display:flex;justify-content:space-between;align-items:center;gap:8px 12px;flex-wrap:wrap;margin-bottom:6px}.edhead h2{margin:0}
.edbtns{display:flex;gap:8px;flex-wrap:wrap}
#ed-tab input,#ed-tab select{font:inherit;font-size:13px;padding:4px 6px;border-radius:6px;border:1px solid var(--line);background:var(--bg);color:var(--fg);width:100%;min-width:0}
#ed-tab input[aria-invalid=true]{border-color:var(--vw);background:var(--vwbg)}
#ed-tab td{padding:4px 4px}#ed-tab th{white-space:normal;vertical-align:bottom}
#ed-tab .w1{width:74px}#ed-tab .wt{width:100px}#ed-tab .w2{width:64px}#ed-tab .w3{width:150px}#ed-tab .wid{width:86px}
#ed-tab .rm{padding:3px 8px}
#ed-tab .wid input{min-width:84px}#ed-tab .w1 input{min-width:66px}#ed-tab .w2 input{min-width:58px}#ed-tab .wt select{min-width:94px}#ed-tab .w3 input{min-width:140px}#ed-tab select[data-f=mode]{min-width:136px}
#ed-msg .warn{margin:4px 0 8px}
.edban{background:var(--wkbg);color:var(--fg);border-bottom:1px solid var(--line);padding:8px 22px;font-size:13px;display:flex;gap:6px 12px;align-items:center;flex-wrap:wrap}
.edban[hidden]{display:none}.edban b{color:var(--wk)}.edban code{font-size:12px;background:var(--bg);border:1px solid var(--line);border-radius:5px;padding:2px 6px;overflow-wrap:anywhere}
table.cmp th,table.cmp td{padding:5px 6px}table.cmp td:nth-child(3){white-space:normal}
.chartbox{width:100%}
svg{display:block;max-width:100%}
.netmap .br{stroke:var(--edge);stroke-width:2;stroke-opacity:.8;vector-effect:non-scaling-stroke}.netmap .br.trafo{stroke-dasharray:6 4}.netmap .br.tie{stroke-width:3}
.netmap .bus{cursor:pointer}.netmap .bus .shape{stroke:var(--bg);stroke-width:2;vector-effect:non-scaling-stroke;transition:fill .12s}
.netmap .bus.sel .shape{stroke:var(--fg);stroke-width:3.5}
.netmap .site{stroke:var(--bg);stroke-width:2;vector-effect:non-scaling-stroke}
.netmap .site.tripped{fill:var(--bg)!important;stroke:var(--vw);stroke-width:2.5}
.netmap .xmark{stroke:var(--vw);stroke-width:3;stroke-linecap:round;vector-effect:non-scaling-stroke}
.netmap text{font-size:var(--ts,13px);fill:var(--fg);paint-order:stroke;stroke:var(--card);stroke-width:3px;pointer-events:none}
.netmap text.vlab{font-weight:700}
.netmap.dense text.bl{display:none}.netmap text.vl2{display:none}.netmap.roomy text.vl2{display:inline}
.netmap .bus:focus{outline:none}.netmap .bus:focus-visible .shape{stroke:var(--accent);stroke-width:4}
.netmap .halo{fill:none;stroke:var(--vw);stroke-width:2.5;vector-effect:non-scaling-stroke;transform-box:fill-box;transform-origin:center;animation:pulse 1.8s ease-out 1.1s infinite both;pointer-events:none}
.netmap .fring{fill:none;stroke:var(--vw);stroke-width:4;stroke-dasharray:4 3;vector-effect:non-scaling-stroke}
.netmap.dense .halo{animation-name:pulse2}
@keyframes pulse2{0%{transform:scale(1);opacity:.8}100%{transform:scale(1.7);opacity:0}}
.netmap.anim .br{animation:fade .6s ease both}
.netmap.anim .bus{animation:pop .45s ease-out both;transform-box:fill-box;transform-origin:center}
@keyframes fade{from{opacity:0}}
@keyframes fadein{from{opacity:.4}}
@keyframes pop{from{opacity:0;transform:scale(.3)}}
@keyframes rise{from{opacity:0;transform:translateY(6px)}}
@keyframes pulse{0%{transform:scale(1);opacity:.9}100%{transform:scale(2.4);opacity:0}}
.legend{display:flex;gap:4px 14px;flex-wrap:wrap;font-size:12px;color:var(--muted);margin-top:8px;align-items:center}
.legend i{display:inline-block;width:12px;height:12px;border-radius:50%;margin-right:4px;vertical-align:-1px}
.legend i.sq{border-radius:2px}.legend i.dm{border-radius:2px;transform:rotate(45deg) scale(.85)}
.legend i.ring{background:none;border:2px solid var(--vw)}
.ramp{display:inline-block;width:90px;height:10px;border-radius:4px;vertical-align:-1px;margin:0 4px}
table{border-collapse:collapse;width:100%;font-size:13.5px}
th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}
th{font-size:11.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.03em;font-weight:600}
th.rowh{font-size:13.5px;text-transform:none;letter-spacing:0;color:var(--fg)}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
tbody tr:hover td{background:var(--card)}
.tw{overflow-x:auto;-webkit-overflow-scrolling:touch}
.pill{display:inline-block;font-size:11.5px;font-weight:600;border-radius:999px;padding:1px 8px}
.pill.flag{background:var(--vwbg);color:var(--vw)}.pill.watch{background:var(--wkbg);color:var(--wk)}.pill.ok{background:var(--okbg);color:var(--ok)}
.dgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:8px 12px;margin:6px 0 4px}
.dgrid span{display:block;font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.dgrid b{font-variant-numeric:tabular-nums;font-weight:600}
.empty{color:var(--muted);font-size:13px}
.warn{background:var(--wkbg);color:var(--wk);border-radius:8px;padding:8px 12px;font-weight:600;margin:0 0 10px}
.heat{border-collapse:separate;border-spacing:2px;width:auto}
.heat td,.heat th{border:0;padding:0;font-size:11px;text-align:center}
.heat tbody tr:hover td{background:revert}
.heat th.r{text-align:right;padding-right:6px;font-size:12px;color:var(--fg);text-transform:none;letter-spacing:0;position:sticky;left:0;background:var(--bg);z-index:1}
.heat th.c{writing-mode:vertical-rl;transform:rotate(180deg);height:44px;font-size:11px;padding-bottom:2px;text-transform:none;letter-spacing:0}
.heat td{width:26px;min-width:26px;height:24px;border-radius:3px;font-variant-numeric:tabular-nums;cursor:default}
.heat td.t{background:var(--vw);color:#fff}.heat td.m{background:var(--wk);color:#101828}.heat td.o{background:var(--okbg);color:var(--ok)}
.heat td.own{background:repeating-linear-gradient(45deg,var(--vw),var(--vw) 3px,#b42318 3px,#b42318 6px);color:#fff}
.tools{display:flex;gap:12px;flex-wrap:wrap;font-size:13px;margin:-2px 0 10px;align-items:center}
.zoomck{margin:8px 0 0;color:var(--muted);display:flex;gap:8px;align-items:flex-start;flex-wrap:nowrap}.zoomck input{margin-top:3px}
.chart .ax{stroke:var(--line)}.chart .gl{stroke:var(--grid)}
.chart text{font-size:12px;fill:var(--muted)}
.chart text.lab{fill:var(--fg)}
.chart .lim{stroke-dasharray:5 4;stroke-width:1.5}
.chart .cursor{stroke:var(--fg);stroke-width:1.5;opacity:.55}
.chart rect.bar{transition:width .4s ease}
.keyrow{display:flex;gap:4px 14px;flex-wrap:wrap;font-size:12px;color:var(--muted);margin:2px 0 0}
.keyrow i{display:inline-block;width:16px;height:3px;vertical-align:4px;margin-right:5px;border-radius:2px}
.s4head{display:flex;justify-content:space-between;align-items:center;gap:8px 14px;flex-wrap:wrap}
.s4head h2{margin:0}
.evtabs{display:flex;gap:6px;flex-wrap:wrap}
.evtabs .dbtn{font-size:12.5px;padding:5px 10px}
#evhint{margin:6px 0 0}
#s4sum p{margin:6px 0 4px;font-size:14px}
#s4sum .dgrid{grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:4px 12px;margin:4px 0 0}
#s4sum .dgrid b{font-size:14.5px}
.player{display:flex;gap:10px;align-items:center;margin-bottom:6px}
.pbtn{width:38px;height:34px;padding:0;font-size:14px;flex:none}
.player input[type=range]{flex:1;min-width:80px;accent-color:var(--accent)}
.spd select{padding:5px 8px}
.readout{font-size:13px;font-variant-numeric:tabular-nums;margin:2px 0 8px;min-height:2.6em;color:var(--muted)}
.readout b{color:var(--fg)}
ul#notes{padding-left:20px;margin:0 0 10px}ul#notes li{margin:4px 0;font-size:14px}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
@media (max-width:1280px){.cards{grid-template-columns:repeat(3,minmax(0,1fr))}body:not(.v-overview) .cards{grid-template-columns:repeat(6,minmax(0,1fr))}}
@media (max-width:1180px){.ov,.s3g,.s4g,.nt,.rtg{grid-template-columns:minmax(0,1fr)}
 .mapbox{height:clamp(300px,52vh,520px)}}
@media (max-width:900px){
 .edban{padding:8px 12px}
 .app{grid-template-columns:1fr}.side{display:none}.phone-nav{display:block}
 .dhead,.kpis,.views,.foot{padding-left:12px;padding-right:12px}.views{padding-top:10px}
 .cards,body:not(.v-overview) .cards{grid-template-columns:repeat(3,minmax(0,1fr));gap:6px}
 body:not(.v-overview) .card .k{font-size:10px}
 .dtop{position:sticky}.dhead{padding-top:8px;padding-bottom:8px}
 h1{font-size:17px}.sub{font-size:12px}
 .panel{padding:12px}
}
@media (max-width:560px){
 .cards{grid-template-columns:repeat(2,minmax(0,1fr))}body:not(.v-overview) .kpis{display:none}
 .dbtns{width:100%}.phone-nav{flex:1 1 100%}.phone-nav select{width:100%}.theme{flex:1}.theme button{flex:1}
 .mapbox{height:min(68vh,420px)}
 table{font-size:12.5px}th,td{padding:5px 6px}
}
@media print{
 body{background:#fff}.side,.dbtns,.tools,.player,#s4play,.mz,.msearch,.edbtns,#ed-msg,.theme,.rerun button{display:none!important}.app{display:block}*{animation:none!important}
 .dtop{position:static;border:0}.view{display:block!important}.view+.view{margin-top:18px;break-before:page}
 .panel{break-inside:avoid;box-shadow:none}.grid2{grid-template-columns:1fr!important}.views{padding-top:6px}
 .mapbox{height:520px}
 .tw{overflow:visible}table{font-size:10.5px}th,td{white-space:normal;padding:4px 5px}
 .heat td{width:auto;min-width:16px;height:18px;font-size:9px}.heat th.c{font-size:9px}
 .cards{grid-template-columns:repeat(3,1fr)!important}body .kpis{display:block!important}
 .view::before{content:attr(data-label);display:block;font-size:20px;font-weight:700;margin:6px 0 8px;color:#0a9396}
}
"""

_JS = r"""
(function(){
'use strict';
var D=JSON.parse(document.getElementById('data').textContent);
function q(s,r){return (r||document).querySelector(s);}
function qa(s,r){return [].slice.call((r||document).querySelectorAll(s));}
function el(tag,attrs,html){var e=document.createElement(tag);if(attrs)for(var k in attrs)e.setAttribute(k,attrs[k]);if(html!=null)e.innerHTML=html;return e;}
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});}
function fmt(v,d){return (v==null||!isFinite(v))?'n/a':Number(v).toFixed(d);}
function fmtI(v){return (v==null||!isFinite(v))?'n/a':Math.round(v).toLocaleString('en-US');}
function r1(v){return Math.round(v*10)/10;}
var REDUCED=window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;
var EV=D.s4||[],SET=D.settings,ED=(D.ed&&!D.ed.off)?D.ed:null;
// Current results (replaced when sites are edited) and the results of the run (kept for Screen 4)
var SITES=D.sites,S1=D.s1,S2=D.s2,S3=D.s3,edited=false;
var RUN={sites:JSON.parse(JSON.stringify(D.sites)),s1:D.s1,s2:D.s2,s3:D.s3};
var FINFO={};S2.info.forEach(function(f){FINFO[String(f.id)]=f;});
function isLine(id){var f=FINFO[String(id)];return !!(f&&f.kind==='line');}
function fname(id){var f=FINFO[String(id)];if(f&&f.kind==='line')return 'line '+f.from+'-'+f.to+(f.circuit>1?' circuit '+f.circuit:'')+' at '+f.pct+'%';return 'bus '+id;}
function fshort(id){var f=FINFO[String(id)];if(f&&f.kind==='line')return f.from+'-'+f.to+(f.circuit>1?'#'+f.circuit:'')+' @'+f.pct+'%';return 'bus '+id;}
function fcol(id){var f=FINFO[String(id)];if(f&&f.kind==='line')return f.from+'-'+f.to+(f.circuit>1?'#'+f.circuit:'')+'·'+f.pct+'%';return String(id);}
var mwByFault,sitesByFault,worstMW,has3,siteAt,siteAtRun;
var BESSAT={};((D.dyn&&D.dyn.bess)||[]).forEach(function(b){BESSAT[String(b[0])]=b[1];});
function siteIndex(sites,s1){var m={};sites.forEach(function(s,i){(m[String(s.bus)]=m[String(s.bus)]||[]).push({s:s,r:s1[i]});});return m;}
function derive(){mwByFault={};sitesByFault={};
 S2.fault_buses.forEach(function(b,j){var mw=0,ids=[];SITES.forEach(function(s,i){if(S2.trips[i][j]){mw+=s.trip_mw;ids.push(s.id);}});mwByFault[b]=mw;sitesByFault[b]=ids;});
 worstMW=S3?S3.worst_mw:0;has3=!!(S3&&S3.worst_fault_bus!=null);siteAt=siteIndex(SITES,S1);}
derive();siteAtRun=siteIndex(RUN.sites,RUN.s1);
// Ride-through rule, as in sites.py: at or above v_rt the site rides through; below it, for the
// longest time among its curve points at or below the retained voltage (a step curve), or t_rt.
function allowed(s,v){if(v>=s.v_rt)return Infinity;if(!s.curve||!s.curve.length)return s.t_rt;var m=-1;s.curve.forEach(function(p){if(p[0]<=v+1e-12&&p[1]>m)m=p[1];});return m<0?0:m;}
function tripsAt(s,v){return v<s.v_rt&&SET.clearing_time_s>allowed(s,v);}
function timeSaves(s,v){return v<s.v_rt&&!tripsAt(s,v);}
function isNear(s,v,tr){return !tr&&tripsAt(s,v-0.1);}     // a dip 0.1 pu deeper would trip it
// MW the grid loses when a site trips, as in sites.py: onsite solar and BESS output goes off with the
// tripping share ("disconnects") or keeps running ("stays").
function onsite(s){return (s.solar||0)+(s.bess||0);}
function tripMW(s){return ((s.mode==='stays')?s.p_mw:s.p_mw-onsite(s))*s.frac;}
function hasOnsite(s){return !!(s.solar||s.bess||s.brate);}
function onsiteText(s){var p=[];if(s.solar)p.push(fmtI(s.solar)+' MW solar');
 if(s.bess||s.brate)p.push('BESS at '+fmtI(s.bess||0)+' MW'+(s.brate?' (rating '+fmtI(s.brate)+' MW)':'')+(s.droop!=null?' with '+s.droop+'% droop':''));
 return p.length?p.join(', ')+(s.mode==='stays'?'; keeps running when the site trips':'; goes off with the tripping share'):'';}
function thrText(s){return fmt(s.v_rt,2)+' pu'+(s.curve&&s.curve.length?' + curve':(s.t_rt>0?' / '+s.t_rt+' s':''));}
function hot(b){var n=(sitesByFault[b]||[]).length,mw=mwByFault[b]||0;return n>=2||(SET.loss_limit_mw!=null&&mw>SET.loss_limit_mw);}
var flagColor={flag:'var(--vw)',watch:'var(--wk)',ok:'var(--ok)',rerun:'var(--muted)'};
function niceStep(mx){var raw=mx/6,p=Math.pow(10,Math.floor(Math.log10(raw))),n=raw/p;return (n<1.5?1:n<3?2:n<7?5:10)*p;}
function boxW(target){var e=q(target);return Math.max(280,Math.floor(e.clientWidth||e.getBoundingClientRect().width||0));}

/* ---------------- color theme: Auto (device setting), Light or Dark ---------------- */
function themeGet(){try{return localStorage.getItem('lls-theme')||'auto';}catch(e){return 'auto';}}
function themeSet(t){var r=document.documentElement;if(t==='light'||t==='dark')r.setAttribute('data-theme',t);else r.removeAttribute('data-theme');
 try{if(t==='auto')localStorage.removeItem('lls-theme');else localStorage.setItem('lls-theme',t);}catch(e){}
 qa('#theme button').forEach(function(b){b.setAttribute('aria-pressed',b.dataset.th===t?'true':'false');});}
qa('#theme button').forEach(function(b){b.addEventListener('click',function(){themeSet(b.dataset.th);if(typeof render==='function'&&cur)render(cur);});});
themeSet(themeGet());

/* ---------------- header, kpis, navigation ---------------- */
q('#b-net').textContent=D.network+' · v'+D.version;
q('#sfoot').innerHTML='Screening only: results do not replace interconnection studies.';
var flagged,watched,E0=EV.length?EV[0].r:null;
function kpis(){flagged=S1.filter(function(r){return r.flag==='flag';}).length;watched=S1.filter(function(r){return r.flag==='watch';}).length;
 var tot=SITES.reduce(function(a,s){return a+s.p_mw;},0),net=SITES.reduce(function(a,s){return a+s.p_mw-onsite(s);},0),anyOn=SITES.some(hasOnsite),box=q('#kpis');box.innerHTML='';
 q('#h-sub').textContent=SITES.length+' site(s), '+fmtI(tot)+' MW · '+D.network+' · '+D.run_utc+(edited?' · sites edited':'');
 [['Sites screened',SITES.length,fmtI(tot)+' MW'+(anyOn?' load, '+fmtI(net)+' MW net':''),''],
 S1.some(function(r){return r.flag==='rerun';})?['Screen 1 flags','rerun','sites edited: needs the power flow','']:['Screen 1 flags',flagged+' / '+watched,'flag / watch',flagged?'vw':(watched?'wk':'ok')],
 ['Worst single fault',has3?fmtI(worstMW)+' MW':'none',has3?(fshort(S3.worst_fault_bus)+': '+S3.worst_sites.join(', ')):'no fault trips a site',has3?(S3.loss_limit_mw!=null&&worstMW>S3.loss_limit_mw?'vw':'wk'):'ok'],
 ['Faults tripping 2+ sites',S3?S3.faults_tripping_multiple_sites:'n/a','of '+S2.fault_buses.length+' faults',S3&&S3.faults_tripping_multiple_sites?'wk':'ok'],
 ['Frequency peak',E0?fmt(E0.f_max_hz,3)+' Hz':'not run',E0?(!E0.completed?'worst event did not complete; see Load-loss dynamics':((edited?'run\'s sites; ':'worst event; ')+'settled '+fmt(E0.f_end_hz,3)+' Hz')):'Screen 4 skipped',E0&&!E0.completed?'vw':''],
 ['Highest voltage',E0?fmt(E0.v_max_post_pu,3)+' pu':'not run',E0&&E0.v_max_post_bus!=null?('after clearing, bus '+E0.v_max_post_bus):'',E0&&E0.v_max_post_pu>1.1?'wk':'']
 ].forEach(function(c){box.appendChild(el('div',{'class':'card',title:c[0]+': '+c[1]+(c[2]?' ('+c[2]+')':'')},'<div class="k">'+esc(c[0])+'</div><div class="v '+c[3]+'">'+esc(c[1])+'</div><div class="s">'+esc(c[2])+'</div>'));});}
kpis();

var views=qa('.view'),nav=q('#nav'),vsel=q('#vsel'),cur='overview',drawn={};
var notDone=EV.some(function(e){return !e.r.completed;});
views.forEach(function(v){var k=v.dataset.v;
 var btn=el('button',{type:'button','data-v':k},'<span>'+v.dataset.label+'</span><span class="badge"></span>');
 btn.addEventListener('click',function(){show(k);});nav.appendChild(btn);vsel.appendChild(el('option',{value:k},v.dataset.label));});
function badges(){var nTrip=S2.trips.reduce(function(a,r){return a+r.reduce(function(x,y){return x+y;},0);},0);
 var b={s1:[flagged||watched||'',flagged?'vw':'wk'],s2:[nTrip||'','vw'],s3:[S3&&S3.faults_tripping_multiple_sites||'','wk'],s4:[notDone?'!':(EV.length>1?EV.length:''),notDone?'vw':'']};
 [].forEach.call(nav.children,function(btn){var x=b[btn.dataset.v]||['',''],sp=btn.querySelector('.badge');sp.textContent=x[0];sp.className='badge '+x[1];});}
badges();
vsel.addEventListener('change',function(){show(vsel.value);});
function show(k){var first=!drawn[k];cur=k;views.forEach(function(v){v.classList.toggle('on',v.dataset.v===k);});
 [].forEach.call(nav.children,function(b){if(b.dataset.v===k)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current');});
 vsel.value=k;document.body.className='v-'+k;if(history.replaceState)history.replaceState(null,'','#'+k);window.scrollTo(0,0);
 if(k!=='s4')stopPlay();render(k);
 if(k==='s4'&&EV.length&&EV[curEv].anim&&!REDUCED){frame(0);startPlay();}}
function render(k){drawn[k]=true;
 if(k==='overview')MAP.render();
 if(k==='s1')s1chart();
 if(k==='s2')rtchart();
 if(k==='s3')s3chart();
 if(k==='s4'&&EV.length){s4Sizes();VMAP.render();drawCharts();}}
var rT=null;window.addEventListener('resize',function(){clearTimeout(rT);rT=setTimeout(function(){render(cur);},120);});
q('#b-print').addEventListener('click',function(){window.print();});
function download(name,text,type){var b=new Blob([text],{type:type});var a=el('a',{href:URL.createObjectURL(b),download:name});document.body.appendChild(a);a.click();a.remove();}
q('#b-json').addEventListener('click',function(){var out=JSON.parse(JSON.stringify(D));delete out.ed;
 if(edited){out.edited_in_dashboard={sites:SITES,s1:S1,s2:S2,s3:S3,note:'Screens 1 to 3 recomputed in the dashboard for edited sites; Screen 4 and the power-flow columns are from the run.'};}
 download('largeload-screen-results.json',JSON.stringify(out,null,1),'application/json');});

/* ---------------- CSV of the current view's main table ---------------- */
function csvCell(v){v=v==null?'':String(v);return /[",\n]/.test(v)?'"'+v.replace(/"/g,'""')+'"':v;}
function csv(rows){return rows.map(function(r){return r.map(csvCell).join(',');}).join('\r\n')+'\r\n';}
q('#b-csv').addEventListener('click',function(){var rows,name;
 if(cur==='s1'){var keys=Object.keys(S1[0]||{});rows=[keys].concat(S1.map(function(r){return keys.map(function(k){return r[k];});}));name='screen1_site_strength.csv';}
 else if(cur==='s3'&&S3){rows=[['rank','fault_bus','kv','mw_tripped','sites_tripped']].concat(S3.top_faults.map(function(f,i){return [i+1,f.fault_bus,f.kv,f.mw_tripped,f.sites_tripped.join(' ')];}));name='screen3_top_faults.csv';}
 else if(cur==='s4'&&EV.length&&EV[curEv].series){var T=EV[curEv].series,vk=Object.keys(T.v);rows=[['t_s','f_coi_hz','v_max_pu'].concat(vk.map(function(b){return 'v_bus_'+b+'_pu';})).concat(T.f0b?['f_coi_no_bess_hz']:[]).concat(T.pb?['bess_mw']:[])].concat(T.t.map(function(t,i){return [t,T.f[i],T.vmax[i]].concat(vk.map(function(b){return T.v[b][i];})).concat(T.f0b?[T.f0b[i]]:[]).concat(T.pb?[T.pb[i]]:[]);}));name='screen4_event'+(curEv+1)+'_timeseries.csv';}
 else if(cur==='notes'){rows=[['setting','value']].concat(Object.keys(SET).map(function(k){return [k,SET[k]];}));name='settings.csv';}
 else {rows=[['fault_bus','kv','mw_tripped','sites_tripped'].concat(SITES.map(function(s){return 'retained_v_pu_'+s.id;}))].concat(S2.fault_buses.map(function(b,j){return [b,S2.kv[j],mwByFault[b],sitesByFault[b].join(' ')].concat(SITES.map(function(_,i){return S2.retained[i][j];}));}));name='screen2_3_by_fault.csv';}
 download(name,csv(rows),'text/csv');});

/* ---------------- zoomable network map ----------------
   Drawn in screen pixels: positions are transformed by the current zoom and pan,
   so markers and labels stay the same size on every device and zoom level. */
var M=D.map,big=M.nodes.length>150;
var BX=(function(){var xs=M.nodes.map(function(n){return n.x;}),ys=M.nodes.map(function(n){return n.y;});
 return {x0:Math.min.apply(null,xs),x1:Math.max.apply(null,xs),y0:Math.min.apply(null,ys),y1:Math.max.apply(null,ys)};})();
var NODE={};M.nodes.forEach(function(n){NODE[n.i]=n;});
var medLen=(function(){var L=M.edges.map(function(e){var a=NODE[e[0]],b=NODE[e[1]];return Math.hypot(a.x-b.x,a.y-b.y);}).sort(function(a,b){return a-b;});return L.length?L[L.length>>1]:60;})();
function heat(mw){if(!(mw>0))return 'var(--node)';var f=Math.min(mw/(worstMW||mw),1),a=[253,176,34],b=[217,45,32];
 return 'rgb('+[0,1,2].map(function(i){return Math.round(a[i]+(b[i]-a[i])*f);}).join(',')+')';}
// Search options: every bus number and every site ("DC-A (bus 16)").
var OPTSET={},FINDOPTS=(function(){var o=[];SITES.forEach(function(x){var v=x.id+' (bus '+x.bus+')';OPTSET[v]=1;o.push('<option value="'+esc(v)+'">');});
 M.nodes.forEach(function(n){if(!n.star){OPTSET[String(n.id)]=1;o.push('<option value="'+esc(n.id)+'">');}});return o.join('');})();
function findBus(v){v=String(v||'').trim();if(!v)return null;var lv=v.toLowerCase(),m=/\(bus\s+([^)]+)\)\s*$/i.exec(v),hit=null;
 if(m)return m[1];
 SITES.forEach(function(x){if(hit==null&&String(x.id).toLowerCase()===lv)hit=x.bus;});if(hit!=null)return hit;
 var bn=lv.replace(/^bus\s*/,'');M.nodes.forEach(function(n){if(hit==null&&!n.star&&String(n.id).toLowerCase()===bn)hit=n.id;});if(hit!=null)return hit;
 SITES.forEach(function(x){if(hit==null&&(String(x.id).toLowerCase().indexOf(lv)===0||String(x.name||'').toLowerCase().indexOf(lv)>=0))hit=x.bus;});return hit;}
function NetMap(target,mode){
 var box=q(target),st={k:1,tx:0,ty:0},found=null,foundT=0,fit=null,firstDraw=true,dragged=false,onFrame=null,self=this;
 box.innerHTML='<form class="msearch" role="search"><input type="search" list="'+target.slice(1)+'-dl" placeholder="Find bus or site" aria-label="Find a bus number or site name on the map" autocomplete="off"><span class="nf" aria-live="polite"></span></form><datalist id="'+target.slice(1)+'-dl">'+FINDOPTS+'</datalist><div class="mz"><button type="button" class="zin" aria-label="Zoom in">+</button><button type="button" class="zout" aria-label="Zoom out">&minus;</button><button type="button" class="fit" aria-label="Fit the whole network">Fit</button></div><div class="svgw" style="width:100%;height:100%"></div>';
 var host=q('.svgw',box);
 function size(){return {w:box.clientWidth,h:box.clientHeight};}
 // fit the whole network; keep room on the right for labels and the zoom buttons on wider screens
 function base(){var z=size(),pad=Math.min(46,z.w*0.07),res=z.w<600?20:60,bw=Math.max(BX.x1-BX.x0,1),bh=Math.max(BX.y1-BX.y0,1);
  var top=36,b=Math.min((z.w-2*pad-res)/bw,(z.h-2*pad-top)/bh);return {b:b,ox:(z.w-bw*b)/2-res/2,oy:(z.h-bh*b+top)/2};}
 // On narrow screens, size the box to the drawing so the network fills it (wide Screen 4 sets its own height).
 function fitHeight(){if(window.innerWidth>1180&&mode==='volt')return;var w=box.clientWidth;if(!w)return;
  var asp=(BX.y1-BX.y0)/Math.max(BX.x1-BX.x0,1),h=Math.round(Math.max(260,Math.min(w*asp+70,window.innerHeight*0.7,560)));
  if(window.innerWidth<=1180&&Math.abs(box.offsetHeight-h)>2)box.style.height=h+'px';else if(window.innerWidth>1180)box.style.height='';}
 this.render=function(){fitHeight();var z=size();if(!z.w)return;var g=base(),kk=g.b*st.k,px=function(n){return [r1((n.x-BX.x0)*kk+g.ox+st.tx),r1((n.y-BX.y0)*kk+g.oy+st.ty)];};
  var dense=medLen*kk<34,roomy=medLen*kk>95,r=big?4:(dense?6:8),s=['<svg class="netmap'+(firstDraw&&mode==='risk'&&!REDUCED?' anim':'')+(dense?' dense':'')+(roomy?' roomy':'')+'" viewBox="0 0 '+z.w+' '+z.h+'" role="img" aria-label="'+(mode==='risk'?'Network map: MW tripped by a fault at each bus':'Network map: bus voltages during the event')+'">'];
  var ne=M.edges.length,nn=M.nodes.length,sE=Math.min(18,700/Math.max(ne,1)),sB=Math.min(25,900/Math.max(nn,1));
  M.edges.forEach(function(e,i){var a=px(NODE[e[0]]),b=px(NODE[e[1]]);s.push('<line class="br '+e[2]+'" x1="'+a[0]+'" y1="'+a[1]+'" x2="'+b[0]+'" y2="'+b[1]+'" style="animation-delay:'+Math.round(i*sE)+'ms"/>');});
  // faults along lines: a small marker on the line (risk map: only those that trip something)
  S2.info.forEach(function(f){if(f.kind!=='line'||!NODE[f.fi]||!NODE[f.ti])return;var a=px(NODE[f.fi]),b=px(NODE[f.ti]),w=f.pct/100,x=r1(a[0]+(b[0]-a[0])*w),y=r1(a[1]+(b[1]-a[1])*w),id=String(f.id);
   if(mode==='risk'){var mw=mwByFault[f.id]||0;if(!(mw>0))return;var lr=dense?3.5:4.5,t='Fault on '+fname(id)+': trips '+fmtI(mw)+' MW ('+sitesByFault[f.id].join(', ')+')';
    s.push('<g class="lf'+(selBus===id?' sel':'')+'" data-f="'+esc(id)+'" tabindex="0" role="button" aria-label="'+esc(t)+'"><title>'+esc(t)+'</title>'+(hot(id)?'<circle class="halo" cx="'+x+'" cy="'+y+'" r="'+(lr+1)+'"/>':'')+
     '<circle class="lshape" cx="'+x+'" cy="'+y+'" r="'+lr+'" fill="'+heat(mw)+'"/></g>');}
   else if(isFaultBus(id))s.push('<circle class="fring lfring" data-f="'+esc(id)+'" cx="'+x+'" cy="'+y+'" r="'+(r+6)+'" style="display:none"/><circle class="lfdot" cx="'+x+'" cy="'+y+'" r="3.5"/>');});
  var SA=mode==='volt'?siteAtRun:siteAt;
  M.nodes.forEach(function(n,i){var p=px(n),x=p[0],y=p[1],id=String(n.id),mw=mwByFault[n.id]||0,faulted=mwByFault.hasOwnProperty(n.id),stS=SA[id];
   var rr=n.star?3:(mode==='risk'&&mw>0?r+4*Math.min(mw/(worstMW||1),1):r);
   var t=(n.star?'Star point ':'Bus ')+n.id+' ('+n.kv+' kV)'+(n.gen?', generator bus':'')+(mode==='risk'&&faulted?(': a fault here trips '+fmtI(mw)+' MW'+(sitesByFault[n.id].length?' ('+sitesByFault[n.id].join(', ')+')':'')):'');
   s.push('<g class="bus" data-b="'+esc(id)+'" data-x="'+x+'" data-y="'+y+'" data-r="'+r+'" tabindex="'+(mode==='risk'?0:-1)+'"'+(mode==='risk'?' role="button"':'')+' aria-label="'+esc(t)+'" style="animation-delay:'+Math.round(300+i*sB)+'ms"><title>'+esc(t)+'</title>');
   if(mode==='risk'&&hot(n.id))s.push('<circle class="halo" cx="'+x+'" cy="'+y+'" r="'+(rr+1)+'"/>');
   var fill=mode==='risk'?(faulted?heat(mw):'var(--node)'):'var(--node)';
   if(n.gen&&!n.star)s.push('<rect class="shape" x="'+(x-rr)+'" y="'+(y-rr)+'" width="'+2*rr+'" height="'+2*rr+'" rx="2" fill="'+fill+'"/>');
   else s.push('<circle class="shape" cx="'+x+'" cy="'+y+'" r="'+rr+'" fill="'+fill+'"/>');
   if(mode==='volt')s.push('<circle class="fring" cx="'+x+'" cy="'+y+'" r="'+(r+8)+'" style="display:none"/>');
   if(stS){var dx=x+r+8,dy=y-r-8,d=8;stS.forEach(function(o,k2){var cx=dx+k2*18;
     s.push('<polygon class="site" data-site="'+esc(o.s.id)+'" points="'+cx+','+(dy-d)+' '+(cx+d)+','+dy+' '+cx+','+(dy+d)+' '+(cx-d)+','+dy+'" fill="'+flagColor[o.r.flag]+'"/>');
     s.push('<g class="xm" data-site="'+esc(o.s.id)+'" style="display:none"><line class="xmark" x1="'+(cx-5)+'" y1="'+(dy-5)+'" x2="'+(cx+5)+'" y2="'+(dy+5)+'"/><line class="xmark" x1="'+(cx+5)+'" y1="'+(dy-5)+'" x2="'+(cx-5)+'" y2="'+(dy+5)+'"/></g>');});
    s.push('<text x="'+(dx+stS.length*18-4)+'" y="'+(dy+4)+'">'+esc(stS.map(function(o){return o.s.id+(mode==='risk'&&!dense?' · '+o.r.flag:'');}).join(', '))+'</text>');}
   if(BESSAT[id]!=null){var bx=x-r-22,by=y+r+3,bt='Grid BESS at bus '+id+': '+fmtI(BESSAT[id])+' MW (Screen 4)';
    s.push('<g class="bessm"><title>'+esc(bt)+'</title><rect x="'+bx+'" y="'+by+'" width="15" height="9" rx="2"/><rect class="nub" x="'+(bx+15)+'" y="'+(by+2.5)+'" width="2.5" height="4"/></g>');}
   if(!n.star&&(!big||stS||(mode==='risk'&&mw>=worstMW*0.999)))s.push('<text class="bl" x="'+(x+r+2)+'" y="'+(y+r+12)+'">'+esc(id)+'</text>');
   // voltage numbers: always at sites and the faulted bus; at other buses only when zoomed in enough to read them
   if(mode==='volt'&&(stS||!big))s.push('<text class="vlab'+(stS||isFaultBus(id)?'':' vl2')+'" data-vl="'+esc(id)+'" x="'+(x-r-2)+'" y="'+(y-r-3)+'" text-anchor="end"></text>');
   s.push('</g>');});
  s.push('</svg>');host.innerHTML=s.join('');firstDraw=false;
  if(found!=null)qa('.bus',host).forEach(function(gg){if(gg.dataset.b===found){gg.classList.add('found');var x=+gg.dataset.x,y=+gg.dataset.y;
   gg.insertAdjacentHTML('afterbegin','<circle class="findring" cx="'+x+'" cy="'+y+'" r="'+(r+11)+'"/>');}});
  if(mode==='risk'&&selBus!=null)qa('.bus',host).forEach(function(gg){gg.classList.toggle('sel',gg.dataset.b===selBus);});
  if(onFrame)onFrame();};
 this.onFrame=function(f){onFrame=f;};
 // Zoom by f about the screen point (cx, cy): the map point under it stays put.
 function zoomAt(f,cx,cy){var k2=Math.max(0.6,Math.min(st.k*f,12));f=k2/st.k;var g=base();
  st.tx=(st.tx+g.ox-cx)*f+cx-g.ox;st.ty=(st.ty+g.oy-cy)*f+cy-g.oy;st.k=k2;self.render();}
 q('.zin',box).addEventListener('click',function(){var z=size();zoomAt(1.4,z.w/2,z.h/2);});
 q('.zout',box).addEventListener('click',function(){var z=size();zoomAt(1/1.4,z.w/2,z.h/2);});
 q('.fit',box).addEventListener('click',function(){st={k:1,tx:0,ty:0};self.render();});
 host.addEventListener('wheel',function(e){e.preventDefault();var rc=host.getBoundingClientRect();zoomAt(e.deltaY<0?1.15:1/1.15,e.clientX-rc.left,e.clientY-rc.top);},{passive:false});
 var pts={},start=null;
 host.addEventListener('pointerdown',function(e){pts[e.pointerId]={x:e.clientX,y:e.clientY};dragged=false;start={x:e.clientX,y:e.clientY,tx:st.tx,ty:st.ty,k:st.k,d:null};
  var ids=Object.keys(pts);if(ids.length===2){var a=pts[ids[0]],b=pts[ids[1]];start.d=Math.hypot(a.x-b.x,a.y-b.y);start.mx=(a.x+b.x)/2;start.my=(a.y+b.y)/2;}});
 host.addEventListener('pointermove',function(e){if(!pts[e.pointerId]||!start)return;pts[e.pointerId]={x:e.clientX,y:e.clientY};var ids=Object.keys(pts);
  if(ids.length===2&&start.d){var a=pts[ids[0]],b=pts[ids[1]],d=Math.hypot(a.x-b.x,a.y-b.y),rc=host.getBoundingClientRect();dragged=true;
   var f=d/start.d/(st.k/start.k);zoomAt(f,start.mx-rc.left,start.my-rc.top);return;}
  var dx=e.clientX-start.x,dy=e.clientY-start.y;if(!dragged&&Math.hypot(dx,dy)<5)return;
  if(!dragged){dragged=true;try{host.setPointerCapture(e.pointerId);}catch(x){}var sv=q('svg',host);if(sv)sv.classList.add('drag');}
  st.tx=start.tx+dx;st.ty=start.ty+dy;self.render();});
 function up(e){delete pts[e.pointerId];if(!Object.keys(pts).length){start=null;var sv=q('svg',host);if(sv)sv.classList.remove('drag');}}
 host.addEventListener('pointerup',up);host.addEventListener('pointercancel',up);host.addEventListener('pointerleave',function(e){if(e.pointerType==='mouse')up(e);});
 this.wasDrag=function(){return dragged;};
 this.host=host;
 // Find: centre the bus on the map, zoom in if needed, and ring it for a few seconds.
 this.focus=function(id){var n=null;M.nodes.forEach(function(m){if(String(m.id)===String(id))n=m;});if(!n)return false;
  var z=size(),k2=Math.max(st.k,2.2);st.k=k2;var g=base(),kk=g.b*k2;
  st.tx=z.w/2-((n.x-BX.x0)*kk+g.ox);st.ty=z.h/2-((n.y-BX.y0)*kk+g.oy);found=String(n.id);self.render();
  clearTimeout(foundT);foundT=setTimeout(function(){found=null;qa('.findring',host).forEach(function(c){c.remove();});qa('.found',host).forEach(function(c){c.classList.remove('found');});},4000);return true;};
 var fm=q('.msearch',box),fi=q('input',fm),nf=q('.nf',fm);
 function doFind(){var b=findBus(fi.value);if(b==null){nf.textContent=fi.value.trim()?'not found':'';fi.setAttribute('aria-invalid',fi.value.trim()?'true':'false');return;}
  nf.textContent='';fi.setAttribute('aria-invalid','false');self.focus(b);if(mode==='risk')select(b);}
 fm.addEventListener('submit',function(e){e.preventDefault();doFind();fi.blur();});
 fi.addEventListener('change',doFind);
 fi.addEventListener('input',function(){nf.textContent='';if(OPTSET[fi.value])doFind();});
 if(window.ResizeObserver){var lastW=0,lastH=0;new ResizeObserver(function(){var z=size();if(z.w&&(z.w!==lastW||z.h!==lastH)){lastW=z.w;lastH=z.h;self.render();}}).observe(box);}
}
var selBus=null;
var MAP=new NetMap('#map','risk');
function mapTarget(e){var g=e.target.closest&&e.target.closest('.lf,.bus');return g?(g.classList.contains('lf')?g.dataset.f:g.dataset.b):null;}
MAP.host.addEventListener('click',function(e){if(MAP.wasDrag())return;var b=mapTarget(e);if(b!=null)select(b);});
MAP.host.addEventListener('keydown',function(e){var b=mapTarget(e);if(b!=null&&(e.key==='Enter'||e.key===' ')){e.preventDefault();select(b);}});
q('#maplegend').innerHTML='<span>MW tripped by a fault here: 0 <span class="ramp" style="background:linear-gradient(90deg,'+heat(1e-9)+','+heat(worstMW)+')"></span>'+fmtI(worstMW)+' (bigger = more)</span>'+
 '<span><i class="ring"></i>pulsing ring: trips 2+ sites'+(SET.loss_limit_mw!=null?' or exceeds the loss limit':'')+'</span><span><i style="background:var(--node)"></i>trips nothing</span>'+
 '<span><i class="sq" style="background:var(--node)"></i>generator bus</span><span><i class="dm" style="background:var(--wk)"></i>site (label shows its Screen 1 flag)</span>'+
 (S2.info.some(function(f){return f.kind==='line';})?'<span><i style="background:var(--wk);width:8px;height:8px"></i>small dot on a line: a fault along the line that trips a site</span>':'')+'<span>dashed: transformer</span>'+
 (Object.keys(BESSAT).length?'<span><i class="batt"></i>grid BESS (Screen 4)</span>':'')+(M.layout==='computed'?'<span>layout computed</span>':'');
function select(b){
 selBus=String(b);qa('#map .bus').forEach(function(g){g.classList.toggle('sel',g.dataset.b===selBus);});qa('#map .lf').forEach(function(g){g.classList.toggle('sel',g.dataset.f===selBus);});
 var j=S2.fault_buses.map(String).indexOf(selBus),out=[];q('#det-h').textContent='Fault at '+fname(selBus);
 var addBtn=(ED&&!isLine(selBus)&&ED.pos[selBus]!=null)?'<p style="margin:10px 0 0"><button type="button" class="dbtn" id="addhere">Add a site at bus '+esc(selBus)+'</button></p>':'';
 if(j<0){q('#det').innerHTML='<p class="empty">This bus was not faulted in Screen 2 (filtered by voltage, or a transformer star point).</p>'+addBtn;wireAdd();return;}
 var fb=S2.fault_buses[j];
 out.push('<div class="dgrid"><div><span>MW tripped</span><b>'+fmtI(mwByFault[fb])+'</b></div><div><span>Sites tripped</span><b>'+sitesByFault[fb].length+' of '+SITES.length+'</b></div><div><span>Nominal voltage</span><b>'+S2.kv[j]+' kV</b></div></div>');
 out.push('<div class="tw"><table><thead><tr><th>Site</th><th class="n">Retained V</th><th class="n">Threshold</th><th>Result</th></tr></thead><tbody>');
 SITES.forEach(function(s,i){var v=S2.retained[i][j],tr=S2.trips[i][j],near=isNear(s,v,tr);
  out.push('<tr><td>'+esc(s.id)+' <span class="sub">bus '+esc(s.bus)+'</span></td><td class="n">'+fmt(v,3)+' pu</td><td class="n">'+thrText(s)+'</td><td>'+
  (tr?'<span class="pill flag">trips</span>':(near?'<span class="pill watch">near</span>':(timeSaves(s,v)?'<span class="pill ok">rides through (time)</span>':'<span class="pill ok">rides through</span>')))+'</td></tr>');});
 out.push('</tbody></table></div>');
 var k=edited?-1:EV.map(function(e){return String(e.r.fault_bus);}).indexOf(selBus);
 if(k>=0)out.push('<p class="hint" style="margin-top:10px">Simulated in Screen 4 as event '+(k+1)+'. <a href="#s4" id="goev">Watch the playback</a></p>');
 q('#det').innerHTML=out.join('')+addBtn;var go=q('#goev');if(go)go.addEventListener('click',function(e){e.preventDefault();curEv=k;show('s4');pickEvent(k);});
 wireAdd();if(drawn.s2)rtchart();}
function wireAdd(){var a=q('#addhere');if(a)a.addEventListener('click',function(){edAdd(selBus);});}

/* ---------------- Screen 1 ---------------- */
function s1(){
 var on=S1.some(function(r){return r.onsite_mw;});
 var h=['<table><thead><tr><th>Site</th><th class="n">Bus</th><th class="n">MW</th>'+(on?'<th class="n" title="Onsite solar + BESS output">Onsite MW</th><th class="n" title="MW the grid loses if the site trips">Lost if it trips MW</th>':'')+'<th class="n">SC MVA</th><th class="n">X/R</th><th class="n">SCR</th><th class="n" title="Faults in Screen 2 that trip this site">Faults that trip it</th>',
  '<th class="n">dV/dP %/100 MW</th><th class="n">dV/dQ %/100 Mvar</th><th class="n">V before pu</th><th class="n">dV inst. %</th><th class="n">dV trip at site %</th>',
  '<th class="n">dV trip max %</th><th class="n">at bus</th><th>Flag</th></tr></thead><tbody>'];
 function pfv(v,d){return v==null?'<span class="sub">rerun</span>':fmt(v,d);}
 var nF=S2.fault_buses.length;
 S1.forEach(function(r,k){var nt=(S2.trips[k]||[]).reduce(function(a,b){return a+b;},0);h.push('<tr><td>'+esc(r.site_id)+'</td><td class="n">'+esc(r.bus)+'</td><td class="n">'+fmtI(r.p_mw)+'</td>'+(on?'<td class="n">'+fmtI(r.onsite_mw||0)+'</td><td class="n">'+fmtI(r.trip_mw)+'</td>':'')+'<td class="n">'+fmtI(r.scmva)+
  '</td><td class="n">'+fmt(r.x_over_r,1)+'</td><td class="n">'+fmt(r.scr_load,1)+'</td><td class="n">'+nt+' of '+nF+(nF?' ('+fmt(100*nt/nF,0)+'%)':'')+'</td><td class="n">'+pfv(r.dv_dp_pct_per_100mw,2)+'</td><td class="n">'+pfv(r.dv_dq_pct_per_100mvar,2)+
  '</td><td class="n">'+pfv(r.v_pre_pu,3)+'</td><td class="n">'+fmt(r.dv_inst_pct,2)+'</td><td class="n">'+pfv(r.dv_trip_poi_pct,2)+'</td><td class="n">'+pfv(r.dv_trip_max_pct,2)+
  '</td><td class="n">'+(r.dv_trip_max_bus==null?'':esc(r.dv_trip_max_bus))+'</td><td><span class="pill '+(r.flag==='rerun'?'':r.flag)+'">'+r.flag+'</span></td></tr>');});
 h.push('</tbody></table>');q('#s1tab').innerHTML=h.join('')+'<p class="hint" style="margin-top:6px"><b>SCR is not ride-through.</b> SCR describes how strong the grid is at the site. Whether a site trips depends on where the fault is and how deep the dip is at the site (Screen 2): a site with a high SCR can still trip for many faults.</p>'+(on?'<p class="hint" style="margin-top:6px">MW is the site\'s load; onsite is its solar and BESS output behind the meter; the grid loses the last column if the site trips (see Method &amp; notes).</p>':'')+(S1.some(function(r){return r.flag==='rerun';})?'<p class="hint" style="margin-top:6px"><b>rerun</b>: the sites were edited in this page. The power-flow columns (dV/dP, dV/dQ, voltage before, steady-state change after a trip, and the flag) need the full power flow; download the sites file and rerun. Short-circuit MVA, X/R, SCR and the instantaneous change are recomputed here.</p>':'');}
function s1chart(){
 var rows=S1,W=Math.min(boxW('#s1chart'),980),lab=Math.min(90,W*0.2),bh=24,H=rows.length*bh+46,end=Math.min(110,W*0.22),
  mx=Math.max(SET.dv_flag_pct*1.2,Math.max.apply(null,rows.map(function(r){return Math.max(Math.abs(r.dv_trip_poi_pct||0),Math.abs(r.dv_trip_max_pct||0),Math.abs(r.dv_inst_pct));})))*1.05;
 function X(v){return lab+(W-lab-end)*v/mx;}
 var s=['<svg class="chart" width="'+W+'" height="'+H+'" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Voltage change if each site trips">'];
 for(var g=0;g<=mx;g+=niceStep(mx)){s.push('<line class="gl" x1="'+X(g)+'" x2="'+X(g)+'" y1="18" y2="'+(H-24)+'"/><text x="'+X(g)+'" y="'+(H-8)+'" text-anchor="middle">'+g.toFixed(g<1&&g>0?1:0)+'%</text>');}
 rows.forEach(function(r,i){var y=22+i*bh,v=Math.max(Math.abs(r.dv_trip_poi_pct||0),Math.abs(r.dv_trip_max_pct||0));
  s.push('<text class="lab" x="'+(lab-8)+'" y="'+(y+12)+'" text-anchor="end">'+esc(r.site_id)+'</text>');
  if(r.flag==='rerun'){s.push('<text x="'+(lab+4)+'" y="'+(y+12)+'">rerun for the steady-state value</text><circle cx="'+X(Math.abs(r.dv_inst_pct))+'" cy="'+(y+bh/2-3)+'" r="3.5" fill="var(--fg)"><title>instantaneous estimate '+fmt(r.dv_inst_pct,2)+'%</title></circle>');return;}
  s.push('<rect class="bar" x="'+lab+'" y="'+(y+2)+'" width="'+Math.max(X(v)-lab,1)+'" height="'+(bh-10)+'" rx="3" fill="'+flagColor[r.flag]+'"><title>'+esc(r.site_id)+': '+v.toFixed(2)+'% ('+r.flag+')</title></rect>');
  s.push('<text x="'+(X(v)+5)+'" y="'+(y+12)+'">'+v.toFixed(2)+'% · '+r.flag+'</text>');
  s.push('<circle cx="'+X(Math.abs(r.dv_inst_pct))+'" cy="'+(y+bh/2-3)+'" r="3.5" fill="var(--fg)"><title>instantaneous estimate '+fmt(r.dv_inst_pct,2)+'%</title></circle>');});
 [[SET.dv_watch_pct,'var(--wk)','watch'],[SET.dv_flag_pct,'var(--vw)','flag']].forEach(function(l){s.push('<line class="lim" x1="'+X(l[0])+'" x2="'+X(l[0])+'" y1="14" y2="'+(H-24)+'" stroke="'+l[1]+'"/><text x="'+(X(l[0])+3)+'" y="11" style="fill:'+l[1]+'">'+l[2]+' '+l[0]+'%</text>');});
 s.push('</svg>');q('#s1chart').innerHTML=s.join('');}

/* ---------------- Screen 2 ---------------- */
function s2(){
 var kind=q('#s2kind').value,order=S2.fault_buses.map(function(_,j){return j;}).filter(function(j){var f=S2.info[j];return kind==='all'||f.kind===kind;}),mode=q('#s2sort').value;
 if(mode==='mw')order.sort(function(a,b){return (mwByFault[S2.fault_buses[b]]-mwByFault[S2.fault_buses[a]])||a-b;});
 if(mode==='v'){var mean=function(j){return SITES.reduce(function(a,_,i){return a+S2.retained[i][j];},0);};order.sort(function(a,b){return mean(a)-mean(b)||a-b;});}
 var showNum=order.length<=60,h=['<table class="heat"><thead><tr><th class="r"></th>'];
 order.forEach(function(j){h.push('<th class="c">'+esc(fcol(S2.fault_buses[j]))+'</th>');});h.push('</tr></thead><tbody>');
 SITES.forEach(function(s,i){h.push('<tr><th class="r">'+esc(s.id)+'</th>');
  order.forEach(function(j){var v=S2.retained[i][j],tr=S2.trips[i][j],own=String(S2.fault_buses[j])===String(s.bus),cls=own?'own':(tr?'t':(isNear(s,v,tr)?'m':'o'));
   h.push('<td class="'+cls+'" title="'+esc(s.id+', fault at '+fname(S2.fault_buses[j])+': '+v.toFixed(3)+' pu (threshold '+thrText(s)+')'+(tr?' - trips':(cls==='m'?' - near':'')))+'">'+(showNum?Math.round(v*100):(tr?'T':(cls==='m'?'N':'')))+'</td>');});
  h.push('</tr>');});
 h.push('</tbody></table>');q('#s2grid').innerHTML=(order.length?h.join(''):'<p class="empty">No faults of this kind.</p>')+'<p class="hint" style="margin-top:6px">'+(showNum?'Cell numbers are retained voltage in percent. ':'T = trips, N = near threshold. ')+'Striped: fault at the site\'s own bus (always trips). Line faults are labeled from-to·% of the line length.</p>';}
function s2tab(){var h=['<table><thead><tr><th>Site</th><th class="n">Threshold</th><th class="n">Faults that trip</th><th class="n">Share</th><th class="n">Within 0.1 pu</th><th>Lowest retained voltages (fault: pu)</th></tr></thead><tbody>'];
 SITES.forEach(function(s,i){var n=0,near=0,idx=S2.fault_buses.map(function(_,j){return j;});
  idx.forEach(function(j){if(S2.trips[i][j])n++;else if(isNear(s,S2.retained[i][j],0))near++;});
  idx.sort(function(a,b){return S2.retained[i][a]-S2.retained[i][b];});
  h.push('<tr><td>'+esc(s.id)+'</td><td class="n">'+thrText(s)+'</td><td class="n">'+n+' / '+S2.fault_buses.length+'</td><td class="n">'+
   (100*n/S2.fault_buses.length).toFixed(1)+'%</td><td class="n">'+near+'</td><td>'+idx.slice(0,5).map(function(j){return esc(fcol(S2.fault_buses[j]))+': '+S2.retained[i][j].toFixed(3);}).join(', ')+'</td></tr>');});
 h.push('</tbody></table>');q('#s2tab').innerHTML=h.join('');}
// Ride-through curves: voltage (y) against dip duration (x), one step curve per site; the dots are the
// retained voltages for the selected fault at the clearing time.
function rtchart(){
 var W=Math.min(boxW('#rtchart'),980),H=Math.min(300,Math.max(220,W*0.42)),L=46,R=14,T=14,B=36,tc=SET.clearing_time_s;
 var tmax=Math.max(0.3,2.2*tc);SITES.forEach(function(s){if(s.t_rt*1.3>tmax)tmax=s.t_rt*1.3;(s.curve||[]).forEach(function(p){if(p[1]*1.3>tmax)tmax=p[1]*1.3;});});tmax=Math.min(tmax,5);
 function X(t){return L+(W-L-R)*Math.min(t,tmax)/tmax;}function Y(v){return T+(H-T-B)*(1-v/1.05);}
 var s=['<svg class="chart" width="'+W+'" height="'+H+'" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Ride-through curves of the sites">'];
 for(var v=0;v<=1.0001;v+=0.2)s.push('<line class="gl" x1="'+L+'" x2="'+(W-R)+'" y1="'+Y(v)+'" y2="'+Y(v)+'"/><text x="'+(L-6)+'" y="'+(Y(v)+4)+'" text-anchor="end">'+v.toFixed(1)+'</text>');
 var ts=niceStep(tmax);for(var t=0;t<=tmax+1e-9;t+=ts)s.push('<text x="'+X(t)+'" y="'+(H-B+15)+'" text-anchor="middle">'+t.toFixed(ts<0.1?2:(ts<1?1:0))+'</text>');
 s.push('<line class="ax" x1="'+L+'" x2="'+(W-R)+'" y1="'+(H-B)+'" y2="'+(H-B)+'"/><text x="'+(W-R)+'" y="'+(H-3)+'" text-anchor="end">dip duration (s)</text>');
 s.push('<text x="12" y="'+(T+(H-T-B)/2)+'" transform="rotate(-90 12 '+(T+(H-T-B)/2)+')" text-anchor="middle">retained voltage (pu)</text>');
 s.push('<line class="lim" x1="'+X(tc)+'" x2="'+X(tc)+'" y1="'+T+'" y2="'+(H-B)+'" stroke="var(--fg)"/><text x="'+(X(tc)+4)+'" y="'+(T+10)+'">clearing time '+tc+' s</text>');
 var j=S2.fault_buses.map(String).indexOf(String(selBus));
 SITES.forEach(function(st,i){var c=PAL[i%PAL.length],pts=(st.curve&&st.curve.length)?st.curve.slice().sort(function(a,b){return a[0]-b[0];}):[[0,st.t_rt]],d=[];
  // boundary: for each step v_k..v_k+1 the site rides through for t_k
  var prevT=null;pts.forEach(function(p,k){var vTop=k+1<pts.length?pts[k+1][0]:st.v_rt,tt=Math.max(p[1],0);
   d.push((d.length?'L':'M')+X(tt).toFixed(1)+','+Y(p[0]).toFixed(1));d.push('L'+X(tt).toFixed(1)+','+Y(vTop).toFixed(1));prevT=tt;});
  d.push('L'+X(tmax).toFixed(1)+','+Y(st.v_rt).toFixed(1));
  s.push('<path d="'+d.join('')+'" fill="none" stroke="'+c+'" stroke-width="2.5" stroke-linejoin="round"><title>'+esc(st.id)+': rides through above and to the left of this line</title></path>');
  if(j>=0){var v=S2.retained[i][j],tr=S2.trips[i][j];s.push('<circle cx="'+X(tc)+'" cy="'+Y(Math.min(v,1.05))+'" r="6" fill="'+(tr?'var(--vw)':'var(--bg)')+'" stroke="'+c+'" stroke-width="2.5"><title>'+esc(st.id)+': '+v.toFixed(3)+' pu for '+tc+' s - '+(tr?'trips':'rides through')+'</title></circle>');}});
 s.push('</svg>');
 var key=SITES.map(function(st,i){return '<span><i style="background:'+PAL[i%PAL.length]+'"></i>'+esc(st.id)+(st.curve&&st.curve.length?' (curve)':'')+'</span>';});
 q('#rtchart').innerHTML=s.join('')+'<div class="keyrow">'+key.join('')+'<span>dots: '+(j>=0?'fault at '+esc(fname(selBus))+'; filled = trips':'select a fault on the map')+'</span></div>';}

/* ---------------- Screen 3 ---------------- */
function s3(){
 q('.s3g').style.display='';
 if(!has3){q('#s3sum').innerHTML='<p class="empty">No fault trips any site.</p>';q('.s3g').style.display='none';return;}
 q('#s3sum').innerHTML='<div class="dgrid"><div><span>Worst fault</span><b>'+esc(fname(S3.worst_fault_bus))+'</b></div><div><span>MW tripped</span><b>'+fmtI(S3.worst_mw)+' of '+fmtI(S3.total_site_mw)+
  '</b></div><div><span>Sites</span><b>'+esc(S3.worst_sites.join(', '))+'</b></div><div><span>Faults tripping any site</span><b>'+S3.faults_tripping_any+'</b></div><div><span>Loss limit</span><b>'+
  (S3.loss_limit_mw!=null?fmtI(S3.loss_limit_mw)+' MW ('+S3.faults_over_limit.length+' over)':'not set')+'</b></div></div>';
 var ids=Object.keys(S3.co_trip),h=['<table><thead><tr><th></th>'];ids.forEach(function(a){h.push('<th class="n">'+esc(a)+'</th>');});h.push('</tr></thead><tbody>');
 ids.forEach(function(a){h.push('<tr><th class="rowh">'+esc(a)+'</th>');ids.forEach(function(b){var v=S3.co_trip[a][b];h.push('<td class="n"'+(a!==b&&v>0?' style="color:var(--wk);font-weight:700"':'')+'>'+v+'</td>');});h.push('</tr>');});
 h.push('</tbody></table>');q('#s3co').innerHTML=h.join('');
 var T=S3.trip_sets||[],lim=S3.loss_limit_mw,sim={};if(!edited)EV.forEach(function(e,i){sim[String(e.r.fault_bus)]=i+1;});
 h=['<table class="cmp"><thead><tr><th class="n">Set</th><th class="n">MW</th><th>Sites</th><th class="n">Faults</th><th class="n">Worst fault</th></tr></thead><tbody>'];
 T.forEach(function(t,i){var over=lim!=null&&t.mw_tripped>lim,ev=sim[String(t.worst_fault_bus)];
  h.push('<tr><td class="n">'+(i+1)+'</td><td class="n"'+(over?' style="color:var(--vw);font-weight:700"':'')+'>'+fmtI(t.mw_tripped)+(over?' (over)':'')+'</td><td>'+esc(t.sites_tripped.join(', '))+
   '</td><td class="n" title="'+esc('Faults: '+t.fault_buses.map(fshort).join(', '))+'">'+t.n_faults+'</td><td class="n">'+esc(fshort(t.worst_fault_bus))+(ev?' <span class="sub">event '+ev+'</span>':'')+'</td></tr>');});
 h.push('</tbody></table>');q('#s3sets').innerHTML=T.length?h.join(''):'<p class="empty">No fault trips a site.</p>';}
function s3chart(){if(!has3)return;
 var F=S3.top_faults,W=boxW('#s3chart'),narrow=W<520,lab=Math.min(130,16+7*Math.max.apply(null,F.map(function(f){return fshort(f.fault_bus).length;}).concat([5]))),bh=narrow?34:24,H=F.length*bh+52,mx=Math.max(S3.total_site_mw,S3.loss_limit_mw||0)*1.02,end=narrow?20:Math.min(230,W*0.36);
 function X(v){return lab+(W-lab-end)*v/mx;}
 var s=['<svg class="chart" width="'+W+'" height="'+H+'" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="MW tripped by the worst faults">'];
 for(var g=0;g<=mx;g+=niceStep(mx)){s.push('<line class="gl" x1="'+X(g)+'" x2="'+X(g)+'" y1="16" y2="'+(H-34)+'"/><text x="'+X(g)+'" y="'+(H-20)+'" text-anchor="middle">'+fmtI(g)+'</text>');}
 F.forEach(function(f,i){var y=18+i*bh,over=S3.loss_limit_mw!=null&&f.mw_tripped>S3.loss_limit_mw,txt=fmtI(f.mw_tripped)+' MW'+(over?' (over)':'')+' · '+f.sites_tripped.join(', ');
  s.push('<text class="lab" x="'+(lab-8)+'" y="'+(y+12)+'" text-anchor="end">'+esc(fshort(f.fault_bus))+'</text>');
  s.push('<rect class="bar" x="'+lab+'" y="'+(y+2)+'" width="'+Math.max(X(f.mw_tripped)-lab,1)+'" height="'+(narrow?12:bh-9)+'" rx="3" fill="'+(over?'var(--vw)':'var(--wk)')+'"><title>'+esc(txt)+'</title></rect>');
  s.push(narrow?'<text x="'+lab+'" y="'+(y+26)+'">'+esc(txt)+'</text>':'<text x="'+(X(f.mw_tripped)+6)+'" y="'+(y+12)+'">'+esc(txt)+'</text>');});
 if(S3.loss_limit_mw!=null)s.push('<line class="lim" x1="'+X(S3.loss_limit_mw)+'" x2="'+X(S3.loss_limit_mw)+'" y1="12" y2="'+(H-34)+'" stroke="var(--vw)"/><text x="'+X(S3.loss_limit_mw)+'" y="10" text-anchor="middle" style="fill:var(--vw)">loss limit '+fmtI(S3.loss_limit_mw)+' MW</text>');
 s.push('<text x="'+((lab+W-end)/2)+'" y="'+(H-3)+'" text-anchor="middle">MW tripped by one fault (top '+F.length+')</text></svg>');q('#s3chart').innerHTML=s.join('');}

/* ---------------- Screen 4: charts ---------------- */
var PAL=['#0a9396','#ae2012','#ee9b00','#005f73','#9b2226','#2a9d8f','#ca6702','#3a0ca3'];
function lineChart(target,t,series,opt){
 var W=boxW(target),H=opt.h||220,R=12,T=14,B=34,ys=[];series.forEach(function(s){s.y.forEach(function(v){if(v!=null&&isFinite(v))ys.push(v);});});
 (opt.hl||[]).forEach(function(h){if(h.v!=null&&isFinite(h.v))ys.push(h.v);});
 var y0=Math.min.apply(null,ys),y1=Math.max.apply(null,ys);if(y1-y0<1e-6){y0-=0.5;y1+=0.5;}var pad=(y1-y0)*0.08;y0-=pad;y1+=pad;
 var L=26+7*Math.max(y0.toFixed(opt.dec).length,y1.toFixed(opt.dec).length);
 var t0=t[0],t1=t[t.length-1];function X(v){return L+(W-L-R)*(v-t0)/((t1-t0)||1);}function Y(v){return T+(H-T-B)*(1-(v-y0)/(y1-y0));}
 var s=['<svg class="chart" width="'+W+'" height="'+H+'" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="'+esc(opt.label)+'">'],st=niceStep(y1-y0);
 for(var g=Math.ceil(y0/st)*st;g<=y1;g+=st){s.push('<line class="gl" x1="'+L+'" x2="'+(W-R)+'" y1="'+Y(g)+'" y2="'+Y(g)+'"/><text x="'+(L-6)+'" y="'+(Y(g)+4)+'" text-anchor="end">'+g.toFixed(opt.dec)+'</text>');}
 var ts=niceStep((t1-t0)*(W<500?1.6:1));for(var x=Math.ceil(t0/ts)*ts;x<=t1+1e-9;x+=ts){s.push('<text x="'+X(x)+'" y="'+(H-B+15)+'" text-anchor="middle">'+x.toFixed(ts<1?1:0)+'</text>');}
 s.push('<line class="ax" x1="'+L+'" x2="'+(W-R)+'" y1="'+(H-B)+'" y2="'+(H-B)+'"/><text x="'+(W-R)+'" y="'+(H-3)+'" text-anchor="end">time (s)</text>');
 s.push('<text x="12" y="'+(T+(H-T-B)/2)+'" transform="rotate(-90 12 '+(T+(H-T-B)/2)+')" text-anchor="middle">'+esc(opt.ylabel)+'</text>');
 if(opt.band&&opt.band.t1>t0){var bx=X(Math.max(opt.band.t0,t0)),bw=Math.max(X(opt.band.t1)-bx,2);s.push('<rect x="'+bx+'" y="'+T+'" width="'+bw+'" height="'+(H-T-B)+'" fill="var(--wk)" opacity=".18"/><text x="'+(bx+bw+4)+'" y="'+(T+10)+'">'+esc(opt.band.label)+'</text>');}
 (opt.hl||[]).forEach(function(h){if(h.v==null||!isFinite(h.v))return;s.push('<line class="lim" x1="'+L+'" x2="'+(W-R)+'" y1="'+Y(h.v)+'" y2="'+Y(h.v)+'" stroke="'+h.c+'"/>');});
 (opt.marks||[]).forEach(function(m){if(m.t<t0||m.t>t1)return;s.push('<line class="lim" x1="'+X(m.t)+'" x2="'+X(m.t)+'" y1="'+T+'" y2="'+(H-B)+'" stroke="var(--ok)"/><text x="'+(X(m.t)+4)+'" y="'+(T+22)+'" style="fill:var(--ok)">'+esc(m.label)+'</text>');});
 series.forEach(function(sr){var p=[];for(var i=0;i<t.length;i++){var v=sr.y[i];if(v==null||!isFinite(v))continue;p.push((p.length?'L':'M')+X(t[i]).toFixed(1)+','+Y(v).toFixed(1));}
  s.push('<path d="'+p.join('')+'" fill="none" stroke="'+sr.c+'" stroke-width="'+(sr.w||2)+'" stroke-linejoin="round"'+(sr.dash?' stroke-dasharray="'+sr.dash+'"':'')+'/>');});
 s.push('<line class="cursor" x1="'+L+'" x2="'+L+'" y1="'+T+'" y2="'+(H-B)+'" style="display:none"/></svg>');
 var key=series.map(function(sr){return '<span><i'+(sr.dash?' class="dash"':'')+' style="background:'+sr.c+'"></i>'+esc(sr.name)+'</span>';}).concat((opt.hl||[]).filter(function(h){return h.v!=null&&isFinite(h.v);}).map(function(h){return '<span><i style="background:'+h.c+';height:2px"></i>'+esc(h.label)+'</span>';}));
 q(target).innerHTML=s.join('')+'<div class="keyrow">'+key.join('')+'</div>';
 var c=q(target+' .cursor');return function(tt){if(tt==null||tt<t0||tt>t1){c.style.display='none';return;}c.style.display='';var xx=X(tt);c.setAttribute('x1',xx);c.setAttribute('x2',xx);};}

/* ---------------- Screen 4: events and playback ---------------- */
var curEv=0,cursorF=null,cursorV=null,cursorB=null,vZoom=false;
var VMAP=new NetMap('#vmap','volt');
function isFaultBus(id){var E=EV[curEv];return !!(E&&String(E.r.fault_bus)===String(id));}
function evBand(R){return R.mode==='fault'?{t0:1,t1:1+R.clearing_time_s,label:'fault '+(1).toFixed(2)+'–'+(1+R.clearing_time_s).toFixed(2)+' s'}:{t0:1,t1:1.02,label:'sites trip'};}
function s4(){
 if(!EV.length){q('#s4sum').innerHTML='<p class="empty">Screen 4 was not run. '+esc(D.s4_skipped||'')+'</p>';['.s4g','#s4cmp','#evtabs'].forEach(function(id){q(id).style.display='none';});return;}
 var tabs=q('#evtabs');EV.forEach(function(e,k){var b=el('button',{type:'button','class':'dbtn',role:'tab','data-k':k,title:'Fault at '+fname(e.r.fault_bus)+', '+fmtI(e.r.mw_tripped)+' MW tripped'},'Event '+(k+1)+' · '+esc(fshort(e.r.fault_bus))+' · '+fmtI(e.r.mw_tripped)+' MW');
  b.addEventListener('click',function(){pickEvent(k);});tabs.appendChild(b);});
 var distinct=EV.length>1&&EV.every(function(e,i){return EV.every(function(f,j){return i===j||e.r.sites_tripped.join()!==f.r.sites_tripped.join();});});
 q('#evhint').innerHTML=(EV.length>1?'Event 1 is the worst fault. Select event 2'+(EV.length>2?' or '+EV.length:'')+' to compare'+(distinct?'; each event trips a different group of sites':'')+'. ':'')+'The playback starts automatically: pause it with \u275a\u275a, drag the slider, or change the speed.';
 var anyBack=EV.some(function(e){return e.r.returns&&e.r.returns.length;}),anyB=EV.some(function(e){return e.r.f_end_no_bess_hz!=null;});
 var h=['<table><thead><tr><th>Event</th><th>Fault</th><th class="n">MW tripped</th><th>Sites</th><th class="n">f peak Hz</th><th class="n">f settled Hz</th><th class="n">RoCoF Hz/s</th><th class="n">V max after clearing</th>'+(anyBack?'<th class="n">MW back</th><th class="n">f min after return</th>':'')+(anyB?'<th class="n" title="How much the BESS lowered the settled frequency rise">BESS effect</th>':'')+'<th class="n">Angle spread</th><th>Status</th></tr></thead><tbody>'];
 EV.forEach(function(e,k){var R=e.r;h.push('<tr data-k="'+k+'" style="cursor:pointer"><td>'+(k+1)+'</td><td>'+esc(fshort(R.fault_bus))+'</td><td class="n">'+fmtI(R.mw_tripped)+'</td><td>'+esc(R.sites_tripped.join(', '))+'</td><td class="n">'+fmt(R.f_max_hz,3)+'</td><td class="n">'+(R.completed?fmt(R.f_end_hz,3):'-')+
  '</td><td class="n">'+fmt(R.rocof_max_hz_s,3)+'</td><td class="n">'+fmt(R.v_max_post_pu,3)+' pu'+(R.v_max_post_bus!=null?' (bus '+esc(R.v_max_post_bus)+')':'')+'</td>'+(anyBack?'<td class="n">'+fmtI(R.mw_returned||0)+'</td><td class="n">'+(R.returns&&R.returns.length?fmt(R.f_min_after_return_hz,3):'-')+'</td>':'')+(anyB?'<td class="n">'+(R.f_end_no_bess_hz!=null?fmt((R.f_end_no_bess_hz-R.f_end_hz)*1000,1)+' mHz':'-')+'</td>':'')+'<td class="n">'+fmt(R.angle_spread_max_deg,1)+'°</td><td>'+(R.completed?'<span class="pill ok">completed</span>':'<span class="pill flag">not completed</span>')+'</td></tr>');});
 h.push('</tbody></table>');q('#s4tab').innerHTML=h.join('');if(EV.length<2)q('#s4cmp').style.display='none';
 qa('#s4tab tr[data-k]').forEach(function(tr){tr.addEventListener('click',function(){pickEvent(+tr.dataset.k);window.scrollTo({top:0,behavior:REDUCED?'auto':'smooth'});});});
 q('#pp').addEventListener('click',function(){playing?stopPlay():startPlay();});
 q('#pslider').addEventListener('input',function(){stopPlay();frame(+this.value);});
 q('#vzoom').addEventListener('change',function(e){vZoom=e.target.checked;drawCharts();});
 VMAP.onFrame(function(){frame(fi,true);});
 q('#vlegend').innerHTML='<span>Voltage <span class="ramp" style="background:linear-gradient(90deg,#d92d20,#dc6803 45%,var(--node) 70%,var(--node) 80%,#7a5af8)"></span>0 → 1.0 → 1.1+ pu; circles grow as voltage moves from 1.0 pu</span>'+
  '<span><i class="ring"></i>faulted bus</span><span><i class="dm" style="background:var(--muted)"></i>site, × = disconnected</span><span>numbers: pu</span>'+(Object.keys(BESSAT).length?'<span><i class="batt"></i>grid BESS</span>':'');
 setEvent(0);}
function setEvent(k){curEv=k;var E=EV[k],R=E.r;
 qa('#evtabs button').forEach(function(b){var on=+b.dataset.k===k;b.classList.toggle('on',on);b.setAttribute('aria-selected',on?'true':'false');});
 var h=[];if(!R.completed)h.push('<p class="warn">'+esc(R.message)+'</p>');
 if(edited)h.push('<p class="warn">The sites were edited in this page. Screen 4 shows the simulation of the run\'s sites; rerun with the downloaded sites file to update it.</p>');
 var back=R.returns&&R.returns.length?' Back from backup: <b>'+fmtI(R.mw_returned)+' MW</b> ('+R.returns.map(function(x){return esc(x[0])+' at '+x[1]+' s';}).join(', ')+').':'';
 h.push('<p style="margin:2px 0 6px">'+(R.mode==='fault'?('Three-phase fault at <b>'+esc(fname(R.fault_bus))+'</b> at t = 1 s, cleared in '+R.clearing_time_s+' s; '):('No fault simulated; the sites that trip for a fault at <b>'+esc(fname(R.fault_bus))+'</b>: '))+
  '<b>'+fmtI(R.mw_tripped)+' MW</b> disconnected at t = 1 s ('+esc(R.sites_tripped.join(', ')||'none')+').'+back+' Loads: constant '+esc(R.load_model)+'.</p>');
 h.push('<div class="dgrid"><div><span>Frequency peak</span><b>'+fmt(R.f_max_hz,3)+' Hz</b></div><div><span>Settled</span><b>'+(isFinite(R.f_end_hz)&&R.f_end_hz!=null?fmt(R.f_end_hz,3)+' Hz':'not completed')+'</b> <span class="sub" style="display:inline;text-transform:none;letter-spacing:0">hand est. '+fmt(R.f0_hz+R.df_end_hand_hz,3)+'</span></div>'+
  '<div><span>Largest RoCoF</span><b>'+fmt(R.rocof_max_hz_s,3)+' Hz/s</b> <span class="sub" style="display:inline;text-transform:none;letter-spacing:0">hand est. '+fmt(R.rocof_hand_hz_s,3)+'</span></div>'+
  '<div><span>Highest V after clearing</span><b>'+fmt(R.v_max_post_pu,3)+' pu</b> <span class="sub" style="display:inline;text-transform:none;letter-spacing:0">'+(R.v_max_post_bus!=null?'bus '+esc(R.v_max_post_bus):'')+'</span></div>'+
  '<div><span>Highest V at end</span><b>'+(isFinite(R.v_end_max_pu)&&R.v_end_max_pu!=null?fmt(R.v_end_max_pu,3)+' pu':'not completed')+'</b> <span class="sub" style="display:inline;text-transform:none;letter-spacing:0">'+(R.v_end_max_bus!=null?'bus '+esc(R.v_end_max_bus):'')+'</span></div><div><span>Rotor-angle spread</span><b>'+fmt(R.angle_spread_max_deg,1)+'°</b></div>'+
  (R.returns&&R.returns.length?'<div><span>Lowest f after return</span><b>'+fmt(R.f_min_after_return_hz,3)+' Hz</b></div><div><span>Voltage drop on return</span><b>'+fmt(R.v_drop_on_return_pu,3)+' pu</b> <span class="sub" style="display:inline;text-transform:none;letter-spacing:0">bus '+esc(R.v_drop_on_return_bus)+'</span></div>':'')+'</div>');
 if(R.bess&&R.bess.length){var dd=D.dyn&&D.dyn.bess_deadband_hz!=null?fmt(D.dyn.bess_deadband_hz*1000,0)+' mHz':'';
  var cmp=R.f_end_no_bess_hz!=null&&isFinite(R.f_end_no_bess_hz),sub=function(t){return ' <span class="sub" style="display:inline;text-transform:none;letter-spacing:0">'+t+'</span>';};
  h.push('<div class="bessbox"><h3>BESS frequency response</h3><p class="hint" style="margin:0 0 6px">'+R.bess.map(function(u){return esc(u.id)+': '+fmtI(u.rating_mw)+' MW, '+u.droop_pct+'% droop'+(u.start_mw?', starting at '+fmtI(u.start_mw)+' MW':', idle before the event');}).join('; ')+
   (dd?'. Deadband '+dd:'')+'. Responds to over-frequency (ANDES ESD1 model).</p><div class="dgrid">'+
   '<div><span>BESS output</span><b>'+fmt(R.bess_mw_start,0)+' → '+fmt(R.bess_mw_min,0)+' MW</b>'+sub('most charging')+'</div>'+
   (cmp?'<div><span>Settled without BESS</span><b>'+fmt(R.f_end_no_bess_hz,3)+' Hz</b>'+sub('with: '+fmt(R.f_end_hz,3))+'</div><div><span>BESS lowered the settled rise</span><b>'+fmt((R.f_end_no_bess_hz-R.f_end_hz)*1000,1)+' mHz</b>'+sub('hand est. '+fmt((R.df_end_hand_no_bess_hz-R.df_end_hand_hz)*1000,1))+'</div>'+
    '<div><span>Peak without BESS</span><b>'+fmt(R.f_max_no_bess_hz,3)+' Hz</b>'+sub('with: '+fmt(R.f_max_hz,3))+'</div>':'<div><span>Comparison</span><b>not run</b></div>')+'</div></div>');}
 q('#s4sum').innerHTML=h.join('');
 q('#s4play').style.display=E.anim?'':'none';if(E.anim){var sl=q('#pslider');sl.max=E.anim.t.length-1;fi=0;sl.value=0;}
 if(cur==='s4'){s4Sizes();VMAP.render();drawCharts();}}
function pickEvent(k){stopPlay();setEvent(k);if(cur==='s4'&&EV[k].anim&&!REDUCED){frame(0);startPlay();}}
function s4Sizes(){var wide=window.innerWidth>1180,top=q('section[data-v="s4"]>.panel'),used=(q('.dtop').offsetHeight||70)+((top&&top.offsetHeight)||130)+56,
 hc=wide?Math.max(150,Math.min(260,Math.floor((window.innerHeight-used-150)/2))):200;
 q('#vmap').style.height=wide?Math.max(300,2*hc-30)+'px':'';return hc;}
function drawCharts(){var E=EV[curEv],R=E.r,T=E.series;if(!T)return;var tall=s4Sizes();
 var marks=(R.returns||[]).map(function(x){return x[1];}).filter(function(v,i,a){return a.indexOf(v)===i;}).map(function(t){return {t:t,label:'demand back'};});
 var fs=[{name:'center-of-inertia frequency',y:T.f,c:'#0a9396'}];if(T.f0b)fs.push({name:'same event, no BESS response',y:T.f0b,c:'var(--muted)',w:1.5,dash:'5 3'});
 cursorF=lineChart('#s4f',T.t,fs,{label:'Frequency',ylabel:'Hz',dec:3,h:tall,marks:marks,
  hl:[{v:R.f0_hz,c:'var(--muted)',label:'nominal'},{v:R.f0_hz+R.df_end_hand_hz,c:'var(--wk)',label:'hand estimate, settled'}],band:evBand(R)});
 var t0=vZoom?(R.mode==='fault'?1+R.clearing_time_s:1)+0.02:-1,ix=[];T.t.forEach(function(v,i){if(v>=t0)ix.push(i);});function pick(a){return ix.map(function(i){return a[i];});}
 var sv=[{name:'highest at any bus',y:pick(T.vmax),c:'var(--muted)',w:1.5,dash:'5 3'}];Object.keys(T.v).forEach(function(b,i){
  var ids=RUN.sites.filter(function(s){return String(s.bus)===b;}).map(function(s){return s.id;});sv.push({name:'bus '+b+(ids.length?' ('+ids.join(', ')+')':''),y:pick(T.v[b]),c:PAL[i%PAL.length]});});
 cursorV=lineChart('#s4v',pick(T.t),sv,{label:'Bus voltages',ylabel:'pu',dec:vZoom?3:2,h:tall,hl:[],band:vZoom?null:evBand(R),marks:marks});
 var bw=q('#s4bwrap');bw.hidden=!T.pb;cursorB=T.pb?lineChart('#s4b',T.t,[{name:'total BESS output',y:T.pb,c:'#7a5af8'}],{label:'BESS output',ylabel:'MW',dec:0,h:Math.max(150,Math.round(tall*0.75)),
  hl:[{v:R.bess_mw_start,c:'var(--muted)',label:'starting output'}],band:evBand(R),marks:marks}):null;
 if(E.anim){var A=E.anim;if(cursorF)cursorF(A.t[fi]);if(cursorV)cursorV(A.t[fi]);if(cursorB)cursorB(A.t[fi]);}}
function vColor(v){if(v==null)return 'var(--node)';
 function mix(a,b,f){return 'rgb('+[0,1,2].map(function(i){return Math.round(a[i]+(b[i]-a[i])*f);}).join(',')+')';}
 var red=[217,45,32],amb=[220,104,3],gry=[195,204,213],vio=[122,90,248];
 if(v<0.5)return mix(red,red,0);if(v<0.85)return mix(red,amb,(v-0.5)/0.35);if(v<0.95)return mix(amb,gry,(v-0.85)/0.1);
 if(v<=1.05)return 'var(--node)';return mix(gry,vio,Math.min((v-1.05)/0.07,1));}
var fi=0,playing=false,raf=null,lastTs=0,simT=0;
function frame(i,quiet){var E=EV[curEv];if(!E)return;var A=E.anim;if(!A)return;fi=Math.max(0,Math.min(i,A.t.length-1));var t=A.t[fi],R=E.r;if(!quiet||!playing)simT=t;
 var faultOn=R.mode==='fault'&&t>=1&&t<1+R.clearing_time_s,tripped=t>=1,backAt={};
 (R.returns||[]).forEach(function(x){backAt[x[0]]=x[1];});
 function off(id){return tripped&&R.sites_tripped.indexOf(id)>=0&&!(backAt[id]!=null&&t>=backAt[id]);}
 qa('#vmap .lfring').forEach(function(c){c.style.display=(faultOn&&c.dataset.f===String(R.fault_bus))?'':'none';});
 qa('#vmap .bus').forEach(function(g){var id=g.dataset.b,vs=A.v[id],v=vs?vs[fi]:null,sh=g.querySelector('.shape'),r0=+g.dataset.r,rr=r0+(v==null?0:Math.min(Math.abs(1-v)*14,8)),x=+g.dataset.x,y=+g.dataset.y;
  sh.setAttribute('fill',vColor(v));
  if(sh.tagName==='rect'){sh.setAttribute('x',x-rr);sh.setAttribute('y',y-rr);sh.setAttribute('width',2*rr);sh.setAttribute('height',2*rr);}else sh.setAttribute('r',rr);
  var fr=g.querySelector('.fring');if(fr)fr.style.display=(faultOn&&String(R.fault_bus)===id)?'':'none';
  var vl=g.querySelector('.vlab');if(vl)vl.textContent=(v==null?'':v.toFixed(2));
  qa('.site',g).forEach(function(p){p.classList.toggle('tripped',off(p.dataset.site));});
  qa('.xm',g).forEach(function(x2){x2.style.display=off(x2.dataset.site)?'':'none';});});
 var mwOff=0;RUN.sites.forEach(function(s){if(R.sites_tripped.indexOf(s.id)>=0&&tripped){var tm=s.trip_mw;if(backAt[s.id]!=null&&t>=backAt[s.id])tm-=tm*(s.rfrac==null?1:s.rfrac);mwOff+=tm;}});
 var low=null;RUN.sites.forEach(function(s){var vs=A.v[String(s.bus)];if(vs&&(low==null||vs[fi]<low.v))low={v:vs[fi],id:s.id};});
 var anyBack=Object.keys(backAt).some(function(id){return t>=backAt[id];});
 var phase=faultOn?'<b class="c-vw">fault on</b>':(t<1?'before the event':(anyBack?'<b class="c-ok">demand coming back</b>':(t<1+(R.mode==='fault'?R.clearing_time_s:0)+0.5?'fault cleared, recovering':'after the event')));
 q('#readout').innerHTML='t = <b>'+t.toFixed(2)+' s</b> · '+phase+' · f = <b>'+A.f[fi].toFixed(3)+' Hz</b>'+(low?' · lowest site <b>'+low.v.toFixed(2)+' pu</b> ('+esc(low.id)+')':'')+(tripped?' · '+fmtI(Math.min(mwOff,R.mw_tripped))+' MW off':'');
 q('#pslider').value=fi;if(cursorF)cursorF(t);if(cursorV)cursorV(t);if(cursorB)cursorB(t);}
function startPlay(){var E=EV[curEv];if(!E||!E.anim)return;if(fi>=E.anim.t.length-1)frame(0);playing=true;var b=q('#pp');b.innerHTML='&#10074;&#10074;';b.setAttribute('aria-label','Pause');lastTs=0;simT=E.anim.t[fi];raf=requestAnimationFrame(tick);}
function stopPlay(){playing=false;if(raf)cancelAnimationFrame(raf);raf=null;var b=q('#pp');if(b){b.innerHTML='&#9654;';b.setAttribute('aria-label','Play');}}
function tick(ts){if(!playing)return;var A=EV[curEv].anim;if(lastTs){var dt=Math.min((ts-lastTs)/1000,0.1)*(+q('#pspeed').value);
 var R0=EV[curEv].r,nearBack=(R0.returns||[]).some(function(x){return simT>=x[1]-0.05&&simT<=x[1]+1;});
 var slow=((simT>=0.95&&simT<=2.2)||nearBack)?0.2:1;   // slow motion around the event so the fault and recovery are visible
 simT+=dt*slow;var j=fi;while(j<A.t.length-1&&A.t[j+1]<=simT)j++;if(j!==fi)frame(j,true);
 if(fi>=A.t.length-1){stopPlay();return;}}
 lastTs=ts;raf=requestAnimationFrame(tick);}

/* ---------------- site editor: Screens 1 to 3 recomputed in the page ----------------
   Same classical model as the Python tool: Z-bus of the run's network (flat start),
   retained voltage |1 - Z[k,f] / Z[f,f]|, faults along lines from the closed form in zbus.py,
   the site's ride-through rule, and Screen 3's ranking. Screen 4 and the power-flow columns
   of Screen 1 need a rerun. */
function zAt(i,j){var k=i*ED.n+j;return [ED.zr[k],ED.zi[k]];}
function cdiv(a,b){var d=b[0]*b[0]+b[1]*b[1];return [(a[0]*b[0]+a[1]*b[1])/d,(a[1]*b[0]-a[0]*b[1])/d];}
function rd(v,d){var p=Math.pow(10,d);return Math.round(v*p)/p;}
function siteQ(s){var q=s.p_mw*Math.tan(Math.acos(s.pf));return s.lead?-q:q;}
function pfStale(sites){var a=RUN.sites;if(sites.length!==a.length)return true;
 return sites.some(function(s,i){var o=a[i];return s.id!==o.id||String(s.bus)!==String(o.bus)||s.p_mw!==o.p_mw||Math.abs(s.pf-o.pf)>1e-9||!!s.lead!==!!o.lead||s.frac!==o.frac||
  Math.abs(onsite(s)-onsite(o))>1e-9||Math.abs(tripMW(s)-tripMW(o))>1e-9;});}
function recompute(sites){
 var fc=ED.cols,stale=pfStale(sites);
 var zff=fc.map(function(c){if(c.k==='b')return zAt(c.p,c.p);var a=c.a,zii=zAt(c.i,c.i),zjj=zAt(c.j,c.j),zij=zAt(c.i,c.j),w1=(1-a)*(1-a),w2=a*a,w3=2*a*(1-a),w4=a*(1-a);
  return [w1*zii[0]+w2*zjj[0]+w3*zij[0]+w4*c.zr,w1*zii[1]+w2*zjj[1]+w3*zij[1]+w4*c.zi];});
 var ret=[],trips=[];
 sites.forEach(function(s){var k=ED.pos[String(s.bus)],rv=[],tv=[];
  fc.forEach(function(c,j){var z;if(c.k==='b')z=zAt(k,c.p);else{var a=c.a,zi=zAt(k,c.i),zj=zAt(k,c.j);z=[(1-a)*zi[0]+a*zj[0],(1-a)*zi[1]+a*zj[1]];}
   var r=cdiv(z,zff[j]),v=Math.max(Math.hypot(1-r[0],-r[1]),0);rv.push(v);tv.push(tripsAt(s,v)?1:0);});
  ret.push(rv);trips.push(tv);});
 var s1=sites.map(function(s,i){var k=ED.pos[String(s.bus)],z=zAt(k,k),sc=100/Math.hypot(z[0],z[1]),q=siteQ(s),o=RUN.s1[i];
  var row={site_id:s.id,bus:s.bus,p_mw:s.p_mw,q_mvar:rd(q,3),scmva:rd(sc,1),x_over_r:z[0]>1e-12?rd(z[1]/z[0],2):null,scr_load:rd(sc/s.p_mw,2),
   dv_inst_pct:rd(tripMW(s)*z[0]+q*s.frac*z[1],2),onsite_mw:rd(onsite(s),3),net_mw:rd(s.p_mw-onsite(s),3),trip_mw:rd(tripMW(s),3)};
  ['dv_dp_pct_per_100mw','dv_dq_pct_per_100mvar','v_pre_pu','dv_trip_poi_pct','dv_trip_max_pct','dv_trip_max_bus'].forEach(function(f){row[f]=stale?null:o[f];});
  row.flag=stale?'rerun':o.flag;return row;});
 var s2={fault_buses:S2.fault_buses,kv:S2.kv,info:S2.info,retained:ret.map(function(r){return r.map(function(v){return rd(v,4);});}),trips:trips};
 return {s1:s1,s2:s2,s3:commonMode(sites,ret,trips),_ret:ret};}
function commonMode(sites,ret,trips){
 var F=S2.fault_buses,tmw=sites.map(tripMW);
 var faults=F.map(function(fb,j){var ids=[],mw=0;sites.forEach(function(s,i){if(trips[i][j]){ids.push(s.id);mw+=tmw[i];}});
  return {fault_bus:fb,kind:S2.info[j].kind,kv:S2.kv[j],sites_tripped:ids,mw_tripped:rd(mw,3),_j:j};});
 var mean=F.map(function(_,j){var a=0;sites.forEach(function(_,i){a+=ret[i][j];});return rd(sites.length?a/sites.length:0,9);});
 var ranked=faults.slice().sort(function(a,b){return (b.mw_tripped-a.mw_tripped)||(b.sites_tripped.length-a.sites_tripped.length)||(mean[a._j]-mean[b._j])||(a._j-b._j);});
 function clean(f){return {fault_bus:f.fault_bus,kind:f.kind,kv:f.kv,sites_tripped:f.sites_tripped,mw_tripped:f.mw_tripped};}
 var w=ranked[0],co={},lim=SET.loss_limit_mw;
 sites.forEach(function(a,i){co[a.id]={};sites.forEach(function(b,k){var n=0;F.forEach(function(_,j){if(trips[i][j]&&trips[k][j])n++;});co[a.id][b.id]=n;});});
 var sets=[],byKey={};ranked.forEach(function(f){if(!(f.mw_tripped>0))return;var key=f.sites_tripped.join('\u0001');
  if(!byKey[key]){byKey[key]={sites_tripped:f.sites_tripped,mw_tripped:f.mw_tripped,worst_fault_bus:f.fault_bus,fault_buses:[]};sets.push(byKey[key]);}byKey[key].fault_buses.push(f.fault_bus);});
 sets.forEach(function(t){t.n_faults=t.fault_buses.length;});
 return {worst_fault_bus:w&&w.mw_tripped>0?w.fault_bus:null,worst_mw:w?w.mw_tripped:0,worst_sites:w?w.sites_tripped:[],total_site_mw:rd(tmw.reduce(function(a,b){return a+b;},0),3),
  faults_tripping_any:faults.filter(function(f){return f.sites_tripped.length;}).length,faults_tripping_multiple_sites:faults.filter(function(f){return f.sites_tripped.length>1;}).length,
  top_faults:ranked.slice(0,10).filter(function(f){return f.mw_tripped>0;}).map(clean),co_trip:co,loss_limit_mw:lim,
  faults_over_limit:ranked.filter(function(f){return lim!=null&&f.mw_tripped>lim;}).map(clean),trip_sets:sets};}

var EDIT=null;          // the sites as edited (null until the first change)
var BUSES=ED?Object.keys(ED.pos):[];
function edRows(){return EDIT||RUN.sites;}
function edDefault(bus){var ids=edRows().map(function(s){return s.id;}),n=edRows().length+1,id='NEW-'+n;while(ids.indexOf(id)>=0){n++;id='NEW-'+n;}
 return {id:id,bus:bus,p_mw:200,q_mvar:0,pf:0.98,lead:false,v_rt:0.7,t_rt:0,frac:1,trip_mw:200,name:'added in the dashboard',curve:[],ret:null,rfrac:1,
 solar:0,bess:0,brate:0,droop:null,mode:'disconnects'};}
function edAdd(bus){if(!ED)return;var rows=JSON.parse(JSON.stringify(edRows()));rows.push(edDefault(bus==null?BUSES[0]:bus));apply(rows);if(cur!=='overview')show('overview');
 var p=q('#edpanel');if(p&&p.scrollIntoView)p.scrollIntoView({behavior:REDUCED?'auto':'smooth',block:'start'});}
function curveText(s){return (s.curve||[]).map(function(p){return p[0]+':'+p[1];}).join(', ');}
// One input per field; checks follow sites.py.
var FIELDS=[['id','Site','text','wid'],['bus','Bus','bus','w2'],['p_mw','MW','num','w1'],['pf','Power factor','num','w2'],['lead','Type','pft','wt'],
 ['v_rt','Rides through at or above (pu)','num','w2'],['t_rt','...below it for up to (s)','num','w2'],['curve','Ride-through curve (pu:s, ...)','text','w3'],
 ['frac','Trip fraction','num','w2'],['ret','Back after (s)','num','w2'],['rfrac','Share back','num','w2'],
 ['solar','Solar (MW)','num','w2'],['bess','BESS (MW)','num','w2'],['brate','BESS rating (MW)','num','w2'],
 ['droop','BESS droop (%)','opt','w2'],['mode','Onsite on trip','mode','wt']];
function edTable(){var rows=edRows(),h=['<table><thead><tr>'];FIELDS.forEach(function(f){h.push('<th>'+f[1]+'</th>');});h.push('<th></th></tr></thead><tbody>');
 rows.forEach(function(s,i){h.push('<tr>');FIELDS.forEach(function(f){var k=f[0],v=k==='curve'?curveText(s):((k==='ret'||k==='droop')?(s[k]==null?'':s[k]):(s[k]==null?0:s[k])),cl=f[3];
  if(f[2]==='pft')h.push('<td class="'+cl+'"><select data-i="'+i+'" data-f="lead" aria-label="Power factor type, '+esc(s.id)+'"><option value="0"'+(s.lead?'':' selected')+'>lagging</option><option value="1"'+(s.lead?' selected':'')+'>leading</option></select></td>');
  else if(f[2]==='mode')h.push('<td class="'+cl+'"><select data-i="'+i+'" data-f="mode" aria-label="Onsite solar and BESS when the site trips, '+esc(s.id)+'"><option value="disconnects"'+(s.mode==='stays'?'':' selected')+'>goes off</option><option value="stays"'+(s.mode==='stays'?' selected':'')+'>keeps running</option></select></td>');
  else h.push('<td class="'+cl+'"><input data-i="'+i+'" data-f="'+k+'" value="'+esc(v)+'" aria-label="'+esc(f[1]+', '+s.id)+'"'+(f[2]==='bus'?' list="ed-buses"':'')+(f[2]==='num'||f[2]==='bus'||f[2]==='opt'?' inputmode="decimal"':'')+'></td>');});
  h.push('<td><button type="button" class="dbtn rm" data-rm="'+i+'" aria-label="Remove '+esc(s.id)+'">&times;</button></td></tr>');});
 h.push('</tbody></table><datalist id="ed-buses">'+BUSES.map(function(b){return '<option value="'+esc(b)+'">';}).join('')+'</datalist>');
 q('#ed-tab').innerHTML=h.join('');
 qa('#ed-tab input,#ed-tab select').forEach(function(inp){inp.addEventListener('change',edChange);});
 qa('#ed-tab [data-rm]').forEach(function(b){b.addEventListener('click',function(){var rows=JSON.parse(JSON.stringify(edRows()));rows.splice(+b.dataset.rm,1);apply(rows);});});}
function num(t){t=String(t).trim();if(t==='')return NaN;var v=Number(t);return isFinite(v)?v:NaN;}
function check(s,rows,i){var e=[];
 if(!String(s.id).trim())e.push(['id','The site name is blank.']);
 if(rows.some(function(o,k){return k!==i&&o.id===s.id;}))e.push(['id','Site name '+s.id+' is used twice.']);
 if(ED.pos[String(s.bus)]==null)e.push(['bus','Bus '+s.bus+' is not in the network (or is a transformer star point).']);
 if(!(s.p_mw>0))e.push(['p_mw','MW must be greater than 0.']);
 if(!(s.pf>0&&s.pf<=1))e.push(['pf','The power factor must be greater than 0 and at most 1.']);
 if(!(s.v_rt>0&&s.v_rt<1))e.push(['v_rt','The ride-through voltage must be between 0 and 1 pu.']);
 if(!(s.t_rt>=0))e.push(['t_rt','The ride-through time cannot be negative.']);
 if(!(s.frac>=0&&s.frac<=1))e.push(['frac','The trip fraction must be between 0 and 1.']);
 if(s.ret!=null&&!(s.ret>0&&s.ret<=120))e.push(['ret','The return delay must be greater than 0 and at most 120 s (blank: no return).']);
 if(!(s.rfrac>=0&&s.rfrac<=1))e.push(['rfrac','The share that comes back must be between 0 and 1.']);
 if(!(s.solar>=0))e.push(['solar','Onsite solar cannot be negative.']);
 if(!(s.brate>=Math.abs(s.bess)-1e-9))e.push(['brate','The BESS rating must be at least the size of its output ('+Math.abs(s.bess)+' MW).']);
 if(s.droop!=null&&!(s.droop>=0.5&&s.droop<=20))e.push(['droop','The BESS droop must be between 0.5 and 20% (blank: no frequency response).']);
 if(s.droop!=null&&!(s.brate>0))e.push(['droop','A droop needs a BESS: enter its rating.']);
 if(!(s.p_mw-onsite(s)>1e-9))e.push([s.solar?'solar':'bess','Onsite solar and BESS output must be smaller than the site\'s MW (the tool screens sites that draw power from the grid).']);
 var seen={};(s.curve||[]).forEach(function(p){if(!(p[0]>=0&&p[0]<s.v_rt))e.push(['curve','Curve voltages must be at least 0 and below '+s.v_rt+' pu.']);if(!(p[1]>=0))e.push(['curve','Curve times cannot be negative.']);
  if(seen[p[0]])e.push(['curve','The curve has two points at '+p[0]+' pu.']);seen[p[0]]=1;});
 return e;}
function edChange(ev){var t=ev.target,i=+t.dataset.i,f=t.dataset.f,rows=JSON.parse(JSON.stringify(edRows())),s=rows[i],v=t.value,bad=false;
 if(f==='id'||f==='bus')s[f]=String(v).trim();
 else if(f==='lead')s.lead=v==='1';
 else if(f==='mode')s.mode=v==='stays'?'stays':'disconnects';
 else if(f==='droop'){s.droop=String(v).trim()===''?null:num(v);if(s.droop!=null&&isNaN(s.droop))bad=true;}
 else if(f==='brate'){s.brate=String(v).trim()===''?Math.abs(s.bess||0):num(v);if(isNaN(s.brate))bad=true;}
 else if((f==='solar'||f==='bess')&&String(v).trim()===''){s[f]=0;}
 else if(f==='bess'){s.bess=num(v);if(isNaN(s.bess))bad=true;else if(!(s.brate>=Math.abs(s.bess)))s.brate=Math.abs(s.bess);}
 else if(f==='curve'){var pts=[];String(v).split(/[,;]/).forEach(function(part){part=part.trim();if(!part)return;var m=part.split(':');var a=num(m[0]),b=num(m[1]);if(m.length!==2||isNaN(a)||isNaN(b))bad=true;else pts.push([a,b]);});s.curve=pts.sort(function(a,b){return a[0]-b[0];});}
 else if(f==='ret'){s.ret=String(v).trim()===''?null:num(v);if(s.ret!=null&&isNaN(s.ret))bad=true;}
 else{s[f]=num(v);if(isNaN(s[f]))bad=true;}
 var errs=bad?[[f,'"'+v+'" is not valid here (numbers only'+(f==='curve'?'; write points as pu:s, for example 0.5:0.05, 0.6:0.2':'')+').']]:check(s,rows,i);
 qa('#ed-tab [data-i="'+i+'"]').forEach(function(x){x.removeAttribute('aria-invalid');});
 if(errs.length){errs.forEach(function(e){var x=q('#ed-tab [data-i="'+i+'"][data-f="'+e[0]+'"]');if(x)x.setAttribute('aria-invalid','true');});
  q('#ed-msg').innerHTML='<p class="warn">'+esc(s.id||('Row '+(i+1)))+': '+esc(errs[0][1])+' Results are not updated until this is fixed.</p>';return;}
 q('#ed-msg').innerHTML='';apply(rows);}
function apply(rows){rows.forEach(function(s){var q0=siteQ(s);s.q_mvar=rd(q0,3);s.trip_mw=rd(tripMW(s),3);});
 EDIT=rows;edited=JSON.stringify(rows)!==JSON.stringify(RUN.sites);
 if(!rows.length){q('#ed-msg').innerHTML='<p class="warn">Add at least one site to screen.</p>';edTable();return;}
 if(!edited){SITES=RUN.sites;S1=RUN.s1;S2=RUN.s2;S3=RUN.s3;EDIT=null;}
 else{var r=recompute(rows);SITES=rows;S1=r.s1;S2=r.s2;S3=r.s3;}
 derive();refreshAll();}
function refreshAll(){kpis();badges();s1();s2();s2tab();s3();if(drawn.s1)s1chart();if(drawn.s2)rtchart();if(drawn.s3)s3chart();
 MAP.render();select(has3&&(selBus==null||S2.fault_buses.map(String).indexOf(selBus)<0&&!ED.pos[selBus])?S3.worst_fault_bus:(selBus||S2.fault_buses[0]));
 notes();banner();rerunBox();edTable();if(EV.length)setEvent(curEv);}
function sitesCsv(rows){var head=['site_id','bus','p_mw','power_factor','pf_type','ride_through_v_pu','ride_through_t_s','trip_fraction','return_delay_s','return_fraction',
 'solar_mw','bess_mw','bess_rating_mw','bess_droop_pct','onsite_on_trip','name'];
 function z(v){return v?v:'';}
 return csv([head].concat(rows.map(function(s){return [s.id,s.bus,s.p_mw,rd(s.pf,6),s.lead?'leading':'lagging',s.v_rt,s.t_rt,s.frac,s.ret==null?'':s.ret,s.ret==null?'':(s.rfrac==null?1:s.rfrac),
  z(s.solar),z(s.bess),z(s.brate),s.droop==null?'':s.droop,s.mode||'disconnects',s.name||''];})));}
function curvesCsv(rows){var r=[['site_id','v_pu','t_s']];rows.forEach(function(s){(s.curve||[]).forEach(function(p){r.push([s.id,p[0],p[1]]);});});return csv(r);}
function hasCurves(){return edRows().some(function(s){return s.curve&&s.curve.length;});}
function rerunCmd(){var net=/^ieee39$/.test(D.network)?'ieee39':'YOUR_NETWORK',c='largeload-screen run '+net+' --sites edited_sites.csv';
 if(hasCurves())c+=' --ride-through edited_curves.csv';
 if(SET.clearing_time_s!==0.1)c+=' --clearing-time '+SET.clearing_time_s;
 if(SET.loss_limit_mw!=null)c+=' --loss-limit '+SET.loss_limit_mw;
 var lp=(SET.line_points_pct||[]).join(',');if(lp!=='50')c+=' --line-faults '+(lp||'none');
 if(SET.fault_min_kv)c+=' --fault-min-kv '+SET.fault_min_kv;
 if(SET.dv_watch_pct!==3)c+=' --dv-watch '+SET.dv_watch_pct;if(SET.dv_flag_pct!==5)c+=' --dv-flag '+SET.dv_flag_pct;
 var Y=D.dyn;if(Y){(Y.bess||[]).forEach(function(b){c+=' --bess '+b[0]+':'+b[1];});
  if((Y.bess||[]).length&&Y.bess_droop_pct!==5)c+=' --bess-droop '+Y.bess_droop_pct;
  if(Y.bess_deadband_hz!=null&&Math.abs(Y.bess_deadband_hz-0.036)>1e-12)c+=' --bess-deadband '+Y.bess_deadband_hz;
  if(Y.mode!=='fault')c+=' --dyn-mode '+Y.mode;if(Y.load_model!=='impedance')c+=' --dyn-load '+Y.load_model;
  if(Y.t_end_s!==20)c+=' --dyn-time '+Y.t_end_s;if(Y.bess_compare===false)c+=' --no-bess-compare';}
 else if(/Switched off/.test(D.s4_skipped||''))c+=' --dynamic off';
 return c+' --dashboard dashboard.html --open';}
// Copy text to the clipboard (with a fallback for pages opened from a file)
function copyText(t,done){function fb(){var ta=el('textarea');ta.value=t;ta.setAttribute('readonly','');ta.style.position='fixed';ta.style.top='0';ta.style.opacity='0';
  document.body.appendChild(ta);ta.select();var ok=false;try{ok=document.execCommand('copy');}catch(e){}ta.remove();done(ok);}
 try{if(navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(t).then(function(){done(true);},fb);return;}}catch(e){}fb();}
function copyCmd(btn){copyText(rerunCmd(),function(ok){var o=btn.parentNode.querySelector('.ok');if(!o){o=el('span',{'class':'ok','aria-live':'polite'});btn.parentNode.appendChild(o);}
 o.textContent=ok?'Copied':'Select the command above and copy it';setTimeout(function(){o.textContent='';},2500);});}
// The "rerun needed" box in the Sites panel: what is out of date, and the two steps to update it
function rerunBox(){var b=q('#ed-rerun');if(!edited){b.hidden=true;b.innerHTML='';return;}b.hidden=false;var cv=hasCurves();
 b.innerHTML='<b>Rerun needed.</b> Screens 1 to 3 above already show your edits. Screen 4 and the power-flow columns of Screen 1 come from the last run; to update them:'+
  '<ol><li>Download the sites file'+(cv?' and the curves file':'')+' into the folder where you run the tool.</li><li>Copy the command, paste it in your terminal and press Enter. The new dashboard opens when the run ends.</li></ol>'+
  '<code id="rr-cmd">'+esc(rerunCmd())+'</code><div class="edbtns"><button type="button" class="dbtn on" id="rr-copy">Copy command</button>'+
  '<button type="button" class="dbtn" id="rr-dl">Download sites file</button>'+(cv?'<button type="button" class="dbtn" id="rr-dlc">Download curves file</button>':'')+'</div>';
 q('#rr-copy').addEventListener('click',function(){copyCmd(this);});q('#rr-dl').addEventListener('click',dlSites);
 var c2=q('#rr-dlc');if(c2)c2.addEventListener('click',function(){download('edited_curves.csv',curvesCsv(edRows()),'text/csv');});}
function banner(){var b=q('#edban');if(!edited){b.hidden=true;b.innerHTML='';return;}b.hidden=false;
 b.innerHTML='<span><b>Sites edited.</b> Screens 1 to 3 are recomputed in this page; Screen 4 and the power-flow columns are from the run. To update everything, download the sites file and rerun:</span><code>'+esc(rerunCmd())+'</code>'+
  '<button type="button" class="dbtn" id="ban-copy">Copy command</button><button type="button" class="dbtn" id="ban-dl">Download sites file</button><button type="button" class="dbtn" id="ban-reset">Reset</button>';
 q('#ban-copy').addEventListener('click',function(){copyCmd(this);});q('#ban-dl').addEventListener('click',dlSites);q('#ban-reset').addEventListener('click',edReset);}
function dlSites(){download('edited_sites.csv',sitesCsv(edRows()),'text/csv');}
function edReset(){q('#ed-msg').innerHTML='';apply(JSON.parse(JSON.stringify(RUN.sites)));}
function editorInit(){var hint=q('#ed-hint');
 if(!ED){hint.textContent=(D.ed&&D.ed.off)||'The site editor is not available for this run.';['#ed-add','#ed-reset'].forEach(function(id){q(id).style.display='none';});
  q('#ed-dl').addEventListener('click',dlSites);q('#ed-dlc').addEventListener('click',function(){download('curves.csv',curvesCsv(edRows()),'text/csv');});
  var h=['<table><thead><tr><th>Site</th><th class="n">Bus</th><th class="n">MW</th><th class="n">Threshold</th><th class="n">Trip fraction</th></tr></thead><tbody>'];
  RUN.sites.forEach(function(s){h.push('<tr><td>'+esc(s.id)+'</td><td class="n">'+esc(s.bus)+'</td><td class="n">'+fmtI(s.p_mw)+'</td><td class="n">'+thrText(s)+'</td><td class="n">'+s.frac+'</td></tr>');});
  q('#ed-tab').innerHTML=h.join('')+'</tbody></table>';return;}
 hint.innerHTML='Change a value, add a site (or select a bus on the map and choose <em>Add a site at bus …</em>), or remove one: Screens 1 to 3, the map and the key numbers update at once. Screen 4 then needs a rerun: the steps and a <em>Copy command</em> button appear here. Onsite columns: solar and BESS output behind the site\'s meter (BESS + discharging, &minus; charging); a BESS droop gives it frequency response in Screen 4 (blank: none).';
 q('#ed-add').addEventListener('click',function(){edAdd(selBus&&!isLine(selBus)&&ED.pos[selBus]!=null?selBus:null);});
 q('#ed-reset').addEventListener('click',edReset);q('#ed-dl').addEventListener('click',dlSites);
 q('#ed-dlc').addEventListener('click',function(){download('edited_curves.csv',curvesCsv(edRows()),'text/csv');});
 edTable();}
window.LLS={recompute:function(sites){return recompute(sites);},apply:apply,state:function(){return {sites:SITES,s1:S1,s2:S2,s3:S3,edited:edited};}};

/* ---------------- notes ---------------- */
function notes(){var labels={clearing_time_s:'Fault clearing time (s)',dv_watch_pct:'Voltage-change "watch" limit (%)',dv_flag_pct:'Voltage-change "flag" limit (%)',
 fault_min_kv:'Lowest faulted voltage (kV)',prefault:'Pre-fault voltage (Screen 2)',loss_limit_mw:'Loss limit (MW, Screen 3)',line_points_pct:'Faults along lines (% of length)'};
 var h=['<table><tbody>'];Object.keys(SET).forEach(function(k){var v=SET[k];if(k==='line_points_pct')v=v&&v.length?v.join(', '):'none (bus faults only)';h.push('<tr><th class="rowh">'+esc(labels[k]||k)+'</th><td>'+esc(v==null?'not set':v)+'</td></tr>');});
 if(edited)h.push('<tr><th class="rowh">Sites</th><td style="white-space:normal"><b>Edited in the dashboard</b>: Screens 1 to 3 recomputed in the page (classical model, flat start); Screen 4 and the power-flow columns are from the run.</td></tr>');
 SITES.forEach(function(s){h.push('<tr><th class="rowh">Site '+esc(s.id)+' (bus '+esc(s.bus)+')</th><td style="white-space:normal">'+fmtI(s.p_mw)+' MW; rides through at or above '+s.v_rt+' pu'+
  (s.curve&&s.curve.length?', below it along its curve ('+s.curve.map(function(p){return p[0]+' pu: '+p[1]+' s';}).join('; ')+')':(s.t_rt>0?', or below it for up to '+s.t_rt+' s':''))+'; '+Math.round(s.frac*100)+'% of demand trips'+
  (s.ret!=null?'; '+Math.round((s.rfrac==null?1:s.rfrac)*100)+'% of that comes back after '+s.ret+' s':'')+(hasOnsite(s)?'; onsite: '+esc(onsiteText(s))+'; the grid loses '+fmtI(tripMW(s))+' MW if it trips':'')+'</td></tr>');});
 var Y=D.dyn;if(Y&&EV.length){h.push('<tr><th class="rowh">Screen 4 simulation</th><td style="white-space:normal">'+(Y.mode==='fault'?'fault and site trips':'site trips only (no fault)')+'; loads constant '+esc(Y.load_model)+'; '+Y.t_end_s+' s simulated</td></tr>');
  h.push('<tr><th class="rowh">Grid BESS (Screen 4)</th><td style="white-space:normal">'+((Y.bess||[]).length?Y.bess.map(function(b){return fmtI(b[1])+' MW at bus '+esc(b[0]);}).join('; ')+', '+Y.bess_droop_pct+'% droop, idle before the event':'none')+'</td></tr>');
  if((Y.bess||[]).length||SITES.some(function(s){return s.droop!=null;}))h.push('<tr><th class="rowh">BESS deadband</th><td>'+fmt(Y.bess_deadband_hz*1000,0)+' mHz (a common screening value)</td></tr>');}
 h.push('<tr><th class="rowh">Map layout</th><td>'+esc(M.layout)+'</td></tr><tr><th class="rowh">Network</th><td>'+esc(D.network)+'</td></tr><tr><th class="rowh">Tool version</th><td>'+esc(D.version)+'</td></tr></tbody></table>');
 q('#settab').innerHTML=h.join('');q('#notes').innerHTML=D.notes.map(function(n){return '<li>'+esc(n)+'</li>';}).join('');}

s1();q('#s2sort').addEventListener('change',s2);q('#s2kind').addEventListener('change',s2);s2();s2tab();s3();s4();notes();editorInit();
select(has3?S3.worst_fault_bus:S2.fault_buses[0]);
var start=(location.hash||'').slice(1);show(views.some(function(v){return v.dataset.v===start;})?start:'overview');
window.addEventListener('beforeprint',function(){stopPlay();views.forEach(function(v){v.style.display='block';});MAP.render();s1chart();s3chart();if(EV.length)drawCharts();});
window.addEventListener('afterprint',function(){views.forEach(function(v){v.style.display='';});render(cur);});
})();
"""
