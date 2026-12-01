"""Large-load sites to screen, read from a CSV file.

One row per site. Columns (names are case-insensitive):

    site_id            required  short unique name, e.g. DC-A
    bus                required  bus number at the point of interconnection (POI)
    p_mw               required  site demand, MW (> 0)
    power_factor       optional  0 < pf <= 1, default 1.0
    pf_type            optional  lagging (absorbs vars, default) or leading
    ride_through_v_pu  required  the site rides through dips at or above this voltage (pu)
    ride_through_t_s   optional  ...and dips below it that last no longer than this (s), default 0
    trip_fraction      optional  share of the site's MW lost when it trips, 0 to 1, default 1.0
    name               optional  description

The ride-through threshold is the site's own value (from the owner, the
equipment data, or the transmission owner's requirement). The tool ships no
"official" threshold.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from pathlib import Path

from .errors import InputError

REQUIRED = ("site_id", "bus", "p_mw", "ride_through_v_pu")
OPTIONAL = ("power_factor", "pf_type", "ride_through_t_s", "trip_fraction", "name")

TEMPLATE = """site_id,bus,p_mw,power_factor,pf_type,ride_through_v_pu,ride_through_t_s,trip_fraction,name
DC-A,16,300,0.98,lagging,0.70,0.0,1.0,Example data center A (ILLUSTRATIVE values)
DC-B,21,250,0.98,lagging,0.70,0.0,0.8,Example data center B (ILLUSTRATIVE values)
"""


@dataclass(frozen=True)
class Site:
    site_id: str
    bus: object          # bus number as the user wrote it
    p_mw: float
    q_mvar: float
    ride_through_v_pu: float
    ride_through_t_s: float
    trip_fraction: float
    name: str = ""

    @property
    def trip_mw(self) -> float:
        return self.p_mw * self.trip_fraction

    @property
    def trip_mvar(self) -> float:
        return self.q_mvar * self.trip_fraction


def read_sites(path: str | Path) -> list[Site]:
    p = Path(path)
    if not p.exists():
        raise InputError(f"Sites file not found: {p}")
    with p.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise InputError(f"{p.name} is empty.")
        cols = {c.strip().lower() for c in reader.fieldnames if c}
        missing = [c for c in REQUIRED if c not in cols]
        if missing:
            raise InputError(f"{p.name} is missing column(s): {', '.join(missing)}. "
                             "Run 'largeload-screen template' for an example.")
        unknown = sorted(cols - set(REQUIRED) - set(OPTIONAL))
        if unknown:
            raise InputError(f"{p.name} has unknown column(s): {', '.join(unknown)}.")
        sites, ids = [], set()
        for n, raw in enumerate(reader, start=2):
            row = {k.strip().lower(): (v or "").strip() for k, v in raw.items() if k}
            if not any(row.values()):
                continue
            sites.append(_parse_row(row, n, p.name))
            if sites[-1].site_id in ids:
                raise InputError(f"{p.name} line {n}: site_id '{sites[-1].site_id}' is used twice.")
            ids.add(sites[-1].site_id)
    if not sites:
        raise InputError(f"{p.name} has no sites.")
    return sites


def _parse_row(row: dict, n: int, fname: str) -> Site:
    where = f"{fname} line {n}"
    sid = row["site_id"]
    if not sid:
        raise InputError(f"{where}: site_id is blank.")
    if not row["bus"]:
        raise InputError(f"{where}: bus is blank.")
    p = _num(row["p_mw"], where, "p_mw")
    if p <= 0:
        raise InputError(f"{where}: p_mw must be greater than 0.")
    pf = _num(row.get("power_factor") or "1.0", where, "power_factor")
    if not 0 < pf <= 1:
        raise InputError(f"{where}: power_factor must be greater than 0 and at most 1.")
    kind = (row.get("pf_type") or "lagging").lower()
    if kind not in ("lagging", "leading"):
        raise InputError(f"{where}: pf_type must be 'lagging' or 'leading'.")
    q = p * math.tan(math.acos(pf)) * (1 if kind == "lagging" else -1)
    v = _num(row["ride_through_v_pu"], where, "ride_through_v_pu")
    if not 0 < v < 1:
        raise InputError(f"{where}: ride_through_v_pu must be between 0 and 1 (per unit).")
    t = _num(row.get("ride_through_t_s") or "0", where, "ride_through_t_s")
    if t < 0:
        raise InputError(f"{where}: ride_through_t_s cannot be negative.")
    frac = _num(row.get("trip_fraction") or "1.0", where, "trip_fraction")
    if not 0 <= frac <= 1:
        raise InputError(f"{where}: trip_fraction must be between 0 and 1.")
    return Site(sid, row["bus"], p, q, v, t, frac, row.get("name", ""))


def _num(s: str, where: str, col: str) -> float:
    try:
        v = float(s)
    except ValueError:
        raise InputError(f"{where}: {col} '{s}' is not a number.") from None
    if not math.isfinite(v):
        raise InputError(f"{where}: {col} must be a finite number.")
    return v


def write_template(path: str | Path) -> None:
    Path(path).write_text(TEMPLATE, encoding="utf-8")
