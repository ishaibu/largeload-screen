"""Screens on the built-in IEEE 39-bus example, outputs, CLI and input checks."""

import json
from pathlib import Path

import numpy as np
import pytest

from largeload_screen.cli import main
from largeload_screen.errors import InputError
from largeload_screen.network import load_network
from largeload_screen.output import write_csvs, write_json
from largeload_screen.screens import Settings, run_screens
from largeload_screen.sites import read_sites, write_template

EXAMPLE = Path(__file__).parents[1] / "src" / "largeload_screen" / "data" / "ieee39_sites_example.csv"

# Classical short-circuit MVA at the example buses, from SCR-Screen v0.6.1 (an
# independent implementation) on the same network data.
SCR_SCREEN_SCMVA = {16: 8865.0, 21: 6004.4, 24: 6545.6, 4: 6841.8}


@pytest.fixture(scope="module")
def result():
    return run_screens(load_network("ieee39"), read_sites(EXAMPLE))


def test_scmva_agrees_with_scr_screen(result):
    for row in result.strength:
        assert row.scmva == pytest.approx(SCR_SCREEN_SCMVA[row.bus], abs=0.1)


def test_scmva_live_cross_check_with_scr_screen():
    scr = pytest.importorskip("scr_screen.classical")
    model = load_network("ieee39")
    ours = {b: 100.0 / abs(z) for b, z in
            ((b, __import__("largeload_screen.zbus", fromlist=["build_model"]).build_model(model.net).zkk(b))
             for b in model.net.bus.index)}
    theirs, _ = scr.scmva_classical(model.net, list(model.net.bus.index))
    for b in theirs:
        assert ours[b] == pytest.approx(theirs[b], rel=1e-9)


def test_trip_matrix_follows_thresholds(result):
    d = result.dips
    sites = read_sites(EXAMPLE)
    for i, s in enumerate(sites):
        expect = (d.retained[i] < s.ride_through_v_pu) & (0.10 > s.ride_through_t_s)
        assert np.array_equal(d.trips[i], expect)
    # DC-D rides through every normally cleared fault (0.20 s > 0.10 s clearing)
    assert not d.trips[3].any()
    # a fault at a site's own bus always gives zero retained voltage
    for i, s in enumerate(sites):
        assert d.retained[i, d.fault_buses.index(int(s.bus))] == pytest.approx(0.0, abs=1e-9)


def test_flags_follow_limits(result):
    for r in result.strength:
        worst = max(abs(r.dv_trip_poi_pct), abs(r.dv_trip_max_pct))
        assert r.flag == ("flag" if worst > 5 else "watch" if worst > 3 else "ok")
        assert r.dv_trip_poi_pct > 0          # voltage rises when load trips
        assert r.dv_dp_pct_per_100mw < 0      # more load lowers voltage


def test_powerflow_prefault_and_kv_filter():
    model = load_network("ieee39")
    sites = read_sites(EXAMPLE)
    flat = run_screens(model, sites)
    pf = run_screens(model, sites, Settings(prefault="powerflow"))
    assert pf.dips.retained.shape == flat.dips.retained.shape
    assert np.max(np.abs(pf.dips.retained - flat.dips.retained)) < 0.15
    with pytest.raises(InputError, match="fault-min-kv"):
        run_screens(model, sites, Settings(fault_min_kv=1000))


def test_outputs(tmp_path, result):
    write_json(result, tmp_path / "r.json", "ieee39")
    data = json.loads((tmp_path / "r.json").read_text())
    assert data["tool"] == "LargeLoad-Screen"
    assert len(data["screen1_site_strength"]) == 4
    files = write_csvs(result, tmp_path / "csv")
    assert all(f.exists() and f.stat().st_size > 0 for f in files)


def test_cli_run_check_template(tmp_path, capsys):
    out = tmp_path / "r.json"
    assert main(["run", "ieee39", "--sites", str(EXAMPLE), "--out", str(out)]) == 0
    assert out.exists()
    assert main(["check", "ieee39"]) == 0
    assert main(["template", str(tmp_path / "s.csv")]) == 0
    assert main(["template", str(tmp_path / "s.csv")]) == 2        # exists, no --force
    assert main(["run", "ieee39", "--sites", str(tmp_path / "s.csv")]) == 0


