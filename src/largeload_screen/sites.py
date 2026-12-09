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
    return_delay_s     optional  seconds after the trip until the tripped demand comes back
                                 (transfer back from UPS or backup); blank = it does not come back
    return_fraction    optional  share of the tripped MW that comes back, 0 to 1, default 1.0
    solar_mw           optional  onsite solar output behind the site's meter at the studied hour, MW, default 0
    bess_mw            optional  onsite battery (BESS) output at the studied hour, MW: positive when
                                 discharging, negative when charging; default 0
    bess_rating_mw     optional  onsite BESS power rating, MW; default |bess_mw|
    bess_droop_pct     optional  droop of the onsite BESS's frequency response, % (blank = no response)
    onsite_on_trip     optional  what the onsite solar and BESS do when the site trips:
                                 disconnects (default: they go off with the tripping share of the site)
                                 or stays (they keep running, so the grid loses the full tripped load)
    name               optional  description

p_mw is the site's own demand (load). Its power factor applies to that load;
onsite solar and BESS run at unity power factor. The grid serves the net demand
p_mw - solar_mw - bess_mw, which must be greater than 0 (the tool screens sites
that import power). When the site trips, the grid loses
    trip_fraction x net demand   (onsite_on_trip = disconnects)
    trip_fraction x p_mw         (onsite_on_trip = stays)

The ride-through threshold is the site's own value (from the owner, the
equipment data, or the transmission owner's requirement). The tool ships no
"official" threshold.

Full ride-through curves (optional, a second CSV given with --ride-through):

    site_id, v_pu, t_s     one row per point: the site rides through a dip down to
                           v_pu (or less deep) that lasts no longer than t_s

For a retained voltage V below the site's ride_through_v_pu, the time the site can
ride through is the largest t_s among its points with v_pu <= V (a step curve, read
conservatively: no interpolation between points); below its lowest point it is 0.
At or above ride_through_v_pu the site rides through indefinitely. A site with curve
points ignores ride_through_t_s. Without curve points the site's curve is the single
step (0, ride_through_t_s).
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from pathlib import Path

from .errors import InputError

REQUIRED = ("site_id", "bus", "p_mw", "ride_through_v_pu")
OPTIONAL = ("power_factor", "pf_type", "ride_through_t_s", "trip_fraction", "return_delay_s", "return_fraction",
            "solar_mw", "bess_mw", "bess_rating_mw", "bess_droop_pct", "onsite_on_trip", "name")
ONSITE_MODES = ("disconnects", "stays")
CURVE_COLUMNS = ("site_id", "v_pu", "t_s")

TEMPLATE = """site_id,bus,p_mw,power_factor,pf_type,ride_through_v_pu,ride_through_t_s,trip_fraction,return_delay_s,return_fraction,solar_mw,bess_mw,bess_rating_mw,bess_droop_pct,onsite_on_trip,name
DC-A,16,300,0.98,lagging,0.70,0.0,1.0,,,,,,,,Example data center A (ILLUSTRATIVE values)
DC-B,21,250,0.98,lagging,0.70,0.0,0.8,,,40,0,100,5,stays,Example data center B with onsite solar and a BESS (ILLUSTRATIVE values)
"""

