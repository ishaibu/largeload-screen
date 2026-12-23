"""Dashboard: data content, safe embedding, layouts and the CLI option."""

import json
import re
import shutil
from pathlib import Path

import numpy as np
import pytest

from largeload_screen.cli import main
from largeload_screen.dashboard import dashboard_data, network_map, render_dashboard
from largeload_screen.network import load_network
from largeload_screen.screens import Settings, run_screens
from largeload_screen.sites import read_sites

DATA = Path(__file__).parent / "data"
EXAMPLE = Path(__file__).parents[1] / "src" / "largeload_screen" / "data" / "ieee39_sites_example.csv"


def _embedded(html: str) -> dict:
    m = re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)
    assert m, "data block missing"
    return json.loads(m.group(1))


@pytest.fixture(scope="module")
def ieee39():
    model, sites = load_network("ieee39"), read_sites(EXAMPLE)
    return model, sites, run_screens(model, sites, Settings(loss_limit_mw=500))


def test_data_matches_results(ieee39):
    model, sites, res = ieee39
    d = dashboard_data(model, sites, res)
    assert [s["id"] for s in d["sites"]] == ["DC-A", "DC-B", "DC-C", "DC-D"]
    assert d["s1"][0]["scmva"] == res.strength[0].scmva
    assert d["s2"]["fault_buses"] == res.dips.fault_buses
    assert d["s2"]["trips"] == res.dips.trips.astype(int).tolist()
    assert d["s3"]["worst_mw"] == res.common.worst_mw
    assert d["s4"] == [] and d["s4_skipped"] == ""      # Screen 4 not run in this fixture
    assert d["settings"]["loss_limit_mw"] == 500


def test_html_round_trip_and_no_external_resources(ieee39):
    model, sites, res = ieee39
    html = render_dashboard(dashboard_data(model, sites, res))
    assert _embedded(html)["s3"]["worst_fault_bus"] == res.common.worst_fault_bus
    # Works offline, nothing fetched: the only web address is the footer's DOI link (a link, not a resource).
    rest = html.replace('href="https://doi.org/10.5281/zenodo.24873744"', "")
    assert "http://" not in rest and "https://" not in rest
    assert html.startswith("<!DOCTYPE html>")


def test_script_injection_in_names_is_escaped(ieee39, tmp_path):
    model, _, _ = ieee39
    p = tmp_path / "s.csv"
    p.write_text('site_id,bus,p_mw,ride_through_v_pu,name\nX</script><b>,16,100,0.7,"</script><script>alert(1)</script>"\n')
    sites = read_sites(p)
    html = render_dashboard(dashboard_data(model, sites, run_screens(model, sites)))
    assert "</script><script>alert(1)" not in html
    assert _embedded(html)["sites"][0]["name"] == "</script><script>alert(1)</script>"


def test_shared_layout_for_ieee39(ieee39):
    from largeload_screen.dashboard import _shared_layout
    m = network_map(ieee39[0])
    assert m["layout"] == "shared IEEE 39-bus one-line" and len(m["nodes"]) == 39 and len(m["edges"]) == 46
    assert all(40 <= n["x"] <= 960 for n in m["nodes"])
    # positions follow the shared drawing: bus 30 upper left, bus 36 far right
    pos = {n["id"]: (n["x"], n["y"]) for n in m["nodes"]}
    lay = _shared_layout()
    assert (pos[30][0] < pos[16][0] < pos[36][0]) == (lay[30][0] < lay[16][0] < lay[36][0])
    assert pos[37][1] < pos[16][1] < pos[32][1]                  # y grows downward, as in the drawing
    # generator buses (drawn as squares): the ten machines' terminal buses 30 to 39
    assert sorted(n["id"] for n in m["nodes"] if n["gen"]) == list(range(30, 40))


def test_footer_follows_suite_rule(ieee39):
    from largeload_screen import __version__
    model, sites, res = ieee39
    html = render_dashboard(dashboard_data(model, sites, res))
    line = (f"Screening only \u00b7 LargeLoad-Screen v{__version__} \u00b7 Developed by Shaibu Ibrahim, P.E. "
            "\u00b7 Cite: doi:10.5281/zenodo.24873744 \u00b7 GPL-3.0-or-later")
    doi = "doi:10.5281/zenodo.24873744"
    linked = line.replace(doi, f'<a href="https://doi.org/10.5281/zenodo.24873744" target="_blank" rel="noopener">{doi}</a>')
    assert f'<footer class="foot">{linked}</footer>' in html


def test_computed_layout_for_raw_case():
    pytest.importorskip("pypowsybl")
    m = network_map(load_network(str(DATA / "wscc9_3wxfr.raw"), dyr=None))
    assert m["layout"] == "computed"
    assert sum(n["star"] for n in m["nodes"]) == 1          # the three-winding transformer's star point
    ids = {n["i"] for n in m["nodes"]}
    assert all(a in ids and b in ids for a, b, _ in m["edges"])


