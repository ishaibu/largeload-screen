"""Dashboard: data content, safe embedding, layouts and the CLI option."""

import json
import re
import shutil
from pathlib import Path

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
    assert "http://" not in html and "https://" not in html      # works offline, nothing fetched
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
            "\u00b7 Cite: see the repository's CITATION.cff \u00b7 GPL-3.0-or-later")
    assert f'<footer class="foot">{line.replace(chr(39), "&#x27;")}</footer>' in html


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
