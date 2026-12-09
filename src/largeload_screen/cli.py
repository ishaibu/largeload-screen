"""Command line: largeload-screen run | check | template | example."""

from __future__ import annotations

import argparse
import shutil
import sys
from importlib import resources
from pathlib import Path

from . import __version__
from .errors import InputError

EXAMPLES = ("ieee39_sites_example.csv", "ieee39_curves_example.csv", "ieee39_sites_return_example.csv",
            "ieee39_sites_onsite_example.csv")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0
    try:
        return args.func(args)
    except InputError as err:
        print(f"Error: {err}", file=sys.stderr)
        return 2


def _run(args) -> int:
    from .network import load_network
    from .output import summary_text, write_csvs, write_json
    from .screens import Settings, run_screens
    from .sites import read_sites

    model = load_network(args.network, dyr=args.dyr, gen_data=args.gen_data)
    sites = read_sites(args.sites)
    if args.ride_through:
        from .sites import read_curves
        sites = read_curves(args.ride_through, sites)
    from .dynamics import DynSettings
    from .screens import run_dynamic

    settings = Settings(clearing_time_s=args.clearing_time, dv_watch_pct=args.dv_watch, dv_flag_pct=args.dv_flag,
                        fault_min_kv=args.fault_min_kv, prefault=args.prefault, loss_limit_mw=args.loss_limit,
                        line_points_pct=_line_points(args.line_faults))
    dyn = DynSettings(mode=args.dyn_mode, t_end_s=args.dyn_time, rocof_window_s=args.rocof_window,
                      load_model=args.dyn_load, bess=tuple(_bess(x) for x in (args.bess or [])),
                      bess_droop_pct=args.bess_droop, bess_deadband_hz=args.bess_deadband,
                      bess_compare=not args.no_bess_compare)
    if args.open and not args.dashboard:
        raise InputError("--open opens the dashboard: add --dashboard FILE.html.")
    if args.dynamic == "auto":
        dyn.check()          # report bad Screen 4 options before the slower screens run
        if not 1 <= args.dyn_events <= 5:
            raise InputError("--dyn-events must be between 1 and 5.")
    print(f"LargeLoad-Screen {__version__} - network: {model.source}, {len(sites)} site(s)")
    result = run_screens(model, sites, settings)
    if args.dynamic == "auto":
        print("Running Screen 4 (time-domain simulations)...")
        run_dynamic(model, sites, result, dyn, fault_bus=args.dyn_fault_bus, n_events=args.dyn_events,
                    pick=args.dyn_pick)
    else:
        result.dynamic_skipped = "Switched off (--dynamic off)."
    print(summary_text(result))
    if args.out:
        out = Path(args.out)
        if out.suffix.lower() != ".json":
            raise InputError("--out must end in .json")
        write_json(result, out, model.source)
        print(f"\nResults written to {out}")
    if args.dashboard:
        from .dashboard import write_dashboard
        path = write_dashboard(model, sites, result, args.dashboard)
        print(f"Dashboard written to {path}")
        if args.open:
            import webbrowser
            webbrowser.open(Path(path).resolve().as_uri())
    if args.csv_dir:
        files = write_csvs(result, args.csv_dir)
        print(f"CSV files written to {Path(args.csv_dir)} ({len(files)} files)")
    print("\nNotes:")
    dyn_notes = []
    for ev in result.dynamics:
        dyn_notes += [n for n in ev.notes if n not in dyn_notes]
    for n in result.notes + dyn_notes:
        print(f"  - {n}")
    return 0


def _bess(text: str) -> tuple:
    """'16:200' -> (16, 200.0): a grid BESS at bus 16 rated 200 MW."""
    bus, sep, mw = str(text).partition(":")
    try:
        if not sep or not bus.strip():
            raise ValueError
        rating = float(mw)
    except ValueError:
        raise InputError(f"--bess {text}: use BUS:MW, for example --bess 16:200.") from None
    bus = bus.strip()
    return (int(bus) if bus.isdigit() else bus, rating)