@pytest.mark.parametrize("bad, msg", [
    ("site_id,bus,p_mw\nA,16,100\n", "missing column"),
    ("site_id,bus,p_mw,ride_through_v_pu\nA,16,-5,0.7\n", "greater than 0"),
    ("site_id,bus,p_mw,ride_through_v_pu\nA,16,100,1.2\n", "between 0 and 1"),
    ("site_id,bus,p_mw,ride_through_v_pu,power_factor\nA,16,100,0.7,1.5\n", "power_factor"),
    ("site_id,bus,p_mw,ride_through_v_pu\nA,16,100,0.7\nA,17,100,0.7\n", "used twice"),
    ("site_id,bus,p_mw,ride_through_v_pu,colour\nA,16,100,0.7,red\n", "unknown column"),
])
def test_site_file_errors(tmp_path, bad, msg):
    p = tmp_path / "s.csv"
    p.write_text(bad)
    with pytest.raises(InputError, match=msg):
        read_sites(p)


def test_unknown_bus_is_an_error(tmp_path):
    p = tmp_path / "s.csv"
    p.write_text("site_id,bus,p_mw,ride_through_v_pu\nA,999,100,0.7\n")
    with pytest.raises(InputError, match="Bus 999"):
        run_screens(load_network("ieee39"), read_sites(p))


def test_leading_power_factor(tmp_path):
    p = tmp_path / "s.csv"
    p.write_text("site_id,bus,p_mw,ride_through_v_pu,power_factor,pf_type\nA,16,100,0.7,0.95,leading\n")
    s = read_sites(p)[0]
    assert s.q_mvar == pytest.approx(-32.868, abs=1e-3)


def test_template_is_valid(tmp_path):
    write_template(tmp_path / "t.csv")
    assert len(read_sites(tmp_path / "t.csv")) == 2


def test_raw_network_end_to_end(tmp_path):
    pytest.importorskip("pypowsybl")
    raw = Path(__file__).parent / "data" / "ieee14.raw"
    p = tmp_path / "s.csv"
    p.write_text("site_id,bus,p_mw,ride_through_v_pu\nA,9,30,0.7\nB,14,20,0.8\n")
    model = load_network(str(raw))
    res = run_screens(model, read_sites(p))
    assert all(r.scmva > 0 for r in res.strength)
    n_lines = sum(1 for f in res.dips.fault_info if f["kind"] == "line")
    assert res.dips.retained.shape == (2, 14 + n_lines) and n_lines == int(model.net.line.in_service.sum())


def test_trip_sets_partition_the_faults(result):
    """Every fault that trips a site belongs to exactly one set; each set's MW is its sites' trip MW."""
    c, d = result.common, result.dips
    sets = c.trip_sets
    assert sum(t["n_faults"] for t in sets) == c.faults_tripping_any
    all_buses = [b for t in sets for b in t["fault_buses"]]
    assert len(all_buses) == len(set(all_buses))
    trip_mw = dict(zip(d.site_ids, d.site_trip_mw))
    by_fault = {f["fault_bus"]: f for f in d.fault_summary()}
    for t in sets:
        assert t["mw_tripped"] == pytest.approx(sum(trip_mw[s] for s in t["sites_tripped"]))
        assert all(by_fault[b]["sites_tripped"] == t["sites_tripped"] for b in t["fault_buses"])
        assert t["worst_fault_bus"] == t["fault_buses"][0]
    assert sets[0]["worst_fault_bus"] == c.worst_fault_bus
    assert len({tuple(t["sites_tripped"]) for t in sets}) == len(sets)
    # Example by hand: DC-A 300 MW, DC-B 250 MW, DC-C 200 MW x 0.9 = 180 MW, DC-D never trips.
    assert [(t["sites_tripped"], t["mw_tripped"]) for t in sets] == [
        (["DC-A", "DC-B", "DC-C"], 730.0), (["DC-A", "DC-C"], 480.0), (["DC-B", "DC-C"], 430.0), (["DC-C"], 180.0)]
    assert (result.common.trip_sets is not None)
