"""Classical (flat-start) short-circuit model of the network.

Method, common U.S. planning practice for screening:
    1. Pre-fault voltage 1.0 pu at every bus ("flat start"), no IEC c-factor.
    2. Sources are impedances to ground:
         external grid:        Z = S_base / S_sc, split by R/X
         synchronous machine:  R + jX''d, from its rating to the 100 MVA base
       Inverter-based resources (IBRs) and other converters are not sources.
       This is conservative: it gives a lower short-circuit level and deeper
       voltage dips than a model that includes their limited fault current.
    3. Lines, transformers and series impedances are series branches. Loads,
       shunts and line charging are ignored. Transformers are at nominal ratio;
       a rated voltage that differs from the bus voltage is converted to the
       bus base: z_pu = z × (S_base / S_n) × (V_rated / V_bus)².
    4. Y-bus is built as a sparse matrix and factorized once. Only the parts
       of Z-bus = Y⁻¹ that the screens need are computed:
         - Z[k, :] for each site bus k (one solve per site), and
         - the diagonal Z[f, f] for every candidate fault bus.
       This keeps memory small on large networks.

A three-phase bolted fault at bus f changes the voltage at bus k by
    ΔV_k = -Z[k, f] / Z[f, f] × V_f(pre-fault)
so with a flat start the retained voltage is |1 - Z[k, f] / Z[f, f]|.

A fault at a point m along a line i-j (series impedance z of that circuit, at a
fraction a of its length from i) is a new node splitting z into a·z and (1-a)·z.
Without rebuilding the matrix (for example Anderson, Analysis of Faulted Power
Systems, Section 3.8):
    Z[k, m] = (1 - a) Z[k, i] + a Z[k, j]
    Z[m, m] = (1 - a)² Z[i, i] + a² Z[j, j] + 2a(1 - a) Z[i, j] + a(1 - a) z
Both are exact for the classical model (line charging is ignored). The tests check
them against a network with the point added as a real bus.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from .errors import InputError

S_BASE_MVA = 100.0
UNSUPPORTED_TABLES = ("trafo3w", "xward", "ward", "dcline", "tcsc", "ssc", "vsc")
BASE_TOL = 1e-6
_BLOCK = 256


@dataclass
class ImpedanceModel:
    """Factorized Y-bus of the classical model, with helpers for Z-bus parts."""

    n: int
    pos: dict[int, int]                 # pandapower bus index -> matrix position
    isolated: list[int]
    notes: list[str]
    lines: list = field(default_factory=list)   # (line index, from bus, to bus, z of one circuit pu, parallel)
    _lu: object = field(repr=False, default=None)
    _lu_t: object = field(repr=False, default=None)
    _diag: np.ndarray | None = field(repr=False, default=None)

    def row(self, bus: int) -> np.ndarray:
        """Z[k, :] for bus k (transfer impedances from bus k to every bus), pu."""
        k = self._p(bus)
        e = np.zeros(self.n, dtype=complex)
        e[k] = 1.0
        # Row k of Y⁻¹ is column k of (Yᵀ)⁻¹.
        return self._lu_t.solve(e)

    def diag(self) -> np.ndarray:
        """Z[f, f] for every position (driving-point impedances), pu."""
        if self._diag is None:
            d = np.empty(self.n, dtype=complex)
            for start in range(0, self.n, _BLOCK):
                stop = min(start + _BLOCK, self.n)
                rhs = np.zeros((self.n, stop - start), dtype=complex)
                rhs[np.arange(start, stop), np.arange(stop - start)] = 1.0
                sol = self._lu.solve(rhs)
                d[start:stop] = sol[np.arange(start, stop), np.arange(stop - start)]
            self._diag = d
        return self._diag

    def entries(self, pairs: list[tuple[int, int]]) -> dict[tuple[int, int], complex]:
        """Z[i, j] for matrix positions (i, j), solving one column per distinct j."""
        out: dict[tuple[int, int], complex] = {}
        by_col: dict[int, list[int]] = {}
        for i, j in pairs:
            by_col.setdefault(j, []).append(i)
        cols = sorted(by_col)
        for start in range(0, len(cols), _BLOCK):
            block = cols[start:start + _BLOCK]
            rhs = np.zeros((self.n, len(block)), dtype=complex)
            rhs[block, np.arange(len(block))] = 1.0
            sol = self._lu.solve(rhs)
            for c, j in enumerate(block):
                for i in by_col[j]:
                    out[(i, j)] = complex(sol[i, c])
        return out

    def zkk(self, bus: int) -> complex:
        return complex(self.row(bus)[self._p(bus)])

    def _p(self, bus: int) -> int:
        if bus in self.isolated:
            raise InputError(f"Bus index {bus} has no path to any short-circuit source.")
        if bus not in self.pos:
            raise InputError(f"Bus index {bus} is out of service.")
        return self.pos[bus]


def build_model(net) -> ImpedanceModel:
    """Build and factorize the classical Y-bus of a pandapower network."""
    _check_supported(net)
    groups = _merge_groups(net)  # bus -> representative (closed bus-bus switches)
    live = [int(b) for b in net.bus.index[net.bus["in_service"]]]
    open_lines, open_trafos = _open_branch_switches(net)

    branches: list[tuple[int, int, complex, str]] = []
    line_info: list = []
    n_base = n_ratio = 0
    for idx, ln in net.line.iterrows():
        if not ln["in_service"] or idx in open_lines:
            continue
        f, t = int(ln["from_bus"]), int(ln["to_bus"])
        vn = float(net.bus.at[f, "vn_kv"])
        par = float(ln.get("parallel", 1) or 1)
        z_ohm = complex(ln["r_ohm_per_km"], ln["x_ohm_per_km"]) * ln["length_km"] / par
        branches.append((f, t, z_ohm * S_BASE_MVA / vn**2, f"line {idx}"))
        line_info.append((int(idx), f, t, z_ohm * par * S_BASE_MVA / vn**2, par))
    for idx, tr in net.trafo.iterrows():
        if not tr["in_service"] or idx in open_trafos:
            continue
        hv, lv = int(tr["hv_bus"]), int(tr["lv_bus"])
        zk, rk = tr["vk_percent"] / 100.0, tr["vkr_percent"] / 100.0
        if zk <= 0 or rk < 0 or rk > zk:
            raise InputError(f"Transformer {idx} has invalid vk_percent / vkr_percent.")
        par = float(tr.get("parallel", 1) or 1)
        k_v = _vfactor(tr.get("vn_lv_kv"), net.bus.at[lv, "vn_kv"])
        n_base += abs(k_v - 1.0) > BASE_TOL
        n_ratio += _off_nominal(tr, net.bus.at[hv, "vn_kv"], net.bus.at[lv, "vn_kv"])
        z = complex(rk, math.sqrt(zk**2 - rk**2)) * (S_BASE_MVA / tr["sn_mva"]) * k_v / par
        branches.append((hv, lv, z, f"transformer {idx}"))
    if "impedance" in net and len(net.impedance):
        for idx, im in net.impedance.iterrows():
            if not im["in_service"]:
                continue
            z = complex(im["rft_pu"], im["xft_pu"]) * S_BASE_MVA / im["sn_mva"]
            branches.append((int(im["from_bus"]), int(im["to_bus"]), z, f"impedance {idx}"))

    shunts: list[tuple[int, complex, str]] = []
    for idx, eg in net.ext_grid.iterrows():
        if not eg["in_service"]:
            continue
        s_sc, rx = float(eg["s_sc_max_mva"]), float(eg["rx_max"])
        z_mag = S_BASE_MVA / s_sc
        x = z_mag / math.sqrt(1 + rx**2)
        shunts.append((int(eg["bus"]), complex(rx * x, x), f"external grid {idx}"))
    n_gen_base = 0
    for table in ("gen", "sgen"):
        df = net[table]
        if not len(df):
            continue
        for idx, g in df.iterrows():
            if not g["in_service"] or not bool(g.get("fault_source", table == "gen")):
                continue
            b = int(g["bus"])
            xdss, sn = g.get("xdss_pu", np.nan), g.get("sn_mva", np.nan)
            if not _pos(xdss) or not _pos(sn):
                raise InputError(f"{table} {idx} ({g.get('name')}) is a short-circuit source but has no "
                                 "xdss_pu / sn_mva. Supply them with --gen-data.")
            vn = float(net.bus.at[b, "vn_kv"])
            rdss = g.get("rdss_ohm", 0.0)
            r_pu = rdss * S_BASE_MVA / vn**2 if _nonneg(rdss) else 0.0
            k_v = _vfactor(g.get("vn_kv"), vn)
            n_gen_base += abs(k_v - 1.0) > BASE_TOL
            shunts.append((b, complex(r_pu, xdss * S_BASE_MVA / sn * k_v), f"{table} {idx}"))
    if not shunts:
        raise InputError("The network has no in-service short-circuit source (external grid or synchronous machine).")

    # Connectivity to a source, on representative buses.
    rep_live = {groups.get(b, b) for b in live}
    adj: dict[int, set[int]] = {r: set() for r in rep_live}
    for f, t, _, _ in branches:
        rf, rt = groups.get(f, f), groups.get(t, t)
        if rf in adj and rt in adj and rf != rt:
            adj[rf].add(rt)
            adj[rt].add(rf)
    seen = {groups.get(b, b) for b, _, _ in shunts if groups.get(b, b) in adj}
    stack = list(seen)
    while stack:
        r = stack.pop()
        for q in adj[r]:
            if q not in seen:
                seen.add(q)
                stack.append(q)
    reps = sorted(seen)
    rpos = {r: i for i, r in enumerate(reps)}
    pos = {b: rpos[groups.get(b, b)] for b in live if groups.get(b, b) in rpos}
    isolated = [b for b in live if b not in pos]
    n = len(reps)

    rows, cols, vals = [], [], []

    def add(i, j, v):
        rows.append(i)
        cols.append(j)
        vals.append(v)

    for f, t, z, label in branches:
        if f not in pos or t not in pos:
            continue
        i, j = pos[f], pos[t]
        if i == j:
            continue
        if abs(z) == 0:
            raise InputError(f"{label} has zero impedance; join the buses with a closed switch instead.")
        y = 1.0 / z
        add(i, i, y)
        add(j, j, y)
        add(i, j, -y)
        add(j, i, -y)
    for b, z, label in shunts:
        if b in pos:
            add(pos[b], pos[b], 1.0 / z)
    y_bus = sp.csc_matrix((vals, (rows, cols)), shape=(n, n), dtype=complex)
    try:
        lu = spla.splu(y_bus)
        lu_t = spla.splu(sp.csc_matrix(y_bus.T))
    except RuntimeError:
        raise InputError("The network matrix is singular; part of the network may be isolated from every source.") from None

    notes = ["Classical flat-start short-circuit model: 1.0 pu pre-fault voltage, no IEC c-factor; loads, "
             "shunts and line charging ignored; transformers at nominal ratio; inverter-based resources "
             "contribute no fault current (conservative)."]
    if n_base or n_gen_base:
        notes.append(f"{n_base + n_gen_base} element(s) have a rated voltage different from the bus voltage; "
                     "their impedances were converted to the bus base.")
    if n_ratio:
        notes.append(f"{n_ratio} transformer(s) are off nominal ratio (tap or rated ratio); the classical model "
                     "uses nominal ratio, which can change results by a few percent near those transformers.")
    if isolated:
        notes.append(f"{len(isolated)} bus(es) have no path to any source and are left out.")
    merged = sum(1 for b in live if groups.get(b, b) != b)
    if merged:
        notes.append(f"{merged} bus(es) joined to a neighbor by a closed bus-tie switch are treated as one node.")
    lines = [li for li in line_info if li[1] in pos and li[2] in pos and pos[li[1]] != pos[li[2]] and abs(li[3]) > 0]
    return ImpedanceModel(n=n, pos=pos, isolated=isolated, notes=notes, lines=lines, _lu=lu, _lu_t=lu_t)


def _merge_groups(net) -> dict[int, int]:
    """Union-find over closed bus-bus switches. Returns bus -> representative bus."""
    parent: dict[int, int] = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    if "switch" in net and len(net.switch):
        for _, sw in net.switch.iterrows():
            if sw["et"] == "b" and bool(sw["closed"]):
                a, b = find(int(sw["bus"])), find(int(sw["element"]))
                if a != b:
                    parent[max(a, b)] = min(a, b)
    return {b: find(b) for b in list(parent)}


def _open_branch_switches(net):
    open_lines, open_trafos = set(), set()
    if "switch" in net and len(net.switch):
        for _, sw in net.switch.iterrows():
            if not bool(sw["closed"]):
                if sw["et"] == "l":
                    open_lines.add(int(sw["element"]))
                elif sw["et"] == "t":
                    open_trafos.add(int(sw["element"]))
    return open_lines, open_trafos


def _check_supported(net):
    for table in UNSUPPORTED_TABLES:
        if table in net and len(net[table]) and "in_service" in net[table] and bool(net[table]["in_service"].any()):
            raise InputError(f"The network contains in-service '{table}' elements, which the classical "
                             "short-circuit model does not support yet.")


def _vfactor(v_rated, v_bus) -> float:
    if not _pos(v_rated) or not _pos(v_bus):
        return 1.0
    return (float(v_rated) / float(v_bus)) ** 2


def _off_nominal(tr, vn_hv_bus, vn_lv_bus) -> bool:
    hv, lv = tr.get("vn_hv_kv"), tr.get("vn_lv_kv")
    if _pos(hv) and _pos(lv) and _pos(vn_hv_bus) and _pos(vn_lv_bus):
        if abs((float(hv) / float(lv)) / (float(vn_hv_bus) / float(vn_lv_bus)) - 1.0) > 1e-4:
            return True
    p, n0, st = tr.get("tap_pos"), tr.get("tap_neutral"), tr.get("tap_step_percent")
    try:
        if all(v is not None and math.isfinite(float(v)) for v in (p, n0, st)):
            return abs((float(p) - float(n0)) * float(st)) > 1e-2
    except (TypeError, ValueError):
        pass
    return False


def _pos(v) -> bool:
    try:
        return v is not None and math.isfinite(float(v)) and float(v) > 0
    except (TypeError, ValueError):
        return False


def _nonneg(v) -> bool:
    try:
        return v is not None and math.isfinite(float(v)) and float(v) >= 0
    except (TypeError, ValueError):
        return False