def _line_points(text: str) -> tuple:
    t = (text or "").strip().lower()
    if t in ("none", "off", "0", ""):
        return ()
    try:
        pts = tuple(float(x) for x in t.replace("%", "").split(","))
    except ValueError:
        raise InputError("--line-faults takes percentages such as 50 or 25,50,75, or 'none'.") from None
    return pts


def _check(args) -> int:
    from .network import load_network
    from .zbus import build_model

    model = load_network(args.network, dyr=args.dyr, gen_data=args.gen_data)
    net = model.net
    print(f"Network: {model.source}")
    rep = model.import_report
    if rep is not None:
        print(f"PSS/E revision: {rep.revision}")
        for k, v in rep.counts.items():
            print(f"  {k}: {v}")
        if rep.source_data:
            print("Short-circuit data of machines:")
            for k, v in rep.source_data.items():
                print(f"  {k}: {v}")
    else:
        print(f"  buses: {len(net.bus)}, lines: {len(net.line)}, transformers: {len(net.trafo)}, "
              f"generators: {len(net.gen) + len(net.sgen)}, loads: {len(net.load)}")
    zm = build_model(net)
    print(f"Short-circuit model: {zm.n} node(s), {len(zm.isolated)} isolated bus(es).")
    ok = True
    if model.powsybl is not None:
        from .psse import compare_power_flow
        cmp = compare_power_flow(net, model.powsybl)
        if not cmp.converged:
            print(f"Power-flow comparison: NOT AVAILABLE - {cmp.message}")
            ok = False
        else:
            good = cmp.max_dv_pu <= args.tolerance
            ok = good
            print(f"Power-flow comparison with PowSyBl ({cmp.n_buses} buses): largest voltage difference "
                  f"{cmp.max_dv_pu:.5f} pu at bus {cmp.worst_bus}, largest angle difference "
                  f"{cmp.max_dangle_deg:.3f} deg -> {'PASS' if good else 'CHECK'} (tolerance {args.tolerance} pu)")
    print("Notes:")
    for n in model.notes + zm.notes:
        print(f"  - {n}")
    return 0 if ok else 1


def _template(args) -> int:
    from .sites import write_template

    from .sites import write_curve_template

    path = Path(args.file)
    targets = [path] + ([Path(args.curves)] if args.curves else [])
    for t in targets:
        if t.exists() and not args.force:
            raise InputError(f"{t} already exists (use --force to overwrite).")
    write_template(path)
    print(f"Wrote {path}.")
    if args.curves:
        write_curve_template(args.curves)
        print(f"Wrote {args.curves} (ride-through curve points for DC-A).")
        print(f"Edit them, then run: largeload-screen run ieee39 --sites {path} --ride-through {args.curves}")
    else:
        print(f"Edit it, then run: largeload-screen run ieee39 --sites {path}")
    return 0


