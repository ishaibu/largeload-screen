"""Onsite solar and BESS at the sites (Screens 1-4) and BESS frequency response (Screen 4)."""

import shutil
from pathlib import Path

import numpy as np
import pytest

from largeload_screen.cli import _bess, main
from largeload_screen.dynamics import DynSettings, settled_df_pu
from largeload_screen.errors import InputError
from largeload_screen.network import load_network
from largeload_screen.screens import Settings, run_dynamic, run_screens
from largeload_screen.sites import read_sites
from largeload_screen.zbus import build_model

DATA_DIR = Path(__file__).parents[1] / "src" / "largeload_screen" / "data"
ONSITE = DATA_DIR / "ieee39_sites_onsite_example.csv"
HEAD = "site_id,bus,p_mw,ride_through_v_pu,trip_fraction,solar_mw,bess_mw,bess_rating_mw,bess_droop_pct,onsite_on_trip\n"


def _sites(tmp_path, rows):
    p = tmp_path / "s.csv"
    p.write_text(HEAD + rows)
    return read_sites(p)


# ---------------------------------------------------------------- sites file

def test_mw_lost_follows_onsite_mode(tmp_path):
    a, b, c = _sites(tmp_path, "A,16,300,0.7,1,60,0,,,disconnects\n"
                               "B,21,250,0.7,0.8,40,20,50,5,stays\n"
                               "C,24,200,0.7,0.5,0,-50,100,,\n")
    assert (a.onsite_mw, a.net_mw, a.trip_mw) == (60, 240, 240)          # solar goes off with the site
    assert (b.net_mw, b.trip_mw) == (190, pytest.approx(200))            # 0.8 x the 250 MW load
    assert b.bess_responds and b.bess_rating_mw == 50 and b.bess_droop_pct == 5
    assert c.onsite_on_trip == "disconnects" and c.bess_rating_mw == 100
    assert (c.net_mw, c.trip_mw) == (250, 125)                           # charging BESS adds to the loss
    assert not c.bess_responds


def test_rating_defaults_to_bess_output(tmp_path):
    (s,) = _sites(tmp_path, "A,16,300,0.7,1,,-40,,,\n")
    assert s.bess_rating_mw == 40 and not s.bess_responds


@pytest.mark.parametrize("row, msg", [
    ("A,16,100,0.7,1,80,30,30,,\n", "must be smaller than p_mw"),
    ("A,16,100,0.7,1,-5,0,,,\n", "solar_mw cannot be negative"),
    ("A,16,100,0.7,1,0,40,20,,\n", "at least the size of bess_mw"),
    ("A,16,100,0.7,1,0,0,,5,\n", "needs a BESS"),
    ("A,16,100,0.7,1,0,0,50,30,\n", "between 0.5 and 20"),
    ("A,16,100,0.7,1,0,0,,,islands\n", "'disconnects' or 'stays'"),
])
def test_onsite_columns_are_checked(tmp_path, row, msg):
    with pytest.raises(InputError, match=msg):
        _sites(tmp_path, row)


def test_template_reads_back(tmp_path):
    main(["template", str(tmp_path / "t.csv")])
    a, b = read_sites(tmp_path / "t.csv")
    assert not a.has_onsite and b.solar_mw == 40 and b.bess_responds and b.onsite_on_trip == "stays"


# ---------------------------------------------------------------- Screens 1 to 3

@pytest.fixture(scope="module")
def onsite39():
    model, sites = load_network("ieee39"), read_sites(ONSITE)
    return model, sites, run_screens(model, sites, Settings())


def test_screen3_counts_mw_the_grid_loses(onsite39):
    _, sites, res = onsite39
    # DC-A 300 - 60 (solar goes off) = 240; DC-B 250 (BESS stays); DC-C 0.9 x 200 = 180 (solar stays);
    # DC-D 250 + 50 charging = 300
    assert [s.trip_mw for s in sites] == [240, 250, pytest.approx(180), 300]
    c = res.common
    assert c.total_site_mw == pytest.approx(970)
    assert [(t["sites_tripped"], t["mw_tripped"]) for t in c.trip_sets] == [
        (["DC-A", "DC-B", "DC-C"], 670), (["DC-B", "DC-C"], 430), (["DC-A", "DC-C"], 420), (["DC-C"], 180)]


