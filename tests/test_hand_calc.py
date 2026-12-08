"""Hand-calculated checks of the classical short-circuit model and Screens 1-2.

Three-bus test network, 100 kV, 100 MVA base (Z_base = 100 ohm):

    [gen X''d = 0.1]--A --(j0.1)-- B --(j0.1)-- C--[grid, S_sc = 1000 MVA -> Z = j0.1]

Y-bus (per unit, times -j):          [[20, -10, 0], [-10, 20, -10], [0, -10, 20]]
Its inverse (det = 4000):            [[0.075, 0.05, 0.025], [0.05, 0.1, 0.05], [0.025, 0.05, 0.075]]
so Z-bus = j × that matrix. Then:
    S_sc(A) = 100 / 0.075 = 1333.3 MVA,  S_sc(B) = 100 / 0.1 = 1000 MVA
    Fault at B: V_A = 1 - 0.05 / 0.1 = 0.5 pu
    Fault at A: V_B = 1 - 0.05 / 0.075 = 0.3333 pu, V_C = 1 - 0.025 / 0.075 = 0.6667 pu

Fault at the middle m of line A-B (z = j0.1, a = 0.5):
    Z_mm = 0.25 × 0.075 + 0.25 × 0.1 + 2 × 0.25 × 0.05 + 0.25 × 0.1 = 0.09375
    Z_Am = 0.5 × 0.075 + 0.5 × 0.05 = 0.0625   ->  V_A = 1 - 0.0625 / 0.09375 = 0.3333 pu
    Z_Bm = 0.5 × 0.05 + 0.5 × 0.1   = 0.075    ->  V_B = 1 - 0.075 / 0.09375  = 0.2 pu
Check by hand with m as a real bus: A -(j0.05)- m -(j0.05)- B, the same result.
"""

import math

import numpy as np
import pandapower as pp
import pytest

from largeload_screen.errors import InputError
from largeload_screen.network import NetworkModel
from largeload_screen.screens import Settings, run_screens
from largeload_screen.sites import Site
from largeload_screen.zbus import build_model


def three_bus(grid_at_c=True):
    net = pp.create_empty_network(sn_mva=100)
    a = pp.create_bus(net, 100, name=1)
    b = pp.create_bus(net, 100, name=2)
    c = pp.create_bus(net, 100, name=3)
    g = pp.create_gen(net, a, p_mw=0, vm_pu=1.0, slack=not grid_at_c, sn_mva=100)
    net.gen.loc[g, ["xdss_pu", "rdss_ohm", "fault_source"]] = [0.1, 0.0, True]
    pp.create_line_from_parameters(net, a, b, 1, 0.0, 10.0, 0.0, 1.0)
    pp.create_line_from_parameters(net, b, c, 1, 0.0, 10.0, 0.0, 1.0)
    if grid_at_c:
        pp.create_ext_grid(net, c, vm_pu=1.0, s_sc_max_mva=1000.0, rx_max=0.0)
    net.sgen["fault_source"] = []
    return net


def test_zbus_matches_hand_calculation():
    zm = build_model(three_bus())
    expected = np.array([[0.075, 0.05, 0.025], [0.05, 0.1, 0.05], [0.025, 0.05, 0.075]])
    for i in range(3):
        assert np.allclose(zm.row(i), 1j * expected[i], atol=1e-12)
    assert np.allclose(zm.diag(), 1j * np.diag(expected), atol=1e-12)


def site(bus, p=100.0, q=0.0, v=0.6, t=0.0, frac=1.0, sid="S"):
    return Site(sid, bus, p, q, v, t, frac)