def _example(args) -> int:
    folder = Path(args.folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name in EXAMPLES:
        ref = resources.files("largeload_screen") / "data" / name
        with resources.as_file(ref) as src:
            shutil.copyfile(src, folder / name)
    print(f"Copied {len(EXAMPLES)} example file(s) to {folder}. Try:")
    print(f"  largeload-screen run ieee39 --sites {folder / EXAMPLES[0]} --out results.json")
    return 0


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="largeload-screen",
                                description="Interconnection screening for large loads such as data centers.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd")

    def net_args(sp):
        sp.add_argument("network", help="ieee39, or a network file: .raw (PSS/E), .json (pandapower), .m/.mat (MATPOWER)")
        sp.add_argument("--dyr", help="PSS/E .dyr file (default: same name as the .raw, if present)")
        sp.add_argument("--gen-data", help="CSV of machine short-circuit data (bus, id, xdss_pu, sn_mva, ...)")

    r = sub.add_parser("run", help="run Screens 1 to 4")
    net_args(r)
    r.add_argument("--sites", required=True, help="sites CSV file")
    r.add_argument("--ride-through", metavar="CURVES.csv",
                   help="optional CSV of ride-through curve points (site_id, v_pu, t_s)")
    r.add_argument("--clearing-time", type=float, default=0.10, metavar="S",
                   help="assumed fault clearing time, seconds (default 0.10)")
    r.add_argument("--dv-watch", type=float, default=3.0, metavar="PCT",
                   help="post-trip voltage change for 'watch', percent (default 3, a common screening value; use your own criteria)")
    r.add_argument("--dv-flag", type=float, default=5.0, metavar="PCT",
                   help="post-trip voltage change for 'flag', percent (default 5, a common screening value; use your own criteria)")
    r.add_argument("--line-faults", default="50", metavar="PCT",
                   help="faults along every line at these %% of its length, e.g. 50 (default) or 25,50,75; "
                        "'none' for bus faults only")
    r.add_argument("--fault-min-kv", type=float, default=0.0, metavar="KV",
                   help="fault only buses at or above this nominal voltage (default: all)")
    r.add_argument("--prefault", choices=("flat", "powerflow"), default="flat",
                   help="pre-fault voltage for Screen 2 (default flat = 1.0 pu)")
    r.add_argument("--loss-limit", type=float, metavar="MW",
                   help="Screen 3: flag faults that trip more than this many MW (your system's criterion)")
    r.add_argument("--dynamic", choices=("auto", "off"), default="auto",
                   help="Screen 4: run when dynamic data are available (default auto)")
    r.add_argument("--dyn-fault-bus", metavar="BUS",
                   help="Screen 4: simulate this fault instead of the worst ones from Screen 3 (a bus number, or a "
                        "line fault as listed, e.g. 16-17@50%%)")
    r.add_argument("--dyn-events", type=int, default=3, metavar="N",
                   help="Screen 4: simulate N events from Screen 3, 1 to 5 (default 3)")
    r.add_argument("--dyn-pick", choices=("set", "fault"), default="set",
                   help="Screen 4: the worst fault of each distinct group of sites tripped (default set), "
                        "or the worst faults even if they trip the same sites (fault)")
    r.add_argument("--dyn-mode", choices=("fault", "trip"), default="fault",
                   help="Screen 4: fault plus site trips (default), or the site trips alone")
    r.add_argument("--dyn-load", choices=("impedance", "power"), default="impedance",
                   help="Screen 4: load model during the simulation (default impedance; power needs --dyn-mode trip)")
    r.add_argument("--dyn-time", type=float, default=20.0, metavar="S", help="Screen 4: simulated time (default 20 s)")
    r.add_argument("--rocof-window", type=float, default=0.5, metavar="S",
                   help="Screen 4: window for the rate of change of frequency (default 0.5 s)")
    r.add_argument("--bess", action="append", metavar="BUS:MW",
                   help="Screen 4: add a grid battery (BESS) with frequency response at a bus, idle before the "
                        "event, e.g. --bess 16:200; repeat for more (up to 5)")
    r.add_argument("--bess-droop", type=float, default=5.0, metavar="PCT",
                   help="Screen 4: droop of the grid BESS, percent (default 5, a common screening value)")
    r.add_argument("--bess-deadband", type=float, default=0.036, metavar="HZ",
                   help="Screen 4: frequency deadband of every BESS, Hz (default 0.036, a common screening value)")
    r.add_argument("--no-bess-compare", action="store_true",
                   help="Screen 4: skip the second run of each event with no BESS response (faster)")
    r.add_argument("--out", help="write results to a .json file")
    r.add_argument("--csv-dir", help="also write CSV tables to this folder")
    r.add_argument("--dashboard", metavar="FILE.html", help="also write an interactive dashboard (one HTML file, works offline)")
    r.add_argument("--open", action="store_true", help="open the dashboard in your browser when it is written")
    r.set_defaults(func=_run)

    c = sub.add_parser("check", help="check that a network imports correctly")
    net_args(c)
    c.add_argument("--tolerance", type=float, default=0.005, help="power-flow voltage tolerance, pu (default 0.005)")
    c.set_defaults(func=_check)

    t = sub.add_parser("template", help="write a sites CSV template")
    t.add_argument("file", nargs="?", default="sites.csv")
    t.add_argument("--curves", metavar="CURVES.csv", help="also write a ride-through curve template")
    t.add_argument("--force", action="store_true")
    t.set_defaults(func=_template)

    e = sub.add_parser("example", help="copy the example sites file to a folder")
    e.add_argument("folder", nargs="?", default="largeload_examples")
    e.set_defaults(func=_example)
    return p


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