def test_screen1_uses_net_demand_and_mw_lost(onsite39):
    model, sites, res = onsite39
    zm = build_model(model.net)
    for s, r in zip(sites, res.strength):
        b = model.bus_index(s.bus)
        zkk = complex(zm.row(b)[zm.pos[b]])
        # ΔV ≈ (P·R + Q·X) / S_base with P the MW the grid loses (S_base = 100 MVA, result in %)
        assert r.dv_inst_pct == pytest.approx(s.trip_mw * zkk.real + s.trip_mvar * zkk.imag, abs=0.006)
        assert (r.onsite_mw, r.net_mw, r.trip_mw) == (s.onsite_mw, s.net_mw, pytest.approx(s.trip_mw))


def test_screen1_power_flow_carries_net_demand(tmp_path):
    """A 300 MW site with 100 MW of solar draws what a plain 200 MW site draws."""
    model = load_network("ieee39")
    plain = _sites(tmp_path, "A,16,200,0.7,1,,,,,\n")
    p2 = tmp_path / "o.csv"
    p2.write_text(HEAD + "A,16,300,0.7,1,100,0,,,disconnects\n")
    solar = read_sites(p2)
    r1, r2 = run_screens(model, plain).strength[0], run_screens(model, solar).strength[0]
    assert r2.v_pre_pu == pytest.approx(r1.v_pre_pu, abs=1e-6)
    assert r2.dv_trip_poi_pct == pytest.approx(r1.dv_trip_poi_pct, abs=1e-6)


# ---------------------------------------------------------------- hand estimate with a deadband

def test_settled_df_with_deadband():
    # one governor (gain 20, wide range) and one BESS (gain 10, 0.2 pu, deadband 0.001 pu)
    units = [(20.0, 5.0), (10.0, 0.2, 0.001)]
    x = settled_df_pu(0.5, units)
    assert 20 * x + 10 * (x - 0.001) == pytest.approx(0.5)
    # ΔP smaller than what the governor absorbs inside the deadband: the BESS does nothing
    assert settled_df_pu(0.01, units) == pytest.approx(0.01 / 20)
    # the BESS at its limit
    assert settled_df_pu(10.0, [(20.0, 20.0), (10.0, 0.2, 0.001)]) == pytest.approx((10.0 - 0.2) / 20)
    assert np.isnan(settled_df_pu(1.0, [(10.0, 0.5, 0.001)]))


# ---------------------------------------------------------------- command line and settings

def test_bess_option_parsing():
    assert _bess("16:200") == (16, 200.0) and _bess("BUS7:50") == ("BUS7", 50.0)
    for bad in ("16", "16:x", ":200"):
        with pytest.raises(InputError, match="BUS:MW"):
            _bess(bad)


@pytest.mark.parametrize("kw, msg", [
    (dict(bess=((16, 0.0),)), "greater than 0"),
    (dict(bess=((16, 100.0), (16, 50.0))), "same bus twice"),
    (dict(bess=tuple((b, 10.0) for b in range(1, 7))), "At most 5"),
    (dict(bess_droop_pct=0.1), "--bess-droop"),
    (dict(bess_deadband_hz=1.0), "--bess-deadband"),
])
def test_bess_settings_are_checked(kw, msg):
    with pytest.raises(InputError, match=msg):
        DynSettings(**kw).check()


# ---------------------------------------------------------------- Screen 4 with ANDES

andes = pytest.importorskip("andes")


def test_bess_droop_and_settled_frequency_match_hand_values(onsite39):
    """Trip mode, constant-power loads: the BESS output follows its droop at the settled frequency,
    and the settled rise with and without the BESS matches the hand estimate."""
    model, sites, res = onsite39
    run_dynamic(model, sites, res, DynSettings(mode="trip", load_model="power", t_end_s=40, bess=((16, 500.0),),
                                               bess_droop_pct=2.0), n_events=1)
    d = res.dynamic
    assert d.completed, d.message
    assert d.mw_tripped == pytest.approx(670.0)          # net of DC-A's solar, as in Screen 3
    assert [u["id"] for u in d.bess] == ["BESS at bus 16", "DC-B BESS"]
    df = d.f_end_hz - d.f0_hz
    db, f0 = 0.036, d.f0_hz
    expect = -((df - db) / (0.02 * f0) * 500 + (df - db) / (0.02 * f0) * 100)
    assert d.series["bess_mw"][-1] == pytest.approx(expect, abs=0.5)
    assert d.bess_mw_start == pytest.approx(0.0, abs=1e-6) and d.bess_mw_min < expect
    # the comparison run: the BESS lowers the settled rise, as the hand estimate says
    assert d.f_end_no_bess_hz > d.f_end_hz
    assert df == pytest.approx(d.df_end_hand_hz, rel=0.05)
    assert d.f_end_no_bess_hz - f0 == pytest.approx(d.df_end_hand_no_bess_hz, rel=0.05)
    sim_gain = d.f_end_no_bess_hz - d.f_end_hz
    assert sim_gain == pytest.approx(d.df_end_hand_no_bess_hz - d.df_end_hand_hz, rel=0.25)
    assert len(d.series["f_coi_no_bess_hz"]) == len(d.series["t_s"])


