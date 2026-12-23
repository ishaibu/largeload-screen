"""Load a network model and prepare it for screening.

Supported inputs
    ieee39            built-in IEEE 39-bus test system with ASSUMED short-circuit data
    *.raw (+ *.dyr)   PSS/E power-flow case, versions 32, 33 and 35 (see psse.py)
    *.json            pandapower network
    *.m / *.mat       MATPOWER case

Every network gets two extra columns used by the short-circuit model:
    gen/sgen.fault_source  True if the machine is a synchronous short-circuit source.
                           pandapower convention: 'gen' = synchronous, 'sgen' = IBR.
    gen.xdss_pu, gen.sn_mva  sub-transient reactance on the machine rating.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

import numpy as np
import pandas as pd

from .errors import InputError

DEFAULT_XDSS_PU = 0.20
DEFAULT_RX = 0.05
DEFAULT_PF_RATING = 0.85  # rating assumed as max MW / 0.85 when no MVA rating is given

BUILTIN = {"ieee39": "ieee39_assumed.json"}


@dataclass
class NetworkModel:
    """A pandapower network plus where it came from and what was assumed."""

    net: object
    source: str
    notes: list[str] = field(default_factory=list)
    import_report: object = None   # psse.ImportReport for .raw files
    powsybl: object = None         # PowSyBl network for .raw files (for the readiness check)
    raw_path: str | None = None    # .raw file, for Screen 4
    dyr_path: str | None = None    # .dyr file, for Screen 4

    def bus_index(self, number) -> int:
        """pandapower index of the bus the user calls `number`."""
        m = bus_number_map(self.net)
        key = _as_number(number)
        if key not in m:
            raise InputError(f"Bus {number} is not in the network {self.source}.")
        return m[key]

    def bus_label(self, idx: int):
        """The bus number shown to the user for pandapower index `idx`."""
        names = self.net.bus["name"]
        if _names_are_numbers(names):
            return _as_number(names.at[idx])
        return int(idx)


def load_network(source: str, dyr: str | None = None, gen_data: str | None = None) -> NetworkModel:
    """Read a network from a built-in name or a file."""
    import pandapower as pp

    key = str(source).strip()
    if key.lower() in BUILTIN:
        ref = resources.files("largeload_screen") / "data" / BUILTIN[key.lower()]
        with resources.as_file(ref) as p:
            net = pp.from_json(str(p))
        model = NetworkModel(net, key.lower(), notes=[
            "Built-in IEEE 39-bus test system with ASSUMED short-circuit data (generator X''d = 0.20 pu, "
            "R/X = 0.05, rating = max MW / 0.85; slack grid 3,800 MVA). Results demonstrate the tool, "
            "not any real system.",
            "Branch 23-36 is a line in this static case (as in the public data) but a transformer in the ANDES "
            "dynamic case used by Screen 4. Screens 2 and 3 fault the middle of it; Screen 4 cannot simulate "
            "that fault and skips it with a note if it is picked."])
    else:
        path = Path(key)
        if not path.exists():
            raise InputError(f"Network file not found: {path}")
        suffix = path.suffix.lower()
        if suffix == ".raw":
            from .psse import load_raw
            dyr_path = dyr or _sibling(path, ".dyr")
            net, report, ps = load_raw(path, dyr_path)
            model = NetworkModel(net, path.name, notes=list(report.notes), import_report=report, powsybl=ps,
                                 raw_path=str(path), dyr_path=str(dyr_path) if dyr_path else None)
            if dyr_path:
                model.notes.insert(0, f"Machine data read from {Path(dyr_path).name}.")
        elif suffix == ".json":
            net = pp.from_json(str(path))
            model = NetworkModel(net, path.name)
        elif suffix in (".m", ".mat"):
            from pandapower.converter import from_mpc
            try:
                net = from_mpc(str(path), f_hz=60)
            except Exception as err:
                raise InputError(f"Could not read MATPOWER file {path.name}: {err}") from None
            model = NetworkModel(net, path.name)
        else:
            raise InputError(f"Unsupported network file type '{suffix}'. Use .raw, .json, .m or .mat.")
        if dyr and suffix != ".raw":
            raise InputError("--dyr can only be used with a PSS/E .raw network.")
    _complete_source_data(model)
    if gen_data:
        apply_gen_data(model, gen_data)
    return model


def _sibling(path: Path, suffix: str) -> str | None:
    cand = path.with_suffix(suffix)
    return str(cand) if cand.exists() else None


def _complete_source_data(model: NetworkModel) -> None:
    """Fill in short-circuit data that pandapower and MATPOWER files often lack."""
    net = model.net
    for table, default_src in (("gen", True), ("sgen", False)):
        df = net[table]
        if "fault_source" not in df.columns:
            df["fault_source"] = default_src
        col = df["fault_source"]
        df["fault_source"] = [default_src if pd.isna(v) else bool(v) for v in col]
    g = net.gen
    for col in ("xdss_pu", "sn_mva", "rdss_ohm"):
        if col not in g.columns:
            g[col] = np.nan
    n_x = n_s = 0
    for idx in g.index:
        if not g.at[idx, "fault_source"]:
            continue
        if not _pos(g.at[idx, "sn_mva"]):
            base = max(abs(_num(g.at[idx, "max_p_mw"]) if "max_p_mw" in g else 0.0), abs(_num(g.at[idx, "p_mw"])), 1.0)
            g.at[idx, "sn_mva"] = base / DEFAULT_PF_RATING
            n_s += 1
        if not _pos(g.at[idx, "xdss_pu"]):
            g.at[idx, "xdss_pu"] = DEFAULT_XDSS_PU
            vn = float(net.bus.at[g.at[idx, "bus"], "vn_kv"])
            g.at[idx, "rdss_ohm"] = DEFAULT_RX * DEFAULT_XDSS_PU * vn**2 / g.at[idx, "sn_mva"]
            n_x += 1
        if not (isinstance(g.at[idx, "rdss_ohm"], (int, float)) and math.isfinite(g.at[idx, "rdss_ohm"])):
            g.at[idx, "rdss_ohm"] = 0.0
    if n_x:
        model.notes.append(f"{n_x} generator(s) had no X''d: ASSUMED {DEFAULT_XDSS_PU} pu on the machine rating, "
                           f"R/X = {DEFAULT_RX}. Supply real values with --gen-data.")
    if n_s:
        model.notes.append(f"{n_s} generator(s) had no MVA rating: ASSUMED max MW / {DEFAULT_PF_RATING}.")
    if len(net.ext_grid):
        eg = net.ext_grid
        for col in ("s_sc_max_mva", "rx_max"):
            if col not in eg.columns:
                eg[col] = np.nan
        missing = [i for i in eg.index if eg.at[i, "in_service"] and not _pos(eg.at[i, "s_sc_max_mva"])]
        if missing:
            raise InputError(
                "The network's external grid has no short-circuit capacity (s_sc_max_mva). Add it to the "
                "network file; it is the strength of the system behind the slack bus.")
        eg["rx_max"] = eg["rx_max"].fillna(0.1)


def apply_gen_data(model: NetworkModel, path: str) -> None:
    """Override machine short-circuit data from a CSV file.

    Columns: bus (required), id (optional, machine ID), xdss_pu, sn_mva,
    r_over_x (optional), fault_source (optional: yes/no). Blank cells keep the
    present value.
    """
    p = Path(path)
    if not p.exists():
        raise InputError(f"Generator data file not found: {p}")
    with p.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    if not rows or "bus" not in {k.strip().lower() for k in rows[0]}:
        raise InputError(f"{p.name}: needs a 'bus' column.")
    net = model.net
    changed = 0
    for n, row in enumerate(rows, start=2):
        row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
        bus = model.bus_index(row["bus"])
        mid = row.get("id", "")
        for table in ("gen", "sgen"):
            df = net[table]
            hit = df.index[df["bus"] == bus]
            if mid:
                hit = [i for i in hit if str(df.at[i, "name"]).rstrip().endswith(f"-G{mid}") or
                       str(df.at[i, "name"]).strip() == mid]
            for i in hit:
                if row.get("fault_source"):
                    val = row["fault_source"].lower()
                    if val not in ("yes", "no", "true", "false", "1", "0"):
                        raise InputError(f"{p.name} line {n}: fault_source must be yes or no.")
                    df.at[i, "fault_source"] = val in ("yes", "true", "1")
                for col in ("xdss_pu", "sn_mva"):
                    if row.get(col):
                        v = _float(row[col], f"{p.name} line {n} {col}")
                        if v <= 0:
                            raise InputError(f"{p.name} line {n}: {col} must be positive.")
                        df.at[i, col] = v
                if row.get("r_over_x") and table == "gen":
                    rx = _float(row["r_over_x"], f"{p.name} line {n} r_over_x")
                    vn = float(net.bus.at[bus, "vn_kv"])
                    df.at[i, "rdss_ohm"] = rx * df.at[i, "xdss_pu"] * vn**2 / df.at[i, "sn_mva"]
                if "xdss_source" in df.columns or table == "gen":
                    df.at[i, "xdss_source"] = "gen-data file"
                changed += 1
        if not any(net[t]["bus"].eq(bus).any() for t in ("gen", "sgen")):
            raise InputError(f"{p.name} line {n}: no generator at bus {row['bus']}.")
    model.notes.append(f"Machine data for {changed} generator(s) taken from {p.name}.")


def bus_number_map(net) -> dict:
    names = net.bus["name"]
    if _names_are_numbers(names):
        return {_as_number(v): i for i, v in names.items()}
    return {int(i): int(i) for i in net.bus.index}


def _names_are_numbers(names: pd.Series) -> bool:
    vals = [_as_number(v) for v in names]
    return all(isinstance(v, int) for v in vals) and len(set(vals)) == len(vals)


def _as_number(v):
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, (float, np.floating)) and math.isfinite(v) and float(v).is_integer():
        return int(v)
    if isinstance(v, str):
        s = v.strip()
        try:
            f = float(s)
            if f.is_integer():
                return int(f)
        except ValueError:
            pass
        return s
    return v


def _pos(v) -> bool:
    try:
        return v is not None and math.isfinite(float(v)) and float(v) > 0
    except (TypeError, ValueError):
        return False


def _num(v) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _float(s: str, where: str) -> float:
    try:
        return float(s)
    except ValueError:
        raise InputError(f"{where}: '{s}' is not a number.") from None
