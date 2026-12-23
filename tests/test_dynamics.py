"""Screens 3 and 4: common-mode trip and the time-domain load-loss simulation."""

from pathlib import Path

import numpy as np
import pytest

from largeload_screen.errors import InputError
from largeload_screen.network import NetworkModel, load_network
from largeload_screen.screens import Settings, common_mode, run_dynamic, run_screens
from largeload_screen.sites import Site, read_sites

from test_hand_calc import three_bus

pytest.importorskip("andes")
from largeload_screen.dynamics import T_EVENT, DynSettings, _rocof, settled_df_pu  # noqa: E402

DATA = Path(__file__).parent / "data"
EXAMPLE = Path(__file__).parents[1] / "src" / "largeload_screen" / "data" / "ieee39_sites_example.csv"


# ---------------------------------------------------------------- Screen 3 --

def test_common_mode_hand_values():
    # Three-bus case (see test_hand_calc): SA at A trips for faults at A and B;
    # SB at B trips for all three faults.
    model = NetworkModel(three_bus(), "three-bus")
    sites = [Site("SA", 1, 100.0, 0.0, 0.6, 0.0, 1.0), Site("SB", 2, 80.0, 0.0, 0.4, 0.0, 0.5)]
    res = run_screens(model, sites, Settings(loss_limit_mw=100, line_points_pct=()))
    c = res.common
    assert c.worst_mw == pytest.approx(140.0)          # 100 + 0.5 × 80
    assert c.worst_fault_bus == 1     # tie with bus 2; mean retained V 0.167 (bus 1) < 0.25 (bus 2)
    assert c.worst_sites == ["SA", "SB"]
    assert c.faults_tripping_any == 3
    assert c.faults_tripping_multiple_sites == 2
    assert c.co_trip == {"SA": {"SA": 2, "SB": 2}, "SB": {"SA": 2, "SB": 3}}
    assert [f["fault_bus"] for f in c.faults_over_limit] == [1, 2]   # 140 > 100; bus 3 trips 40
    assert c.total_site_mw == pytest.approx(140.0)


def test_common_mode_no_trips():
    model = NetworkModel(three_bus(), "three-bus")
    # rides through 0.2 s at any voltage, longer than the 0.1 s clearing time
    res = run_screens(model, [Site("S", 1, 10.0, 0.0, 0.5, 0.2, 1.0)])
    assert res.common.worst_fault_bus is None
    assert res.common.top_faults == []


def test_loss_limit_must_be_positive():
    with pytest.raises(InputError):
        Settings(loss_limit_mw=0).check()


# ------------------------------------------------------ hand estimate math --

def test_settled_df_piecewise():
    # no limits reached: x = ΔP / Σgain
    assert settled_df_pu(0.3, [(10, 1.0), (20, 1.0)]) == pytest.approx(0.01)
    # one governor has no room; another saturates part way (worked example, IEEE 14-bus)
    govs = [(20, 0.7167), (20, 0.0), (20, 0.05), (20, 0.4), (20, 0.4)]
    assert settled_df_pu(0.19, govs) == pytest.approx(0.19 / 80)
    # saturation: 0.25 = 0.05 + 60 x  ->  x = 0.003333
    assert settled_df_pu(0.25, govs) == pytest.approx(0.20 / 60)
    # not enough downward range
    assert np.isnan(settled_df_pu(5.0, govs))


def test_rocof_window():
    t = np.linspace(0, 5, 501)
    f = np.where(t < T_EVENT, 60.0, 60.0 + 0.2 * (t - T_EVENT))
    assert _rocof(t, f, 0.5) == pytest.approx(0.2, rel=1e-6)


def test_dyn_settings_checks():
    with pytest.raises(InputError, match="Constant-power"):
        DynSettings(mode="fault", load_model="power").check()
    with pytest.raises(InputError):
        DynSettings(t_end_s=2).check()
    with pytest.raises(InputError):
        DynSettings(rocof_window_s=5).check()


# ------------------------------------------------- Screen 4 (simulations) --

@pytest.fixture(scope="module")
def ieee39():
    model = load_network("ieee39")
    sites = read_sites(EXAMPLE)
    return model, sites, run_screens(model, sites)


def test_ieee39_trip_matches_hand_estimates(ieee39):
    model, sites, res = ieee39
    run_dynamic(model, sites, res, DynSettings(mode="trip", load_model="power", rocof_window_s=0.05, t_end_s=30))
    d = res.dynamic
    assert d.completed, d.message
    assert d.mw_tripped == pytest.approx(730.0)
    assert d.rocof_max_hz_s == pytest.approx(d.rocof_hand_hz_s, rel=0.05)
    assert d.f_end_hz - d.f0_hz == pytest.approx(d.df_end_hand_hz, rel=0.05)