def test_no_bess_means_no_comparison_run(tmp_path):
    model = load_network("ieee39")
    sites = read_sites(DATA_DIR / "ieee39_sites_example.csv")
    res = run_screens(model, sites)
    run_dynamic(model, sites, res, DynSettings(mode="trip", load_model="power"), n_events=1)
    d = res.dynamic
    assert d.bess == [] and np.isnan(d.f_end_no_bess_hz) and "bess_mw" not in d.series
    assert d.mw_tripped == pytest.approx(730.0)          # unchanged from v0.2.0


def test_bess_compare_can_be_switched_off(onsite39):
    model, sites, res = onsite39
    run_dynamic(model, sites, res, DynSettings(mode="trip", load_model="power", bess_compare=False), n_events=1)
    d = res.dynamic
    assert d.bess and np.isnan(d.f_end_no_bess_hz) and "bess_mw" in d.series


def test_stays_mode_keeps_onsite_output_after_the_trip(onsite39):
    """DC-C's 40 MW of solar keeps running when 90% of its load trips, so 180 MW is lost, not 144."""
    model, sites, res = onsite39
    run_dynamic(model, sites, res, DynSettings(mode="trip", load_model="power", bess_compare=False),
                fault_bus="4-5@50%")
    assert res.dynamic.sites_tripped == ["DC-C"] and res.dynamic.mw_tripped == pytest.approx(180.0)


def test_bess_at_unknown_bus(onsite39):
    model, sites, res = onsite39
    with pytest.raises(InputError, match="not in the dynamic case"):
        run_dynamic(model, sites, res, DynSettings(mode="trip", load_model="power", bess=((999, 100.0),)),
                    n_events=1)


def test_cli_with_bess_writes_comparison(tmp_path):
    out = tmp_path / "r.json"
    assert main(["run", "ieee39", "--sites", str(ONSITE), "--bess", "16:200", "--dyn-events", "1",
                 "--out", str(out), "--csv-dir", str(tmp_path / "csv"), "--dashboard", str(tmp_path / "d.html")]) == 0
    import json
    r = json.loads(out.read_text())
    s4 = r["screen4_load_loss_dynamics"]
    assert s4["settings"]["bess"] == [[16, 200.0]] and s4["settings"]["bess_droop_pct"] == 5.0
    ev = s4["events"][0]
    assert ev["f_end_no_bess_hz"] is not None and ev["bess_mw_min"] < 0
    head = (tmp_path / "csv" / "screen4_event1_timeseries.csv").read_text().splitlines()[0]
    assert "f_coi_no_bess_hz" in head and "bess_mw" in head
    import re
    html = (tmp_path / "d.html").read_text(encoding="utf-8")
    data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S).group(1))
    assert data["dyn"]["bess"] == [[16, 200.0]]
    assert len(data["s4"][0]["series"]["f0b"]) == len(data["s4"][0]["series"]["t"]) == len(data["s4"][0]["series"]["pb"])


# ---------------------------------------------------------------- dashboard