CURVE_TEMPLATE = """site_id,v_pu,t_s
DC-A,0.0,0.0
DC-A,0.4,0.02
DC-A,0.55,0.2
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
    curve: tuple = ()                    # ((v_pu, t_s), ...) sorted by v_pu; empty = single step
    return_delay_s: float | None = None  # None: tripped demand does not come back
    return_fraction: float = 1.0
    solar_mw: float = 0.0                # onsite solar output (behind the meter)
    bess_mw: float = 0.0                 # onsite BESS output: + discharging, - charging
    bess_rating_mw: float = 0.0          # onsite BESS power rating
    bess_droop_pct: float | None = None  # None: the onsite BESS gives no frequency response
    onsite_on_trip: str = "disconnects"  # or "stays"

    @property
    def onsite_mw(self) -> float:
        """Onsite generation output (solar + BESS) at the studied hour."""
        return self.solar_mw + self.bess_mw

    @property
    def net_mw(self) -> float:
        """Demand the grid serves: the site's load minus its onsite generation."""
        return self.p_mw - self.onsite_mw

    @property
    def has_onsite(self) -> bool:
        return self.solar_mw != 0 or self.bess_mw != 0 or self.bess_rating_mw > 0

    @property
    def bess_responds(self) -> bool:
        return self.bess_droop_pct is not None and self.bess_rating_mw > 0

    @property
    def trip_mw(self) -> float:
        """MW the grid loses when the site trips."""
        base = self.net_mw if self.onsite_on_trip == "disconnects" else self.p_mw
        return base * self.trip_fraction

    @property
    def trip_mvar(self) -> float:
        return self.q_mvar * self.trip_fraction

    @property
    def return_mw(self) -> float:
        return self.trip_mw * self.return_fraction if self.return_delay_s is not None else 0.0

    def allowed_time(self, v_pu: float) -> float:
        """Longest dip (s) at retained voltage v_pu that the site rides through."""
        if v_pu >= self.ride_through_v_pu:
            return math.inf
        if not self.curve:
            return self.ride_through_t_s
        ok = [t for v, t in self.curve if v <= v_pu + 1e-12]
        return max(ok) if ok else 0.0

    def trips(self, v_pu: float, duration_s: float) -> bool:
        return v_pu < self.ride_through_v_pu and duration_s > self.allowed_time(v_pu)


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
    delay = None
    if row.get("return_delay_s"):
        delay = _num(row["return_delay_s"], where, "return_delay_s")
        if not 0 < delay <= 120:
            raise InputError(f"{where}: return_delay_s must be greater than 0 and at most 120 s "
                             "(leave it blank if the demand does not come back).")
    rfrac = _num(row.get("return_fraction") or "1.0", where, "return_fraction")
    if not 0 <= rfrac <= 1:
        raise InputError(f"{where}: return_fraction must be between 0 and 1.")
    if row.get("return_fraction") and delay is None:
        raise InputError(f"{where}: return_fraction needs return_delay_s.")
    solar = _num(row.get("solar_mw") or "0", where, "solar_mw")
    if solar < 0:
        raise InputError(f"{where}: solar_mw cannot be negative.")
    bess = _num(row.get("bess_mw") or "0", where, "bess_mw")
    rating = _num(row.get("bess_rating_mw") or str(abs(bess)), where, "bess_rating_mw")
    if rating < abs(bess) - 1e-9:
        raise InputError(f"{where}: bess_rating_mw must be at least the size of bess_mw ({abs(bess):g} MW).")
    droop = None
    if row.get("bess_droop_pct"):
        droop = _num(row["bess_droop_pct"], where, "bess_droop_pct")
        if not 0.5 <= droop <= 20:
            raise InputError(f"{where}: bess_droop_pct must be between 0.5 and 20 (%), or blank for no response.")
        if rating <= 0:
            raise InputError(f"{where}: bess_droop_pct needs a BESS (bess_rating_mw or bess_mw).")
    mode = (row.get("onsite_on_trip") or "disconnects").lower()
    if mode not in ONSITE_MODES:
        raise InputError(f"{where}: onsite_on_trip must be 'disconnects' or 'stays'.")
    if p - solar - bess <= 1e-9:
        raise InputError(f"{where}: the onsite solar and BESS output ({solar + bess:g} MW) must be smaller than "
                         f"p_mw ({p:g} MW): the tool screens sites that draw power from the grid.")
    return Site(sid, row["bus"], p, q, v, t, frac, row.get("name", ""), (), delay, rfrac,
                solar, bess, rating, droop, mode)


def read_curves(path: str | Path, sites: list[Site]) -> list[Site]:
    """Attach ride-through curve points (site_id, v_pu, t_s) to the sites."""
    import dataclasses

    p = Path(path)
    if not p.exists():
        raise InputError(f"Ride-through curve file not found: {p}")
    with p.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            raise InputError(f"{p.name} is empty.")
        cols = {c.strip().lower() for c in reader.fieldnames if c}
        missing = [c for c in CURVE_COLUMNS if c not in cols]
        if missing:
            raise InputError(f"{p.name} is missing column(s): {', '.join(missing)}. Columns: site_id, v_pu, t_s.")
        unknown = sorted(cols - set(CURVE_COLUMNS))
        if unknown:
            raise InputError(f"{p.name} has unknown column(s): {', '.join(unknown)}.")
        by_id = {s.site_id: s for s in sites}
        points: dict[str, list] = {}
        for n, raw in enumerate(reader, start=2):
            row = {k.strip().lower(): (v or "").strip() for k, v in raw.items() if k}
            if not any(row.values()):
                continue
            where = f"{p.name} line {n}"
            sid = row["site_id"]
            if sid not in by_id:
                raise InputError(f"{where}: site_id '{sid}' is not in the sites file.")
            v = _num(row["v_pu"], where, "v_pu")
            t = _num(row["t_s"], where, "t_s")
            if not 0 <= v < by_id[sid].ride_through_v_pu:
                raise InputError(f"{where}: v_pu must be at least 0 and below the site's ride_through_v_pu "
                                 f"({by_id[sid].ride_through_v_pu:g}); at or above it the site rides through "
                                 "indefinitely.")
            if t < 0:
                raise InputError(f"{where}: t_s cannot be negative.")
            if any(abs(v - v0) < 1e-12 for v0, _ in points.get(sid, [])):
                raise InputError(f"{where}: site '{sid}' has two points at v_pu {v:g}.")
            points.setdefault(sid, []).append((v, t))
    if not points:
        raise InputError(f"{p.name} has no curve points.")
    out = []
    for s in sites:
        pts = sorted(points.get(s.site_id, []))
        out.append(dataclasses.replace(s, curve=tuple(pts)) if pts else s)
    return out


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


def write_curve_template(path: str | Path) -> None:
    Path(path).write_text(CURVE_TEMPLATE, encoding="utf-8")