def test_ieee39_fault_mode_runs(ieee39):
    model, sites, res = ieee39
    run_dynamic(model, sites, res)
    d = res.dynamic
    assert d.completed, d.message
    assert d.fault_bus == 16 and d.sites_tripped == ["DC-A", "DC-B", "DC-C"]
    assert d.f_max_hz > d.f0_hz                      # losing load raises frequency
    assert d.f_end_hz > d.f0_hz
    assert 0 < d.angle_spread_max_deg < 180
    assert set(d.series) >= {"t_s", "f_coi_hz", "v_max_pu", "v_bus_16_pu"}
    assert any("2 event" not in n and "1 event(s) already" in n for n in d.notes)


def test_partial_trip_fraction(ieee39):
    model, sites, res = ieee39
    # DC-C trips 90 % of 200 MW; simulate the fault at bus 24 where only DC-C trips
    j = res.dips.fault_buses.index(24)
    tripped = [res.dips.site_ids[i] for i in np.flatnonzero(res.dips.trips[:, j])]
    run_dynamic(model, sites, res, DynSettings(mode="trip", load_model="power"), fault_bus=24)
    expect = sum(s.trip_mw for s in sites if s.site_id in tripped)
    assert res.dynamic.mw_tripped == pytest.approx(expect)


def test_raw_case_power_flow_and_hand_estimates(tmp_path):
    pytest.importorskip("pypowsybl")
    p = tmp_path / "s.csv"
    p.write_text("site_id,bus,p_mw,ride_through_v_pu,power_factor\nA,9,8,0.7,0.98\nB,14,5,0.8,0.98\nC,10,6,0.75,1.0\n")
    model, sites = load_network(str(DATA / "ieee14.raw")), read_sites(p)
    res = run_screens(model, sites)
    run_dynamic(model, sites, res, DynSettings(mode="trip", load_model="power", rocof_window_s=0.05))
    d = res.dynamic
    assert d.completed, d.message
    assert d.pf_max_dv_vs_screen1_pu < 1e-3           # ANDES and pandapower start from the same point
    assert d.rocof_max_hz_s == pytest.approx(d.rocof_hand_hz_s, rel=0.06)
    assert d.f_end_hz - d.f0_hz == pytest.approx(d.df_end_hand_hz, rel=0.08)
    assert any("2 event(s) already in the case were switched off" in n for n in d.notes)


def test_screen2_agrees_with_time_domain_at_fault_instant(tmp_path):
    pytest.importorskip("pypowsybl")
    p = tmp_path / "s.csv"
    p.write_text("site_id,bus,p_mw,ride_through_v_pu,power_factor\nA,9,8,0.7,0.98\nB,14,5,0.8,0.98\nC,10,6,0.75,1.0\n")
    model, sites = load_network(str(DATA / "ieee14.raw")), read_sites(p)
    res = run_screens(model, sites, Settings(prefault="powerflow"))
    lines = [f["id"] for f in res.dips.fault_info if f["kind"] == "line" and {f["from"], f["to"]} in ({4, 5}, {2, 4})]
    assert len(lines) == 2
    for fb in [4, 5] + lines:
        run_dynamic(model, sites, res, DynSettings(mode="fault", t_end_s=5), fault_bus=fb)
        d = res.dynamic
        k = np.searchsorted(d.series["t_s"], T_EVENT, side="right")     # first point after the fault
        j = res.dips.fault_buses.index(fb)
        for i, s in enumerate(sites):
            v_td = float(d.series[f"v_bus_{int(s.bus)}_pu"][k])
            v_s2 = float(res.dips.retained[i, j])
            assert abs(v_td - v_s2) < 0.03
            assert v_s2 <= v_td + 0.005                  # the classical screen is the lower (conservative) one


def test_initialization_failure_is_reported(tmp_path):
    pytest.importorskip("pypowsybl")
    p = tmp_path / "s.csv"     # 75 MW on a 259 MW system: exciters hit limits at the start
    p.write_text("site_id,bus,p_mw,ride_through_v_pu,power_factor\nA,9,30,0.7,0.98\nB,14,20,0.8,0.98\nC,10,25,0.75,1.0\n")
    model, sites = load_network(str(DATA / "ieee14.raw")), read_sites(p)
    res = run_screens(model, sites)
    run_dynamic(model, sites, res, DynSettings(mode="trip", t_end_s=5))
    assert not res.dynamic.completed
    assert "did not initialize" in res.dynamic.message


