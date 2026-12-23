# LargeLoad-Screen

[![Tests](https://github.com/ishaibu/largeload-screen/actions/workflows/tests.yml/badge.svg)](https://github.com/ishaibu/largeload-screen/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/largeload-screen)](https://pypi.org/project/largeload-screen/)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://pypi.org/project/largeload-screen/)
[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-green)](https://github.com/ishaibu/largeload-screen/blob/main/LICENSE)
[![Demo](https://img.shields.io/badge/demo-open%20in%20browser-0a9396)](https://ishaibu.github.io/largeload-screen/demo/)
[![Open in Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/ishaibu/largeload-screen/blob/main/examples/colab_quickstart.ipynb)
[![Software DOI](https://img.shields.io/badge/software%20DOI-10.5281%2Fzenodo.24873744-blue)](https://doi.org/10.5281/zenodo.24873744)

Open-source interconnection screening for **large loads such as data centers**.

Large computational loads can drop off the grid together when a transmission fault
depresses the voltage, for example when their UPS (uninterruptible power supply)
systems transfer to backup power. LargeLoad-Screen helps planners see **where** that
risk sits before detailed studies start:

| Screen | Question it answers |
|---|---|
| 1. Site strength | How strong is the grid at the site, and how much does the voltage move if the site trips? |
| 2. Fault-dip exposure | Which faults, at buses and along lines, pull each site below its ride-through curve? |
| 3. Common-mode trip | How many MW can one fault trip across several sites at once, net of their onsite solar and batteries? |
| 4. Load-loss dynamics | What do frequency and voltage do when that happens, and when the demand comes back? How much does a battery's frequency response help? (time-domain simulation with ANDES) |

> **Version 0.3.1.** [Live demo dashboard](https://ishaibu.github.io/largeload-screen/demo/)
> (IEEE 39-bus example with four illustrative data centers, two with onsite solar and two with
> batteries, plus a 200 MW grid battery; edit the sites right in the page).
> New in 0.3.0: onsite solar and battery energy storage (BESS) at the sites, BESS frequency
> response in Screen 4, and an Auto / Light / Dark switch in the dashboard. 0.3.1 fixes Screen 4
> fault clearing at buses without load or generation, and adds a
> [Google Colab notebook](https://colab.research.google.com/github/ishaibu/largeload-screen/blob/main/examples/colab_quickstart.ipynb)
> to run the tool in your browser with nothing to install.

<p align="center"><a href="https://ishaibu.github.io/largeload-screen/demo/"><img src="https://raw.githubusercontent.com/ishaibu/largeload-screen/main/docs/images/load-loss-dynamics.gif" width="760" alt="Screen 4 playback for the IEEE 39-bus example: a fault at bus 16 collapses nearby voltages, three data centers disconnect (670 MW), and the frequency chart rises to 60.19 Hz and settles near 60.13 Hz, next to the dashed trace of the same event with no battery response"></a></p>

<p align="center"><em>Screen 4 on the IEEE 39-bus example (illustrative data): a fault at bus 16, cleared in 0.1 s,
trips three data centers at once (670 MW). Frequency peaks at 60.19 Hz and settles near 60.13 Hz;
the dashed trace is the same event with no battery response.
<a href="https://ishaibu.github.io/largeload-screen/demo/">Open the interactive demo</a> and play it yourself.</em></p>

LargeLoad-Screen is a screening tool. It shows where to look; it does not replace
dynamic, EMT (electromagnetic transient) or protection studies, and it does not
check compliance with any NERC (North American Electric Reliability Corporation)
standard or utility requirement.

## Install

```
pip install largeload-screen
```

Python 3.11 or newer (ANDES 2.0 needs 3.11). PSS/E import uses `pypowsybl` and Screen 4 uses `andes`; both are
installed automatically.

## Quick start

```
largeload-screen example my_examples
largeload-screen run ieee39 --sites my_examples/ieee39_sites_example.csv --dashboard dashboard.html --open
```

`example` copies four illustrative files: the sites, ride-through curves for two of them
(`--ride-through my_examples/ieee39_curves_example.csv`), a version of the sites whose
demand comes back from backup (`ieee39_sites_return_example.csv`), and a version with onsite
solar and batteries (`ieee39_sites_onsite_example.csv`). Add `--out results.json`
and `--csv-dir results` for the JSON and CSV outputs.

Onsite solar and a grid battery with frequency response:

```
largeload-screen run ieee39 --sites my_examples/ieee39_sites_onsite_example.csv --bess 16:200 --dashboard dashboard.html --open
```

`ieee39` is the built-in IEEE 39-bus test system with **assumed** short-circuit data.
Its results demonstrate the tool, not any real system.

Add `--dashboard dashboard.html` to get an interactive dashboard: one HTML file that works
offline. It has an animated network map colored and sized by the MW one fault would trip
(a pulsing ring marks faults that trip two or more sites), the selected fault's effect on
every site, the retained-voltage grid, the common-mode ranking, and, for Screen 4, a
playback of each simulated event on the map (bus voltages, the fault, the sites dropping
off) next to the frequency and voltage plots, starting automatically with the worst event.
The map zooms with +, − and Fit (or the mouse wheel, drag and pinch), a search box finds any
bus or site, and the layout adapts
to desktop, tablet and phone screens. The header has an Auto / Light / Dark switch (Auto follows
your device; the choice is remembered in that browser), and CSV, Data (JSON) and Print / PDF
buttons.

**Try your own sites in the dashboard.** In the *Sites* panel of the overview, change a site's
bus, MW, power factor, ride-through values or curve, add a site (or select a bus on the map and
choose *Add a site at bus …*), or remove one. Screens 1 to 3, the map and the key numbers are
recomputed at once in the page, with the same classical model as the Python tool (networks
up to 300 buses, flat pre-fault voltage). Screen 4 and the power-flow columns of Screen 1 need
a rerun: a *Rerun needed* box in the Sites panel lists the two steps, with a *Copy command*
button and the edited sites file to download. A worked walk-through is in [docs/examples.md](https://github.com/ishaibu/largeload-screen/blob/main/docs/examples.md).

<p align="center"><a href="https://ishaibu.github.io/largeload-screen/demo/"><img src="https://raw.githubusercontent.com/ishaibu/largeload-screen/main/docs/images/dashboard.png" width="760" alt="LargeLoad-Screen dashboard overview: a sidebar of the four screens, key numbers, the network map colored by the MW one fault would trip, and the sites tripped by the selected fault"></a></p>

## Your own network

```
largeload-screen check  mycase.raw --dyr mycase.dyr
largeload-screen run    mycase.raw --dyr mycase.dyr --sites sites.csv --out results.json
```

Supported networks: PSS/E `.raw` (versions 32, 33 and 35) with an optional `.dyr`;
pandapower `.json`; MATPOWER `.m` / `.mat`. Everything runs on your own computer, so
restricted network data (CEII, Critical Energy/Electric Infrastructure Information)
never leaves it.

`check` reports what was imported, where each machine's sub-transient reactance came
from, and, for `.raw` files, compares a power flow of the converted network with
PowSyBl's power flow of the original file. Run it first on every new case.

Machine short-circuit data, in order of preference:
1. `--gen-data` CSV you supply (`bus, id, xdss_pu, sn_mva, r_over_x, fault_source`)
2. X''d from GENROU or GENSAL records in the `.dyr` file
3. The `.raw` source impedance ZX (on MBASE), unless it is the PSS/E default of 1.0
4. Otherwise an **assumed** X''d = 0.20 pu on the machine rating, reported in the notes

Machines with an inverter-based resource (IBR) model in the `.dyr` file, or a
non-zero WMOD in the `.raw` file, are not counted as short-circuit sources.

## Sites file

One row per site. Run `largeload-screen template` for an example.

| Column | Required | Meaning |
|---|---|---|
| `site_id` | yes | short unique name |
| `bus` | yes | bus number of the point of interconnection (PSS/E bus number for `.raw` files) |
| `p_mw` | yes | site demand, MW |
| `ride_through_v_pu` | yes | the site rides through dips at or above this voltage |
| `ride_through_t_s` | no | ...and dips below it lasting no longer than this, seconds (default 0) |
| `power_factor`, `pf_type` | no | default 1.0; `lagging` (default) or `leading` |
| `trip_fraction` | no | share of the site's MW lost when it trips (default 1.0) |
| `return_delay_s` | no | seconds after the trip until the tripped demand comes back from backup (blank: it does not) |
| `return_fraction` | no | share of the tripped MW that comes back (default 1.0) |
| `solar_mw` | no | onsite solar output behind the site's meter at the studied hour, MW (default 0) |
| `bess_mw` | no | onsite battery (BESS) output at the studied hour, MW: positive when discharging, negative when charging (default 0) |
| `bess_rating_mw` | no | onsite BESS power rating, MW (default: the size of `bess_mw`) |
| `bess_droop_pct` | no | droop of the onsite BESS's frequency response in Screen 4, % (blank: no response) |
| `onsite_on_trip` | no | `disconnects` (default): the onsite solar and BESS go off with the tripping share of the site; `stays`: they keep running |
| `name` | no | description |

The ride-through threshold is the site's own value, from the owner, the equipment
data or the transmission owner's requirement. The tool ships no "official" threshold.

**Onsite solar and BESS.** `p_mw` is the site's own load, and its power factor applies to that
load; onsite solar and BESS run at unity power factor. The grid serves the net demand
`p_mw − solar_mw − bess_mw`, which must be greater than 0 (the tool screens sites that draw
power from the grid). When a site trips, the grid loses `trip_fraction × net demand` if the
onsite generation disconnects with the site, or `trip_fraction × p_mw` if it stays: a site
that rides its load onto UPS while its solar keeps exporting causes a larger loss. A BESS that
is charging adds to the loss when it goes off.

**Full ride-through curves** (optional): a second CSV with `site_id, v_pu, t_s` rows, given
with `--ride-through curves.csv` (`largeload-screen template sites.csv --curves curves.csv`
writes both templates). Each point means "the site rides through a dip down to `v_pu` that
lasts no longer than `t_s`". Below `ride_through_v_pu`, the time a site rides through at a
retained voltage *V* is the largest `t_s` among its points with `v_pu` ≤ *V*: a step curve,
read conservatively, with no interpolation between points. Below its lowest point the time
is 0. A site with curve points ignores `ride_through_t_s`.

## Method

**Short-circuit model** (classical flat start, common U.S. planning practice):
1.0 pu pre-fault voltage, no IEC c-factor; synchronous machines behind X''d, the
external grid behind its short-circuit MVA; lines and transformers as series
impedances at nominal ratio; loads, shunts and line charging ignored. IBRs contribute
no fault current, which is conservative (lower short-circuit MVA, deeper dips).

**Screen 1.** Short-circuit MVA and X/R at the site bus; the load's short-circuit
ratio (SCMVA ÷ MW, shown for context only, as there is no industry threshold for
loads); the instantaneous voltage step if the site trips, ΔV ≈ (P·R + Q·X) ÷ S_base;
voltage sensitivity dV/dP and dV/dQ from the power flow; and the steady-state voltage
change after the site trips, at the site and at the most affected bus. The flag compares
that change with your limits. The defaults, 3% "watch" and 5% "flag", are common screening
values, not any ISO (independent system operator), RTO (regional transmission organization)
or utility criteria; set your own with `--dv-watch` and `--dv-flag`.

**Screen 2.** For a three-phase bolted fault at bus *f*, the retained voltage at site bus
*k* is |1 − Z<sub>kf</sub> ÷ Z<sub>ff</sub>| (flat start), or uses power-flow pre-fault
voltages with `--prefault powerflow`. Faults along lines are screened too, at 50% of every
line by default (`--line-faults 25,50,75` for more points, `none` for bus faults only): a
point *m* at a fraction *a* of line *i–j* (series impedance *z*) gives
Z<sub>km</sub> = (1 − *a*) Z<sub>ki</sub> + *a* Z<sub>kj</sub> and
Z<sub>mm</sub> = (1 − *a*)² Z<sub>ii</sub> + *a*² Z<sub>jj</sub> + 2*a*(1 − *a*) Z<sub>ij</sub> + *a*(1 − *a*) *z*,
exact for this model. A site trips when the retained voltage is below `ride_through_v_pu`
**and** the assumed clearing time (`--clearing-time`, default 0.10 s) is longer than the time
it rides through at that voltage (`ride_through_t_s`, or its curve).

**Screen 3.** For each fault, the MW tripped is the sum, over the sites that trip, of the MW
the grid loses (`trip_fraction × p_mw`, net of onsite generation that disconnects with the site;
see *Sites file*). The worst fault has the most MW (ties: more sites, then the deepest average
dip). A co-trip table counts the faults that trip each pair of sites, and faults that trip
exactly the same sites are grouped into distinct trip sets. `--loss-limit` flags
faults above your system's largest loss criterion; no default is shipped.

**Screen 4.** The worst fault of each of the three worst trip sets (`--dyn-events`, 1 to 5),
so every event trips a different group of sites, is simulated with ANDES (`--dyn-pick fault`
takes the highest-ranked faults instead, and `--dyn-fault-bus` simulates one chosen fault): a
bolted fault at t = 1 s cleared after the clearing time, with the tripping sites disconnected
at the fault instant (`--dyn-mode fault`, default), or the site trips alone (`--dyn-mode trip`).
A fault along a line is simulated at a temporary bus that splits the line. Sites with
`return_delay_s` reconnect that share of their tripped demand after the delay (a step, the
fastest case); the frequency dip and the largest voltage drop when the demand comes back
are reported. Onsite solar and BESS output is netted from the site's load parts it goes off
with, or kept as a separate negative load that stays connected.

**BESS frequency response (Screen 4).** A grid battery added with `--bess BUS:MW` (idle before
the event; repeat for up to 5), or a site's onsite BESS with a `bess_droop_pct`, is the ANDES
ESD1 model (the WECC distributed energy storage model, which can charge as well as discharge)
on a static generator held at unity power factor. Its droop response is
ΔP = (Δf − deadband) ÷ (R × f0) × rating, limited to ± its rating, with voltage and frequency
tripping switched off. Droop `--bess-droop` (default 5% for grid BESS) and deadband
`--bess-deadband` (default 0.036 Hz) are common screening values, not any ISO, RTO or utility
requirement. ESD1 in ANDES 2.0 responds to over-frequency only, which is the direction of a
load loss. Each event with a responding BESS is simulated a second time with every BESS held
at its starting output, so the report shows what the BESS changed (`--no-bess-compare` skips
that run); the settled-frequency hand estimate includes each BESS's droop, deadband and range.
Reported: center-of-inertia frequency peak and settled value, largest RoCoF (rate of change of
frequency) over `--rocof-window` (default 0.5 s), highest bus voltage after clearing and at
the end, and the largest rotor-angle spread. Two hand estimates are printed beside the
simulation: initial RoCoF = ΔP·f0 ÷ ΣM and the settled rise from the governor droops and
their downward range. The generator reactive limits are enforced in ANDES's power flow, so
for a PSS/E case it starts from the same operating point as Screen 1 (the difference is
reported). Screen 4 needs dynamic data: the built-in `ieee39` (ANDES's IEEE 39-bus dynamic
case: same buses and branches, its own load and dispatch) or a PSS/E version 32/33 `.raw`
with its `.dyr`. A simulation that fails to initialize or stops early is reported as not
completed.

## Limitations

- Faults along lines are screened at the points you choose (50% by default), not
  continuously; the deepest dip along a line can lie between them.
- One clearing time for all faults; delayed (backup) clearing is not modeled.
- Ride-through curves are read as steps between the points you give.
- Screen 2 uses the initial (sub-transient) dip; during a longer fault the voltage can sag
  further as machine fluxes decay (up to 0.08 pu lower after 20 ms in the IEEE 14-bus check).
- Post-trip power flows keep transformer taps and switched shunts fixed.
- Screen 4 clears the fault without disconnecting equipment, models site demand like other
  loads (constant impedance by default), and brings demand back from backup as one step.
- The dashboard's site editor recomputes Screens 1 to 3 only (flat pre-fault voltage, networks
  up to 300 buses); Screen 4 and the power-flow values need a rerun.
- Screen 4 uses only the machine, exciter and governor models ANDES supports; generators
  without a dynamic model are held at fixed output (reported).
- Onsite solar and BESS without droop are represented as negative load (no inverter dynamics or
  fault current); a BESS with droop is the generic ESD1 model with ANDES example values, not any
  manufacturer's model. ESD1 responds to over-frequency only, and its state of charge does not
  limit these short runs (1 hour of energy at rating, half full). Battery fault current is not
  counted in Screens 1 and 2 (conservative).
- Converters, HVDC links and static var compensators in `.raw` files are not converted
  yet; `check` lists them and the power-flow comparison shows their effect.

Before relying on a result, read [Limits and when to escalate](https://github.com/ishaibu/largeload-screen/blob/main/docs/limits-and-escalation.md).

## Verification

See [docs/verification.md](https://github.com/ishaibu/largeload-screen/blob/main/docs/verification.md). In short: hand-calculated Z-bus,
short-circuit, retained-voltage and common-mode values; agreement with SCR-Screen's
independent classical short-circuit code on all 39 buses of the IEEE 39-bus case; power
flows of converted PSS/E cases matching PowSyBl; faults along lines equal to the same network
with the point added as a real bus (to 1e-9 pu); Screen 4 frequency results within 4–5% of
hand estimates (also with demand coming back); Screen 2 dips within 0.02 pu of the time-domain
dip at the fault instant, and always the lower one, for bus and line faults; BESS output equal
to its droop at the simulated settled frequency (within 0.5 MW) and the settled frequency with
and without BESS within 5% of the hand estimate; the MW lost with onsite generation equal to the
hand values; and the dashboard editor's Screens 1 to 3 equal a Python run with the same edited
sites, onsite generation included.

## Citation

If you use LargeLoad-Screen, please cite it. The DOI
[10.5281/zenodo.24873744](https://doi.org/10.5281/zenodo.24873744) covers all versions and
always resolves to the latest one. Each version also has its own DOI, listed on the Zenodo
record (version 0.1.0 is [10.5281/zenodo.24873745](https://doi.org/10.5281/zenodo.24873745);
version 0.2.0 is [10.5281/zenodo.24963490](https://doi.org/10.5281/zenodo.24963490)).

> Ibrahim, S. (2026). *LargeLoad-Screen: interconnection screening for large loads such as data
> centers* [Computer software]. Zenodo. https://doi.org/10.5281/zenodo.24873744

GitHub's "Cite this repository" button reads [CITATION.cff](https://github.com/ishaibu/largeload-screen/blob/main/CITATION.cff).

## License

GPL-3.0-or-later. Copyright (c) 2026 Shaibu Ibrahim, P.E.

The built-in IEEE 39-bus network file (`ieee39_assumed.json`) is shared with
[SCR-Screen](https://github.com/ishaibu/scr-screen).
