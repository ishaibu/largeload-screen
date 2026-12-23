"""PSS/E .raw / .dyr import: record parsing and power-flow agreement with PowSyBl."""

from pathlib import Path

import pytest

pytest.importorskip("pypowsybl")

from largeload_screen.errors import InputError  # noqa: E402
from largeload_screen.network import load_network  # noqa: E402
from largeload_screen.psse import (  # noqa: E402
    XDSS_POSITION, _machine_short_circuit, _tokens, compare_power_flow, load_raw, read_dyr, read_raw_machines)

DATA = Path(__file__).parent / "data"


def test_tokens_keep_quoted_fields_and_drop_comments():
    assert _tokens("  30,'1 ',  250.0, 1.4E-3 / comment, with commas") == ["30", "'1 '", "250.0", "1.4E-3"]
    assert _tokens("1 2 'BUS ONE' 3/x") == ["1", "2", "'BUS ONE'", "3"]


def test_raw_machine_records_v33():
    rev, sbase, gens = read_raw_machines(DATA / "ieee39.raw")
    assert (rev, sbase) == (33, 100.0)
    g30 = next(g for g in gens if g.bus == 30)
    assert g30.gid == "1"
    assert g30.mbase == pytest.approx(275.0)
    assert (g30.zr, g30.zx) == (pytest.approx(1.4e-3), pytest.approx(7.92e-3))
    assert g30.wmod is None          # record ends before WMOD


def test_raw_machine_records_v33_with_all_owner_fields(tmp_path):
    # A full version 33 generator record has 28 fields: I, ID, PG, QG, QT, QB, VS, IREG, MBASE,
    # ZR, ZX, RT, XT, GTAP, STAT, RMPCT, PT, PB, O1, F1, O2, F2, O3, F3, O4, F4, WMOD, WPF.
    # WMOD is the 27th field (index 26 = MBASE index 8 + 18), right after F4.
    extra = {"30": ",   2,0.0000,   3,0.0000,   4,1.0000, 2, 1.0000",    # wind/PV control mode, F4 = 1.0
             "31": ",   2,0.0000,   3,0.0000,   4,1.0000, 0, 1.0000"}    # ordinary machine, F4 = 1.0
    lines, in_gen, seen = [], False, set()
    for ln in (DATA / "ieee39.raw").read_text().splitlines():
        u = ln.upper()
        if "BEGIN GENERATOR DATA" in u:
            in_gen = True
        elif "END OF GENERATOR DATA" in u:
            in_gen = False
        elif in_gen:
            t = _tokens(ln)
            if t and t[0] in extra and t[1].strip("'").strip() == "1":
                ln += extra[t[0]]
                assert len(_tokens(ln)) == 28
                seen.add(t[0])
        lines.append(ln)
    assert seen == set(extra)
    p = tmp_path / "full_v33.raw"
    p.write_text("\n".join(lines) + "\n")
    _, _, gens = read_raw_machines(p)
    g30 = next(g for g in gens if g.bus == 30)
    g31 = next(g for g in gens if g.bus == 31)
    assert g30.wmod == 2 and g31.wmod == 0
    assert g30.mbase == pytest.approx(275.0) and g30.zx == pytest.approx(7.92e-3)
    # WMOD = 2 is an inverter-based resource: no fault current. F4 = 1.0 must not be read as WMOD.
    assert _machine_short_circuit(g30, None, (30, "1"), 0.2)[1] is False
    label, is_source, x, _ = _machine_short_circuit(g31, None, (31, "1"), 0.2)
    assert is_source is True and label == "raw ZX" and x == pytest.approx(0.29779)
    assert all(g.wmod is None for g in gens if g.bus not in (30, 31))   # unchanged records end before WMOD


def test_raw_machine_records_v35_layout():
    rev, _, gens = read_raw_machines(DATA / "ieee39_v35.raw")
    assert rev == 35
    assert len(gens) == 14
    # PowSyBl writes MBASE = 100 and the PSS/E default source impedance ZX = 1.0
    assert all(g.mbase == pytest.approx(100.0) and g.zx == pytest.approx(1.0) for g in gens)
    assert all(g.wmod == 0 for g in gens)


@pytest.mark.parametrize("name", ["ieee14.raw", "ieee39.raw", "wscc9_3wxfr.raw", "ieee39_phase_shift.raw",
                                  "ieee39_v35.raw"])
def test_power_flow_matches_powsybl(name):
    net, report, ps = load_raw(DATA / name)
    cmp = compare_power_flow(net, ps)
    assert cmp.converged
    assert cmp.max_dv_pu < 1e-4
    assert cmp.max_dangle_deg < 0.01


def test_phase_shifts_are_converted():
    net, _, _ = load_raw(DATA / "ieee39_phase_shift.raw")
    shifts = sorted(net.trafo.loc[net.trafo["shift_degree"] != 0, "shift_degree"])
    assert shifts == [8.0, 10.0]   # -8 deg on side 1 of a winding stored HV-on-side-2 becomes +8 on the HV side


def test_three_winding_transformer_becomes_star():
    net, report, _ = load_raw(DATA / "wscc9_3wxfr.raw")
    assert (net.bus["name"].astype(str).str.startswith("star ")).sum() == 1
    assert any("three-winding" in n for n in report.notes)
    assert any("zero-impedance threshold" in n for n in report.notes)   # leg 2 has Z = 0 in the file


def test_dyr_gives_xdss_and_raw_gives_mbase():
    model = load_network(str(DATA / "ieee14.raw"))      # ieee14.dyr is found next to it
    g = model.net.gen
    assert set(g["xdss_source"]) == {"dyr X''d"}
    assert model.import_report.source_data == {"dyr X''d": 5}


def test_dyr_parameter_positions_match_andes():
    andes = pytest.importorskip("andes")
    import yaml
    spec = yaml.safe_load((Path(andes.__file__).parent / "io" / "psse-dyr.yaml").read_text())
    for model, pos in XDSS_POSITION.items():
        inputs = spec[model]["inputs"]
        assert inputs[pos + 2] == "Xd2", model   # +2: BUS and ID come first


def test_dyr_values_match_andes():
    andes = pytest.importorskip("andes")
    andes.config_logger(stream_level=50)
    ss = andes.load(str(DATA / "ieee14.raw"), addfile=str(DATA / "ieee14.dyr"), setup=True,
                    no_output=True, default_config=True)
    ours = read_dyr(DATA / "ieee14.dyr")
    theirs = {}
    for model in ("GENROU",):
        m = getattr(ss, model)
        for bus, xd2 in zip(m.bus.v, m.xd2.vin):
            theirs[int(bus)] = float(xd2)
    assert theirs
    for (bus, _), (_, x) in ours.xdss.items():
        assert x == pytest.approx(theirs[bus])


def test_bad_revision_is_rejected(tmp_path):
    p = tmp_path / "bad.raw"
    p.write_text("0, 100.0, 29, 0, 0, 60.0\nx\ny\n")
    with pytest.raises(InputError, match="revision 29"):
        read_raw_machines(p)