def test_cli_dashboard(tmp_path):
    out = tmp_path / "d.html"
    assert main(["run", "ieee39", "--sites", str(EXAMPLE), "--dashboard", str(out)]) == 0
    d = _embedded(out.read_text(encoding="utf-8"))
    assert [e["r"]["fault_bus"] for e in d["s4"]] == [16, 4, 35]           # worst fault of each distinct trip set
    assert [len(e["r"]["sites_tripped"]) for e in d["s4"]] == [3, 2, 2]
    assert len({tuple(e["r"]["sites_tripped"]) for e in d["s4"]}) == 3
    assert all(e["r"]["completed"] for e in d["s4"])
    ev = d["s4"][0]
    assert len(ev["series"]["t"]) <= 1600 and set(ev["series"]["v"]) == {"4", "16", "21", "24"}
    assert len(ev["anim"]["v"]) == 39 and len(ev["anim"]["t"]) <= 600
    # the frames keep the instants around the fault, so the playback shows it
    t = ev["anim"]["t"]
    assert any(1.0 < x < 1.1 for x in t) and any(1.1 <= x < 1.15 for x in t)
    k = next(i for i, x in enumerate(t) if 1.0 < x < 1.1)
    assert ev["anim"]["v"]["16"][k] < 0.05                                 # bolted fault at bus 16
    assert main(["run", "ieee39", "--sites", str(EXAMPLE), "--dynamic", "off", "--dashboard", str(tmp_path / "d.txt")]) == 2


def test_page_runs_without_script_errors(tmp_path, ieee39):
    """Opens the page in a headless browser when Playwright and Chrome are available."""
    pw = pytest.importorskip("playwright.sync_api")
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("no Chrome or Chromium found")
    model, sites, res = ieee39
    page_file = tmp_path / "d.html"
    page_file.write_text(render_dashboard(dashboard_data(model, sites, res)), encoding="utf-8")
    errors = []
    with pw.sync_playwright() as p:
        b = p.chromium.launch(executable_path=chrome, args=["--no-sandbox"])
        pg = b.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(page_file.as_uri())
        for view in ("s1", "s2", "s3", "s4", "notes", "overview"):
            pg.select_option("#vsel", view) if pg.is_visible("#vsel") else pg.click(f'#nav button[data-v="{view}"]')
        pg.click('#map g.bus[data-b="4"] .shape', force=True)   # the pulsing ring never 'settles'
        assert "Fault at bus 4" in pg.inner_text("#det-h")
        b.close()
    assert errors == []


def test_playback_in_browser(tmp_path):
    """Plays back Screen 4 in a headless browser when Playwright and Chrome are available."""
    pw = pytest.importorskip("playwright.sync_api")
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("no Chrome or Chromium found")
    out = tmp_path / "d.html"
    assert main(["run", "ieee39", "--sites", str(EXAMPLE), "--dyn-events", "2", "--dashboard", str(out)]) == 0
    errors = []
    with pw.sync_playwright() as p:
        b = p.chromium.launch(executable_path=chrome, args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1300, "height": 900})
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(out.as_uri() + "#s4")
        assert pg.locator("#evtabs button").count() == 2
        k = pg.evaluate("(function(){var D=JSON.parse(document.getElementById('data').textContent);"
                        "var t=D.s4[0].anim.t;for(var i=0;i<t.length;i++)if(t[i]>1.0&&t[i]<1.1)return i;})()")
        pg.evaluate(f"(function(){{var s=document.getElementById('pslider');s.value={k};"
                    "s.dispatchEvent(new Event('input'));})()")
        assert "fault on" in pg.inner_text("#readout")
        assert pg.locator('#vmap .bus[data-b="16"] .fring').is_visible()
        assert pg.locator('#vmap .xm[data-site="DC-A"]').is_visible()          # DC-A trips in event 1
        assert not pg.locator('#vmap .xm[data-site="DC-D"]').is_visible()      # DC-D rides through
        pg.click('#pp')
        pg.wait_for_timeout(800)
        pg.click('#pp')
        t_after = float(pg.inner_text("#readout").split("t = ")[1].split(" s")[0])
        assert t_after > 1.06                                                  # playback advanced
        pg.click('#evtabs button[data-k="1"]')
        assert "bus 4 " in pg.inner_text("#s4sum") and "480 MW" in pg.inner_text("#s4sum")
        b.close()
    assert errors == []


