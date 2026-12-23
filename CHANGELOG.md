# Changelog

## 0.3.1 (2026-12-23)

- Screen 4 fault clearing: when a fault clears, the faulted bus now starts from the
  admittance-weighted angle of its neighbours. ANDES restores the pre-fault voltage magnitudes
  but not the bus angles, and a bus with no load or generation could settle at 0 V after
  clearing, as if the fault had stayed on. This affected line faults (simulated at a temporary
  bus) in some PSS/E cases: on the IEEE 14-bus case, the fault at the middle of line 12-13 now
  settles at 60.033 Hz (hand estimate 60.038 Hz) instead of 59.521 Hz. A fault at IEEE 14-bus
  bus 13 no longer stops early. IEEE 39-bus example results are unchanged.
- Screen 4 safety check: if the faulted bus stays below 0.5 pu from 0.5 s after the clearing
  time, the event is reported as not completed, with the reason.
- Screen 4: an automatically chosen line fault whose line is not a plain line in the dynamic
  case (for example a transformer there) is skipped with a note instead of stopping the run.
- Report: an event that did not complete no longer shows "settled n/a Hz" or "(bus None)";
  the dashboard hides missing bus numbers.
- Tests: full 28-field PSS/E version 33 generator records, to confirm WMOD is read after F4
  (WMOD = 2 is not a fault source; F4 = 1.0 is not mistaken for WMOD); line-fault and bus-fault
  clearing on the IEEE 14-bus case.
- Screen 4 messages in plain words: when ANDES stops a simulation, the report now says what
  happened (for example "the rotor angles of two synchronous machines moved more than 180
  degrees apart", which usually means loss of synchronism but can also be a numerical problem
  with a bolted fault at a generator bus) instead of ANDES's own message, which named a setting
  that cannot be changed from LargeLoad-Screen.
- Dashboard: an event that did not complete shows "not completed" instead of "n/a", and the
  *Frequency peak* card says the worst event did not complete.
- Dashboard, Site strength view: new column *Faults that trip it* (from Screen 2) next to the
  short-circuit ratio (SCR), with a note that SCR describes grid strength at the site, not
  ride-through: a site with a high SCR can still trip for many faults.
- Built-in IEEE 39-bus case: a note explains that branch 23-36 is a line in the static case
  (as in the public data) and a transformer in the ANDES dynamic case. Screens 2 and 3 are
  unchanged.
- New Google Colab notebook, `examples/colab_quickstart.ipynb`: run the example, read the
  results as tables, open the dashboard, try your own sites, the onsite solar and battery
  example, and your own PSS/E case, with nothing to install.
- Dashboard footer: the DOI is now a link to the tool's Zenodo page.
- README: Open in Colab badge.
- docs/examples.md: `--dyn-pick fault` simulates bus 16, the middle of line 16-24 and bus 24.
- Removed a pandas deprecation warning when filling in machine short-circuit data.

## 0.3.0 (2026-12-09)

- Onsite solar and battery energy storage (BESS) at the sites: new optional sites columns
  `solar_mw`, `bess_mw`, `bess_rating_mw`, `bess_droop_pct` and `onsite_on_trip`
  (`disconnects` or `stays`). Screen 1's power flows use the net demand, and Screens 1, 3 and 4
  use the MW the grid actually loses when a site trips. Sites without these columns give the
  same results as 0.2.0.
- BESS frequency response in Screen 4: grid batteries with `--bess BUS:MW` (with
  `--bess-droop` and `--bess-deadband`), and onsite batteries with a droop, use the ANDES ESD1
  model, which can charge. Each event is also simulated with the BESS held at their starting
  output, so the report, CSV and dashboard show what the BESS changed (`--no-bess-compare`
  skips that run). The settled-frequency hand estimate includes each BESS's droop and deadband.
- Dashboard: an Auto / Light / Dark switch in the header (remembered in the browser); a
  *Rerun needed* box in the Sites panel with the steps and a *Copy command* button (also in
  the banner); onsite columns in the site editor and Screen 1; a BESS panel, a "no BESS
  response" trace and a BESS output chart in Screen 4; grid BESS on the maps.
- `example` also copies `ieee39_sites_onsite_example.csv`; the sites template shows the new
  columns.