def test_screen4_skipped_without_dynamic_data(tmp_path):
    pytest.importorskip("pypowsybl")
    p = tmp_path / "s.csv"
    p.write_text("site_id,bus,p_mw,ride_through_v_pu\nA,16,100,0.7\n")
    model, sites = load_network(str(DATA / "ieee39_v35.raw")), read_sites(p)
    res = run_screens(model, sites)
    run_dynamic(model, sites, res)
    assert res.dynamic is None and "version 35" in res.dynamic_skipped
    model = load_network(str(DATA / "ieee39.raw"))       # no .dyr next to it
    res = run_screens(model, sites)
    run_dynamic(model, sites, res)
    assert res.dynamic is None and ".dyr" in res.dynamic_skipped


def test_unknown_dyn_fault_bus(ieee39):
    model, sites, res = ieee39
    with pytest.raises(InputError, match="not one of the screened"):
        run_dynamic(model, sites, res, fault_bus=999)


def test_three_worst_events(ieee39):
    model, sites, res = ieee39
    run_dynamic(model, sites, res, DynSettings(mode="trip", load_model="power", t_end_s=6), n_events=3)
    # default: the worst fault of each distinct trip set, so every event trips a different group of sites
    assert [e.fault_bus for e in res.dynamics] == [t["worst_fault_bus"] for t in res.common.trip_sets[:3]]
    assert len({tuple(e.sites_tripped) for e in res.dynamics}) == 3
    assert res.dynamic is res.dynamics[0]
    assert all(e.completed for e in res.dynamics)
    assert set(res.dynamics[0].series["_bus_ids"]) == set(range(1, 40))
    with pytest.raises(InputError, match="between 1 and 5"):
        run_dynamic(model, sites, res, n_events=6)
    with pytest.raises(InputError, match="'set' or 'fault'"):
        run_dynamic(model, sites, res, pick="worst")


def test_pick_by_fault(ieee39):
    model, sites, res = ieee39
    run_dynamic(model, sites, res, DynSettings(mode="trip", load_model="power", t_end_s=5), n_events=2, pick="fault")
    assert [e.fault_bus for e in res.dynamics] == [f["fault_bus"] for f in res.common.top_faults[:2]]


def test_fewer_sets_than_requested(ieee39):
    model, sites, res = ieee39
    n = len(res.common.trip_sets)
    run_dynamic(model, sites, res, DynSettings(mode="trip", load_model="power", t_end_s=5), n_events=5)
    assert len(res.dynamics) == min(n, 5)
    assert any("distinct trip set" in x for x in res.notes)


RETURN_EXAMPLE = Path(__file__).parents[1] / "src" / "largeload_screen" / "data" / "ieee39_sites_return_example.csv"


def test_load_return_from_backup():
    """Demand that comes back: the settled rise follows only the demand that stays off."""
    model, sites = load_network("ieee39"), read_sites(RETURN_EXAMPLE)
    res = run_screens(model, sites, Settings(line_points_pct=()))
    run_dynamic(model, sites, res, DynSettings(mode="trip", load_model="power"), fault_bus=16)
    d = res.dynamic
    assert d.completed, d.message
    by = {s.site_id: s for s in sites}
    expect_back = sum(by[i].trip_mw * by[i].return_fraction for i in ("DC-A", "DC-B", "DC-C"))
    assert d.mw_returned == pytest.approx(expect_back) == pytest.approx(300 + 250 + 0.5 * 180)
    assert [(sid, t) for sid, t, _ in d.returns] == [("DC-A", 6.0), ("DC-B", 6.0), ("DC-C", 11.0)]
    # net loss 730 - 640 = 90 MW: settled rise from the governor droops on 90 MW
    assert d.f_end_hz - d.f0_hz == pytest.approx(d.df_end_hand_hz, rel=0.1)
    assert d.df_end_hand_hz < 0.05
    assert d.f_min_after_return_hz < d.f_end_hz        # the step return pulls the frequency down
    assert d.v_drop_on_return_pu > 0.01
    assert any("comes back from backup" in n for n in d.notes)


def test_return_columns_are_checked(tmp_path):
    p = tmp_path / "s.csv"
    head = "site_id,bus,p_mw,ride_through_v_pu,return_delay_s,return_fraction\n"
    for row, msg in (("A,16,100,0.7,0,1\n", "greater than 0"), ("A,16,100,0.7,200,1\n", "at most 120"),
                     ("A,16,100,0.7,5,1.5\n", "between 0 and 1"), ("A,16,100,0.7,,0.5\n", "needs return_delay_s")):
        p.write_text(head + row)
        with pytest.raises(InputError, match=msg):
            read_sites(p)
    p.write_text(head + "A,16,100,0.7,,\n")
    assert read_sites(p)[0].return_delay_s is None and read_sites(p)[0].return_mw == 0.0