@pytest.mark.parametrize("width,height", [(390, 844), (820, 1180), (1280, 760), (1920, 1080)])
def test_responsive_layout(tmp_path, ieee39, width, height):
    """No view scrolls sideways on phone, tablet, laptop or desktop; map zoom buttons work."""
    pw = pytest.importorskip("playwright.sync_api")
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("no Chrome or Chromium found")
    model, sites, res = ieee39
    page_file = tmp_path / "d.html"
    page_file.write_text(render_dashboard(dashboard_data(model, sites, res)), encoding="utf-8")
    errors = []
    with pw.sync_playwright() as p:
        b = p.chromium.launch(executable_path=chrome, args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": width, "height": height})
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(page_file.as_uri())
        for view in ("overview", "s1", "s2", "s3", "s4", "notes"):
            pg.evaluate(f"location.hash='{view}'")
            pg.reload()
            over = pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert over <= 1, f"{view} scrolls sideways by {over}px at {width}px"
        pg.evaluate("location.hash='overview'")
        pg.reload()
        before = pg.locator('#map g.bus[data-b="16"]').get_attribute("data-x")
        pg.click("#map .zin")
        after = pg.locator('#map g.bus[data-b="16"]').get_attribute("data-x")
        pg.click("#map .fit")
        fitted = pg.locator('#map g.bus[data-b="16"]').get_attribute("data-x")
        assert before != after and fitted == before
        # map search: a site name finds its bus and selects that fault; an unknown name says so
        pg.fill("#map .msearch input", "DC-B")
        pg.press("#map .msearch input", "Enter")
        assert pg.locator("#map .bus.found").get_attribute("data-b") == "21"
        assert pg.locator("#det-h").text_content() == "Fault at bus 21"
        pg.fill("#map .msearch input", "no such bus")
        pg.press("#map .msearch input", "Enter")
        assert pg.locator("#map .nf").text_content() == "not found"
        pg.evaluate("location.hash='s3'")
        pg.reload()
        assert pg.locator("#s3sets tbody tr").count() == 4
        b.close()
    assert errors == []


EDITOR_JS = """(sites)=>{var r=LLS.recompute(sites);return {ret:r._ret,trips:r.s2.trips,s1:r.s1,s3:r.s3};}"""


def _page_sites(sites):
    from largeload_screen.dashboard import _site
    return [_site(s) for s in sites]


def test_editor_matches_python_for_edited_sites(tmp_path, ieee39):
    """The page's Screens 1-3 for edited sites equal a Python run with those sites."""
    pw = pytest.importorskip("playwright.sync_api")
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("no Chrome or Chromium found")
    from largeload_screen.screens import run_screens
    from largeload_screen.sites import read_curves, read_sites
    model, sites, res = ieee39
    page_file = tmp_path / "d.html"
    page_file.write_text(render_dashboard(dashboard_data(model, sites, res)), encoding="utf-8")
    # edited: DC-D moved to bus 26, a new 150 MW leading site at bus 3 with a curve, DC-C 60 % trip
    p = tmp_path / "s.csv"
    p.write_text("site_id,bus,p_mw,power_factor,pf_type,ride_through_v_pu,ride_through_t_s,trip_fraction\n"
                 "DC-A,16,300,0.98,lagging,0.70,0,1\nDC-B,21,250,0.98,lagging,0.60,0.05,1\n"
                 "DC-C,24,200,0.99,lagging,0.80,0,0.6\nDC-D,26,250,0.98,lagging,0.50,0.20,1\n"
                 "NEW,3,150,0.97,leading,0.75,0,1\n")
    c = tmp_path / "c.csv"
    c.write_text("site_id,v_pu,t_s\nNEW,0.2,0.0\nNEW,0.5,0.15\n")
    edited = read_curves(c, read_sites(p))
    ref = run_screens(model, edited)
    with pw.sync_playwright() as pwr:
        b = pwr.chromium.launch(executable_path=chrome, args=["--no-sandbox"])
        pg = b.new_page()
        pg.goto(page_file.as_uri())
        out = pg.evaluate(EDITOR_JS, _page_sites(edited))
        b.close()
    assert np.allclose(np.array(out["ret"]), ref.dips.retained, atol=1e-5)
    assert (np.array(out["trips"], dtype=bool) == ref.dips.trips).all()
    for got, want in zip(out["s1"], ref.strength):
        assert got["scmva"] == pytest.approx(want.scmva, abs=0.11)
        assert got["x_over_r"] == pytest.approx(want.x_over_r, abs=0.011)
        assert got["dv_inst_pct"] == pytest.approx(want.dv_inst_pct, abs=0.011)
        assert got["flag"] == "rerun" and got["dv_trip_max_pct"] is None
    s3, want = out["s3"], ref.common
    assert s3["worst_fault_bus"] == want.worst_fault_bus and s3["worst_mw"] == pytest.approx(want.worst_mw)
    assert s3["faults_tripping_any"] == want.faults_tripping_any
    assert s3["faults_tripping_multiple_sites"] == want.faults_tripping_multiple_sites
    assert s3["co_trip"] == want.co_trip
    assert [(t["sites_tripped"], t["n_faults"], t["worst_fault_bus"]) for t in s3["trip_sets"]] == \
        [(t["sites_tripped"], t["n_faults"], t["worst_fault_bus"]) for t in want.trip_sets]


def test_editor_ui(tmp_path, ieee39):
    pw = pytest.importorskip("playwright.sync_api")
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("no Chrome or Chromium found")
    model, sites, res = ieee39
    page_file = tmp_path / "d.html"
    page_file.write_text(render_dashboard(dashboard_data(model, sites, res)), encoding="utf-8")
    errors = []
    with pw.sync_playwright() as pwr:
        b = pwr.chromium.launch(executable_path=chrome, args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1280, "height": 900})
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(page_file.as_uri())
        assert not pg.locator("#edban").is_visible()
        box = pg.locator('#ed-tab input[data-i="3"][data-f="bus"]')
        box.fill("26")
        box.dispatch_event("change")
        st = pg.evaluate("LLS.state()")
        assert st["edited"] and st["sites"][3]["bus"] == "26"
        assert pg.locator("#edban").is_visible() and "edited_sites.csv" in pg.inner_text("#edban")
        bad = pg.locator('#ed-tab input[data-i="0"][data-f="p_mw"]')
        bad.fill("-5")
        bad.dispatch_event("change")
        assert "greater than 0" in pg.inner_text("#ed-msg")
        assert pg.evaluate("LLS.state().sites[0].p_mw") == 300           # not applied
        pg.click("#ed-add")
        assert len(pg.evaluate("LLS.state().sites")) == 5
        pg.click("#ed-reset")
        assert not pg.evaluate("LLS.state().edited") and not pg.locator("#edban").is_visible()
        b.close()
    assert errors == []


