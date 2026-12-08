"""Faults along lines (Screen 2) and ride-through curves."""

import copy
from pathlib import Path

import numpy as np
import pytest

from largeload_screen.errors import InputError
from largeload_screen.network import load_network
from largeload_screen.screens import Settings, run_screens
from largeload_screen.sites import Site, read_curves, read_sites

DATA = Path(__file__).parents[1] / "src" / "largeload_screen" / "data"
EXAMPLE = DATA / "ieee39_sites_example.csv"


def _split_line(model, line_idx, a):
    """Copy of the model with a real bus added at fraction a along a line."""
    m = copy.copy(model)
    net = copy.deepcopy(model.net)
    ln = net.line.loc[line_idx]
    f, t = int(ln.from_bus), int(ln.to_bus)
    nb = int(net.bus.index.max()) + 1
    net.bus.loc[nb] = net.bus.loc[f]
    net.bus.at[nb, "name"] = "999"   # keep numeric names so bus labels stay the same
    for (end_a, end_b, share) in ((f, nb, a), (nb, t, 1 - a)):
        i = int(net.line.index.max()) + 1
        net.line.loc[i] = ln
        net.line.at[i, "from_bus"], net.line.at[i, "to_bus"] = end_a, end_b
        net.line.at[i, "length_km"] = ln.length_km * share
    net.line.at[line_idx, "in_service"] = False
    m.net = net
    return m, nb


@pytest.mark.parametrize("a", [0.3, 0.5, 0.75])
def test_line_fault_equals_a_real_bus(a):
    """The closed-form Z[k,m], Z[m,m] equal a network with the point added as a bus."""
    model = load_network("ieee39")
    sites = read_sites(EXAMPLE)
    line_idx = int(model.net.line[(model.net.line.from_bus.isin([15, 16])) &
                                  (model.net.line.to_bus.isin([15, 16]))].index[0])   # bus 16 - bus 17
    ref = run_screens(model, sites, Settings(line_points_pct=(a * 100,)))
    lf = [f for f in ref.dips.fault_info if f["kind"] == "line" and f["line"] == line_idx][0]
    j = ref.dips.fault_buses.index(lf["id"])
    split, nb = _split_line(model, line_idx, a)
    got = run_screens(split, sites, Settings(line_points_pct=()))
    k = got.dips.fault_buses.index(split.bus_label(nb))
    assert np.allclose(ref.dips.retained[:, j], got.dips.retained[:, k], atol=1e-9)
    assert (ref.dips.trips[:, j] == got.dips.trips[:, k]).all()
    # bus faults do not change when the line is split
    nbus = sum(1 for f in ref.dips.fault_info if f["kind"] == "bus")
    assert np.allclose(ref.dips.retained[:, :nbus], got.dips.retained[:, :nbus], atol=1e-9)


def test_line_fault_options():
    model = load_network("ieee39")
    sites = read_sites(EXAMPLE)
    off = run_screens(model, sites, Settings(line_points_pct=()))
    assert all(f["kind"] == "bus" for f in off.dips.fault_info) and len(off.dips.fault_buses) == 39
    three = run_screens(model, sites, Settings(line_points_pct=(25.0, 50.0, 75.0)))
    n_lines = len(model.net.line)
    assert len(three.dips.fault_buses) == 39 + 3 * n_lines
    assert three.dips.describe("16-17@50%") == "line 16-17 at 50%"
    # a fault at 0.1% of a line from bus i is almost the bus fault at i
    near = run_screens(model, sites, Settings(line_points_pct=(0.1,)))
    j = near.dips.fault_buses.index("16-17@0.1%")
    i = near.dips.fault_buses.index(16)
    assert np.allclose(near.dips.retained[:, j], near.dips.retained[:, i], atol=0.01)
    for bad in ((0.0,), (100.0,), (50.0, 50.0)):
        with pytest.raises(InputError):
            Settings(line_points_pct=bad).check()


def test_default_screens_include_line_faults():
    res = run_screens(load_network("ieee39"), read_sites(EXAMPLE))
    kinds = [f["kind"] for f in res.dips.fault_info]
    assert kinds.count("bus") == 39 and kinds.count("line") == 35
    assert res.common.worst_fault_bus == 16 and res.common.worst_mw == 730.0
    assert [t["worst_fault_bus"] for t in res.common.trip_sets[:3]] == [16, 4, 35]