def test_line_fault_event(ieee39):
    model, sites, res = ieee39
    lf = "16-17@50%"
    run_dynamic(model, sites, res, DynSettings(t_end_s=6), fault_bus=lf)
    d = res.dynamic
    assert d.completed, d.message
    assert d.fault_label == "line 16-17 at 50%"
    assert any("temporary bus" in n for n in d.notes)
    assert set(d.series["_bus_ids"]) == set(range(1, 40))      # the temporary bus is left out


# ------------------------------------------------- Screen 4: fault clearing --

def _ieee14_two_sites(tmp_path):
    pytest.importorskip("pypowsybl")
    p = tmp_path / "s.csv"
    p.write_text("site_id,bus,p_mw,ride_through_v_pu,power_factor\nA,9,8,0.7,0.98\nB,14,5,0.8,0.98\n")
    model, sites = load_network(str(DATA / "ieee14.raw")), read_sites(p)
    return model, sites, run_screens(model, sites)


def test_line_fault_at_temporary_bus_clears(tmp_path):
    # A fault at the middle of line 12-13 trips site B (5 MW). After clearing, the voltage at the
    # temporary bus must recover and the frequency must settle above 60 Hz, near the hand estimate.
    model, sites, res = _ieee14_two_sites(tmp_path)
    run_dynamic(model, sites, res, DynSettings(t_end_s=10), fault_bus="12-13@50%")
    d = res.dynamic
    assert d.completed, d.message
    assert d.sites_tripped == ["B"]
    assert d.f_end_hz > d.f0_hz
    assert d.f_end_hz - d.f0_hz == pytest.approx(d.df_end_hand_hz, rel=0.25)
    assert d.series["v_bus_14_pu"][-1] > 0.95 and d.v_end_max_pu > 1.0


def test_bus_fault_at_bus_without_load_clears(tmp_path):
    # Bus 13 has no generation; before 0.3.1 this simulation stopped early after clearing.
    model, sites, res = _ieee14_two_sites(tmp_path)
    run_dynamic(model, sites, res, DynSettings(t_end_s=5), fault_bus=13)
    assert res.dynamic.completed, res.dynamic.message


def test_fault_that_does_not_clear_is_reported(tmp_path, monkeypatch):
    # Without the angle reset at clearing, the 12-13 line fault settles on a false solution with the
    # temporary bus at 0 V. The check must catch it and mark the event as not completed.
    import largeload_screen.dynamics as dyn
    from largeload_screen.output import summary_text
    monkeypatch.setattr(dyn, "_restore_fault_bus_angle", lambda ss: None)
    model, sites, res = _ieee14_two_sites(tmp_path)
    run_dynamic(model, sites, res, DynSettings(t_end_s=5), fault_bus="12-13@50%")
    d = res.dynamic
    assert not d.completed
    assert "did not clear" in d.message
    text = summary_text(res)
    assert "did not clear" in text and "bus None" not in text and "settled n/a" not in text


def test_auto_picked_line_fault_missing_in_dynamic_case_is_skipped(ieee39, monkeypatch):
    # A line of the static case can be a transformer in the dynamic case (for example 23-36 in the
    # IEEE 39-bus cases). An auto-picked event on such a line is skipped with a note, not a crash.
    import largeload_screen.dynamics as dyn
    model, sites, res = ieee39
    real = dyn.simulate_load_loss

    def fake(model, sites, trip_ids, fb, *a, fault_line=None, **k):
        if fault_line is not None:
            raise InputError(f"Line {fault_line['from']}-{fault_line['to']} (circuit 1) is not in the dynamic case.")
        return real(model, sites, trip_ids, fb, *a, fault_line=fault_line, **k)

    monkeypatch.setattr(dyn, "simulate_load_loss", fake)
    run_dynamic(model, sites, res, DynSettings(t_end_s=5), n_events=3, pick="fault")
    assert [d.fault_bus for d in res.dynamics] == [16, 24]
    assert any("16-24 at 50% was not simulated" in n for n in res.notes)
    with pytest.raises(InputError, match="not in the dynamic case"):    # a fault the user chose still stops
        run_dynamic(model, sites, res, DynSettings(t_end_s=5), fault_bus="16-24@50%")


def test_plain_stop_reasons():
    from largeload_screen.dynamics import _plain_stop_reason
    assert "loss of synchronism" in _plain_stop_reason("Violated stability criteria. To turn off, set [TDS].criteria = 0.")
    assert "criteria = 0" not in _plain_stop_reason("Violated stability criteria. To turn off, set [TDS].criteria = 0.")
    assert "could not find a solution" in _plain_stop_reason("Time step reduced to zero. Convergence is not likely.")
    assert _plain_stop_reason("") == "numerical failure or instability."