- README badges for Python, license, demo and software DOI, and an animated Screen 4 playback
  at the top of the README that opens the live demo.

## 0.2.0 (2026-12-08)

- Full ride-through curves: an optional CSV of `site_id, v_pu, t_s` points (`--ride-through`),
  read as a conservative step curve; `template --curves` writes a template; the dashboard draws
  every site's curve with the selected fault's dips on it.
- Faults along lines (Screens 2 and 3): at 50% of every line by default (`--line-faults`, for
  example `25,50,75`, or `none`), with the exact closed form for the classical model; shown on
  the map as small markers on the lines. Screen 4 simulates a line fault at a temporary bus that
  splits the line (`--dyn-fault-bus 16-17@50%`).
- Load return from backup (Screen 4): new sites columns `return_delay_s` and `return_fraction`
  (default: no return, so results match 0.1.0); the frequency dip and the largest voltage drop
  when the demand comes back are reported, and the playback shows the sites reconnecting.
- Site editor in the dashboard: change, add or remove sites, or add one at a selected bus;
  Screens 1 to 3 are recomputed in the page (networks up to 300 buses); the edited sites file
  and the rerun command are a click away.
- `--open` opens the dashboard after the run.
- The dashboard footer cites the Zenodo DOI (10.5281/zenodo.24873744).
- `example` also copies the curve and load-return examples.
- Tests run on GitHub Actions (Windows and Linux, Python 3.11 to 3.13); a publish workflow
  uploads to PyPI through Trusted Publishing when a release is published.
- Python 3.11 or newer is required (ANDES 2.0).

## 0.1.0 (2026-12-05)

First public release: four screens, PSS/E import and an interactive dashboard.

- Site strength: short-circuit MVA, X/R, load short-circuit ratio, instantaneous and
  steady-state voltage change when the site trips, dV/dP and dV/dQ, user-set flag limits.
- Fault-dip exposure: retained voltage at every site for a three-phase fault at every
  bus, compared with each site's ride-through threshold and duration; MW tripped per fault.
- Network import: built-in IEEE 39-bus, PSS/E .raw (versions 32, 33, 35) with .dyr,
  pandapower .json, MATPOWER .m/.mat; `check` command with a power-flow comparison for .raw.
- Common-mode trip (Screen 3): worst single-fault MW, ranking, co-trip table, optional loss limit.
- Load-loss dynamics (Screen 4): ANDES time-domain simulation of the worst event (fault plus
  site trips, or trips alone): frequency peak and settled value, RoCoF, overvoltages, rotor-angle
  spread, with hand estimates and initialization checks.
- Screen 4 simulates up to five events (`--dyn-events`, default 3).
- Interactive dashboard (`--dashboard`): one offline HTML file with an animated network map
  (the suite's shared IEEE 39-bus one-line drawing; generator buses as squares, sites as
  diamonds; size, labels and a pulsing ring as well as color), fault details per site, the
  retained-voltage grid, common-mode ranking and co-trip table, a playback of each simulated
  event on the map linked to the frequency and voltage plots, phone layout, dark mode,
  Download CSV, Download data and Print / PDF, and the suite footer.
- Dashboard layout for desktop, laptop, tablet and phone: map zoom (+, −, Fit, mouse wheel,
  drag, pinch), Screen 3 chart and co-trip table side by side, Screen 4 map on the left with
  the frequency and voltage plots on the right and the events compared below. Event 1 (the
  worst fault) opens by default and plays automatically; pause, drag the slider or change
  the speed. Motion stays off when the system asks for reduced motion.
- Distinct trip sets (Screen 3): faults that trip exactly the same sites are grouped, with the MW,
  number of faults and worst fault of each set (table in the dashboard and `screen3_trip_sets.csv`).
- Screen 4 simulates the worst fault of each distinct trip set by default, so every event trips a
  different group of sites (`--dyn-pick fault` keeps the highest-ranked faults instead).
- Map search: type a bus number or site name to zoom to it and highlight it.
- CITATION.cff.
- JSON and CSV outputs (including the Screen 4 time series); `run`, `check`, `template` and
  `example` commands.
- Documentation: worked examples, and limits and when to escalate to a detailed study.
