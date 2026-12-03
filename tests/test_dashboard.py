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
    assert d["s4"] is None and d["series"] is None      # Screen 4 not run in this fixture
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


def test_geodata_layout_for_builtin(ieee39):
    m = network_map(ieee39[0])
    assert m["layout"] == "geodata" and len(m["nodes"]) == 39 and len(m["edges"]) == 46
    assert all(40 <= n["x"] <= 960 for n in m["nodes"])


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
    assert d["s4"]["completed"] is True and len(d["series"]["t"]) <= 1501
    assert set(d["series"]["v"]) == {"4", "16", "21", "24"}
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
        pg.click('g.bus[data-b="4"]')
        assert "Fault at bus 4" in pg.inner_text("#det-h")
        b.close()
    assert errors == []