def test_screen1_and_screen2_hand_values():
    model = NetworkModel(three_bus(), "three-bus")
    sites = [site(1, sid="SA", v=0.6), site(2, q=50.0, sid="SB", v=0.4)]
    res = run_screens(model, sites, Settings(clearing_time_s=0.1, line_points_pct=()))
    sa, sb = res.strength
    assert sa.scmva == pytest.approx(1333.3, abs=0.05)
    assert sb.scmva == pytest.approx(1000.0, abs=0.05)
    assert sb.x_over_r is None                       # purely reactive network
    assert sb.scr_load == pytest.approx(10.0)
    # dv_inst = (P*R + Q*X) / S_base = (1.0*0 + 0.5*0.1) = 5 %
    assert sb.dv_inst_pct == pytest.approx(5.0, abs=1e-6)

    d = res.dips
    col = {b: j for j, b in enumerate(d.fault_buses)}
    assert d.retained[0, col[2]] == pytest.approx(0.5)        # V_A, fault at B
    assert d.retained[1, col[1]] == pytest.approx(1 / 3)      # V_B, fault at A
    assert d.retained[0, col[1]] == pytest.approx(0.0)        # own bus
    assert d.retained[1, col[3]] == pytest.approx(1 - 0.05 / 0.075)  # V_B, fault at C = 0.3333
    # Trip rule: SA (0.6 pu) trips for faults at A, B (0.5) and C? V_A(fault C) = 1 - 0.025/0.075 = 0.6667 -> no
    assert list(d.trips[0]) == [True, True, False]
    # SB (0.4 pu): V_B = 1/3 for faults at A and C, 0 at B -> trips for all three
    assert list(d.trips[1]) == [True, True, True]
    faults = {f["fault_bus"]: f for f in d.fault_summary()}
    assert faults[3]["mw_tripped"] == pytest.approx(100.0)
    assert faults[3]["sites_tripped"] == ["SB"]


def test_ride_through_time_prevents_trip():
    model = NetworkModel(three_bus(), "three-bus")
    res = run_screens(model, [site(1, v=0.6, t=0.15)], Settings(clearing_time_s=0.1, line_points_pct=()))
    assert not res.dips.trips.any()
    res = run_screens(model, [site(1, v=0.6, t=0.05)], Settings(clearing_time_s=0.1, line_points_pct=()))
    assert res.dips.trips.sum() == 2


def test_line_fault_hand_values():
    model = NetworkModel(three_bus(), "three-bus")
    res = run_screens(model, [site(1, sid="SA"), site(2, sid="SB")], Settings())
    d = res.dips
    j = d.fault_buses.index("1-2@50%")
    assert d.retained[0, j] == pytest.approx(1 / 3)
    assert d.retained[1, j] == pytest.approx(0.2)
    assert d.fault_buses == [1, 2, 3, "1-2@50%", "2-3@50%"]
    assert d.describe("2-3@50%") == "line 2-3 at 50%" and d.describe(2) == "bus 2"


def test_radial_network_beyond_fault_is_zero():
    zm = build_model(three_bus(grid_at_c=False))
    # Only source is the generator at A. Z = j[[0.1,0.1,0.1],[0.1,0.2,0.2],[0.1,0.2,0.3]].
    row_c = zm.row(2)
    assert np.allclose(row_c, 1j * np.array([0.1, 0.2, 0.3]))
    assert abs(1 - row_c[1] / zm.diag()[1]) == pytest.approx(0.0)        # V_C, fault at B
    assert abs(1 - zm.row(1)[2] / zm.diag()[2]) == pytest.approx(1 / 3)  # V_B, fault at C


def test_bus_tie_switch_merges_buses():
    net = three_bus()
    d = pp.create_bus(net, 100, name=4)
    pp.create_switch(net, 1, d, et="b", closed=True)
    zm = build_model(net)
    assert zm.pos[d] == zm.pos[1]
    assert zm.zkk(d) == pytest.approx(0.1j)


def test_generator_rating_conversion():
    net = three_bus()
    net.gen.loc[0, ["xdss_pu", "sn_mva"]] = [0.2, 200.0]   # 0.2 on 200 MVA = 0.1 on 100 MVA
    zm = build_model(net)
    assert zm.zkk(1) == pytest.approx(0.1j)


def test_missing_source_data_is_an_error():
    net = three_bus()
    net.gen.loc[0, "xdss_pu"] = math.nan
    with pytest.raises(InputError, match="xdss_pu"):
        build_model(net)


def test_ibr_is_not_a_source():
    net = three_bus()
    s = pp.create_sgen(net, 1, p_mw=50)
    net.sgen.loc[s, "fault_source"] = False
    assert build_model(net).zkk(1) == pytest.approx(0.1j)