def test_dashboard_data_for_v02_features(ieee39):
    model, sites, res = ieee39
    d = dashboard_data(model, sites, res)
    lines = [f for f in d["s2"]["info"] if f["kind"] == "line"]
    assert len(lines) == 35 and all({"fi", "ti", "pct"} <= set(f) for f in lines)
    assert d["ed"]["n"] == 39 and len(d["ed"]["cols"]) == len(d["s2"]["fault_buses"])
    assert {"curve", "ret", "rfrac", "pf", "lead"} <= set(d["sites"][0])
    off = dashboard_data(model, sites, run_screens(model, sites, Settings(prefault="powerflow")))
    assert "flat" in off["ed"]["off"]


def test_cli_return_curves_and_open_option(tmp_path, monkeypatch):
    data = Path(__file__).parents[1] / "src" / "largeload_screen" / "data"
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
    out = tmp_path / "d.html"
    assert main(["run", "ieee39", "--sites", str(data / "ieee39_sites_return_example.csv"), "--ride-through",
                 str(data / "ieee39_curves_example.csv"), "--dyn-events", "1", "--dyn-time", "8",
                 "--dashboard", str(out), "--open"]) == 0
    assert opened and opened[0].startswith("file:")
    d = _embedded(out.read_text(encoding="utf-8"))
    r = d["s4"][0]["r"]
    assert r["mw_returned"] > 0 and r["returns"] and r["f_min_after_return_hz"] is not None
    assert any(s["curve"] for s in d["sites"])
    assert main(["run", "ieee39", "--sites", str(data / "ieee39_sites_example.csv"), "--open"]) == 2


def test_site_strength_shows_exposure_next_to_scr(ieee39):
    model, sites, res = ieee39
    page = render_dashboard(dashboard_data(model, sites, res))
    assert "Faults that trip it" in page and "SCR is not ride-through" in page


def test_builtin_note_on_branch_23_36(ieee39):
    model, _, _ = ieee39
    assert any("23-36" in n and "transformer" in n for n in model.notes)


def test_colab_notebook_is_valid():
    import json
    nb = json.loads((Path(__file__).parents[1] / "examples" / "colab_quickstart.ipynb").read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    code = "\n".join("".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code")
    assert "largeload-screen>=0.3.1" in code and "largeload-screen run ieee39" in code
    for c in nb["cells"]:
        if c["cell_type"] == "code":
            assert c["outputs"] == []        # shipped without outputs


def test_footer_doi_is_a_link(ieee39):
    model, sites, res = ieee39
    page = render_dashboard(dashboard_data(model, sites, res))
    assert '<a href="https://doi.org/10.5281/zenodo.24873744"' in page
    assert ">doi:10.5281/zenodo.24873744</a>" in page