def test_dashboard_data_and_editor_with_onsite_sites(tmp_path, onsite39):
    from largeload_screen.dashboard import _site, dashboard_data, render_dashboard
    model, sites, _ = onsite39
    d = dashboard_data(model, sites, run_screens(model, sites))     # a fresh result: Screen 4 not run
    s = d["sites"][1]
    assert (s["brate"], s["droop"], s["mode"]) == (100.0, 2.0, "stays")
    assert d["dyn"] is None
    pw = pytest.importorskip("playwright.sync_api")
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("no Chrome or Chromium found")
    page = tmp_path / "d.html"
    page.write_text(render_dashboard(d), encoding="utf-8")
    # edited: DC-A solar 100 MW, DC-B's BESS charging 30 MW (goes off with the site)
    p = tmp_path / "e.csv"
    p.write_text(ONSITE.read_text().replace("DC-A,16,300,0.98,lagging,0.70,0.0,1.0,60,0,,,disconnects",
                                            "DC-A,16,300,0.98,lagging,0.70,0.0,1.0,100,0,,,disconnects")
                 .replace("DC-B,21,250,0.98,lagging,0.60,0.05,1.0,0,0,100,2,stays",
                          "DC-B,21,250,0.98,lagging,0.60,0.05,1.0,0,-30,100,2,disconnects"))
    edited = read_sites(p)
    ref = run_screens(model, edited)
    errors = []
    with pw.sync_playwright() as pwr:
        b = pwr.chromium.launch(executable_path=chrome, args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1280, "height": 900})
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(page.as_uri())
        out = pg.evaluate("(sites)=>{var r=LLS.recompute(sites);return {s1:r.s1,s3:r.s3};}",
                          [_site(s) for s in edited])
        # the same edit through the form: rerun box, command and copy button
        box = pg.locator('#ed-tab input[data-i="0"][data-f="solar"]')
        box.fill("100")
        box.dispatch_event("change")
        assert pg.locator("#ed-rerun").is_visible()
        assert "--sites edited_sites.csv" in pg.inner_text("#rr-cmd")
        pg.click("#rr-copy")
        pg.wait_for_timeout(300)
        assert pg.inner_text("#ed-rerun .ok") in ("Copied", "Select the command above and copy it")
        bad = pg.locator('#ed-tab input[data-i="0"][data-f="solar"]')
        bad.fill("500")
        bad.dispatch_event("change")
        assert "smaller than the site" in pg.inner_text("#ed-msg")
        blank = pg.locator('#ed-tab input[data-i="0"][data-f="solar"]')   # blank means 0, as in the file
        blank.fill("")
        blank.dispatch_event("change")
        assert pg.inner_text("#ed-msg") == ""
        assert pg.evaluate("LLS.state().s3.worst_mw") == pytest.approx(730.0)   # DC-A loses its full 300 MW
        pg.click("#ban-reset")
        # moving MW between solar and BESS at the same total leaves the power-flow columns valid
        for f, v in (("solar", "30"), ("bess", "30")):
            x = pg.locator(f'#ed-tab input[data-i="0"][data-f="{f}"]')
            x.fill(v)
            x.dispatch_event("change")
        assert "rerun" not in pg.inner_text("#s1tab").lower().split("mw is the site")[0]
        b.close()
    assert errors == []
    for got, want in zip(out["s1"], ref.strength):
        assert got["dv_inst_pct"] == pytest.approx(want.dv_inst_pct, abs=0.011)
        assert got["trip_mw"] == pytest.approx(want.trip_mw)
    assert out["s3"]["worst_mw"] == pytest.approx(ref.common.worst_mw)
    assert [t["mw_tripped"] for t in out["s3"]["trip_sets"]] == \
        pytest.approx([t["mw_tripped"] for t in ref.common.trip_sets])


def test_theme_switch(tmp_path, onsite39):
    from largeload_screen.dashboard import dashboard_data, render_dashboard
    pw = pytest.importorskip("playwright.sync_api")
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("no Chrome or Chromium found")
    model, sites, res = onsite39
    page = tmp_path / "d.html"
    page.write_text(render_dashboard(dashboard_data(model, sites, res)), encoding="utf-8")
    with pw.sync_playwright() as pwr:
        b = pwr.chromium.launch(executable_path=chrome, args=["--no-sandbox"])
        pg = b.new_page(color_scheme="light")
        pg.goto(page.as_uri())
        bg = "getComputedStyle(document.body).backgroundColor"
        light = pg.evaluate(bg)
        assert pg.get_attribute('#theme button[data-th="auto"]', "aria-pressed") == "true"
        pg.click('#theme button[data-th="dark"]')
        assert pg.evaluate("document.documentElement.dataset.theme") == "dark" and pg.evaluate(bg) != light
        pg.reload()                                              # the choice is kept
        assert pg.evaluate("document.documentElement.dataset.theme") == "dark"
        fg = "getComputedStyle(document.body).color"
        dark_fg = pg.evaluate(fg)
        pg.emulate_media(media="print")                          # printing in Dark gives the light colors
        assert pg.evaluate(fg) != dark_fg
        pg.emulate_media(media="screen")
        pg.click('#theme button[data-th="auto"]')
        assert pg.evaluate("document.documentElement.dataset.theme") is None and pg.evaluate(bg) == light
        dark = b.new_page(color_scheme="dark")                   # Auto follows the device
        dark.goto(page.as_uri())
        assert dark.evaluate(bg) != light
        dark.click('#theme button[data-th="light"]')
        assert dark.evaluate(bg) == light
        b.close()