def _site(**kw):
    base = dict(site_id="X", bus=1, p_mw=100.0, q_mvar=0.0, ride_through_v_pu=0.7, ride_through_t_s=0.0,
                trip_fraction=1.0)
    base.update(kw)
    return Site(**base)


def test_curve_step_rule():
    s = _site(curve=((0.0, 0.01), (0.3, 0.05), (0.5, 0.2)))
    assert s.allowed_time(0.1) == 0.01
    assert s.allowed_time(0.3) == 0.05          # a point applies at its own voltage
    assert s.allowed_time(0.49) == 0.05         # no interpolation between points
    assert s.allowed_time(0.65) == 0.2
    assert s.allowed_time(0.7) == float("inf")  # at the threshold: rides through
    assert s.trips(0.45, 0.1) and not s.trips(0.55, 0.1) and not s.trips(0.45, 0.05)
    plain = _site(ride_through_t_s=0.05)
    assert plain.allowed_time(0.2) == 0.05 and plain.trips(0.2, 0.1) and not plain.trips(0.2, 0.05)
    nolow = _site(curve=((0.4, 0.5),))
    assert nolow.allowed_time(0.2) == 0.0       # below the lowest point


def test_curve_file_and_screens(tmp_path):
    sites = read_curves(DATA / "ieee39_curves_example.csv", read_sites(EXAMPLE))
    by = {s.site_id: s for s in sites}
    assert by["DC-B"].curve == ((0.0, 0.01), (0.3, 0.05), (0.5, 0.2)) and by["DC-A"].curve == ()
    model = load_network("ieee39")
    plain = run_screens(model, read_sites(EXAMPLE), Settings(line_points_pct=()))
    curved = run_screens(model, sites, Settings(line_points_pct=()))
    assert (curved.dips.retained == plain.dips.retained).all()
    for i, s in enumerate(sites):
        for j, v in enumerate(curved.dips.retained[i]):
            assert curved.dips.trips[i, j] == s.trips(v, 0.1)
    # DC-C rides through dips between 0.7 and 0.8 pu for 0.5 s, so it trips less often
    c = curved.dips.site_ids.index("DC-C")
    assert curved.dips.trips[c].sum() < plain.dips.trips[c].sum()
    bad = tmp_path / "c.csv"
    for text, msg in (("site_id,v_pu,t_s\nDC-Z,0.1,0.1\n", "not in the sites file"),
                      ("site_id,v_pu,t_s\nDC-A,0.75,0.1\n", "below the site's ride_through_v_pu"),
                      ("site_id,v_pu,t_s\nDC-A,0.1,-1\n", "negative"),
                      ("site_id,v_pu,t_s\nDC-A,0.1,0.1\nDC-A,0.1,0.2\n", "two points"),
                      ("site_id,v,t_s\nDC-A,0.1,0.1\n", "missing column")):
        bad.write_text(text)
        with pytest.raises(InputError, match=msg):
            read_curves(bad, read_sites(EXAMPLE))


def test_line_fault_on_one_of_two_parallel_circuits():
    """With a second circuit in parallel, the fault on circuit 1 still equals a real bus on it."""
    model = load_network("ieee39")
    net = model.net
    line_idx = int(net.line[(net.line.from_bus.isin([15, 16])) & (net.line.to_bus.isin([15, 16]))].index[0])
    twin = int(net.line.index.max()) + 1
    net.line.loc[twin] = net.line.loc[line_idx]
    sites = read_sites(EXAMPLE)
    ref = run_screens(model, sites, Settings(line_points_pct=(40.0,)))
    ids = [f["id"] for f in ref.dips.fault_info if f["kind"] == "line" and f["from"] == 16 and f["to"] == 17]
    assert ids == ["16-17@40%", "16-17#2@40%"]
    split, nb = _split_line(model, line_idx, 0.4)
    got = run_screens(split, sites, Settings(line_points_pct=()))
    j, k = ref.dips.fault_buses.index("16-17@40%"), got.dips.fault_buses.index(split.bus_label(nb))
    assert np.allclose(ref.dips.retained[:, j], got.dips.retained[:, k], atol=1e-9)
