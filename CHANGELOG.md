# Changelog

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
- Screen 4 simulates the three worst events by default (`--dyn-events`, 1 to 5).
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
