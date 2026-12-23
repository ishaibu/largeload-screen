# Worked examples

Worked walk-throughs. The numbers are what LargeLoad-Screen 0.2.0 prints;
they come from test systems with assumed data and describe no real system.

## 1. Four data centers on the IEEE 39-bus system

```
largeload-screen example my_examples
largeload-screen run ieee39 --sites my_examples/ieee39_sites_example.csv --loss-limit 500 --dashboard dashboard.html --open
```

The sites file places four ILLUSTRATIVE data centers (1,000 MW in total) at buses 16, 21,
24 and 4 with different ride-through capabilities:

| Site | Bus | MW | Rides through dips at or above | ...and deeper dips lasting up to | Share that trips |
|---|---|---|---|---|---|
| DC-A | 16 | 300 | 0.70 pu | 0 s | 100% |
| DC-B | 21 | 250 | 0.60 pu | 0.05 s | 100% |
| DC-C | 24 | 200 | 0.80 pu | 0 s | 90% |
| DC-D | 4 | 250 | 0.50 pu | 0.20 s | 100% |

`--loss-limit 500` is an illustrative value for "the largest loss we plan for". Use your own
system's criterion.

**Screen 1 (site strength).** All four sites see 6,000–8,900 MVA of short-circuit level,
so their short-circuit ratios are high (24 to 33). The useful number is the voltage change
when a site trips: DC-A's 300 MW trip raises voltages by up to 4.27% (at bus 12, a weakly
supported bus nearby), above the 3% "watch" limit but below the 5% "flag" limit. DC-C
changes voltage by 2.84% and is "ok".

**Screen 2 (fault-dip exposure).** 74 faults are screened: one at each of the 39 buses and
one at the middle of each of the 35 lines. With a 0.10 s clearing time:

| Site | Faults that trip it (of 74) |
|---|---|
| DC-A | 29 |
| DC-B | 17 |
| DC-C | 51 |
| DC-D | 0 |

DC-D never trips: its 0.20 s ride-through time is longer than the 0.10 s clearing time.
DC-C, the most sensitive site (0.80 pu threshold), trips for more than two-thirds of all
faults.

**Screen 3 (common-mode trip).** One fault at bus 16 trips DC-A, DC-B and DC-C together:
**730 MW** (100% of 300 + 250 MW, plus 90% of 200 MW). 16 faults trip more than the 500 MW
limit, and 30 trip two or more sites. With bus faults only (`--line-faults none`) these
numbers are 7 and 14, as in version 0.1.0: the faults along lines near bus 16 add nine more
730 MW faults. In the co-trip table, DC-A and DC-C trip together for 29 faults, which is
every fault that trips DC-A.

The 51 faults that trip any site fall into **4 distinct trip sets**: DC-A + DC-B + DC-C
(730 MW, 16 faults, worst at bus 16), DC-A + DC-C (480 MW, 13 faults, worst at bus 4),
DC-B + DC-C (430 MW, 1 fault, at bus 35) and DC-C alone (180 MW, 21 faults, worst at the
middle of line 4-5).

**Screen 4 (load-loss dynamics).** ANDES simulates the bus 16 fault, cleared in 0.10 s,
with the three sites disconnected at the fault instant. The center-of-inertia frequency
peaks at 60.200 Hz and settles at 60.145 Hz. The highest bus voltage after clearing is
1.122 pu (bus 19), and 1.077 pu (bus 35) at the end of the 20 s run.

By default Screen 4 also simulates the worst fault of the next two trip sets, so each event
trips a different group of sites: bus 4 (480 MW, DC-A and DC-C) peaks at 60.146 Hz and settles
at 60.091 Hz; bus 35 (430 MW, DC-B and DC-C) peaks at 60.098 Hz and settles at 60.083 Hz. The
smaller the loss, the smaller the rise, close to in proportion. To simulate the highest-ranked
faults even when they trip the same sites (here bus 16, the middle of line 16-24 and bus 24,
all 730 MW), add `--dyn-pick fault`. In the dashboard, the worst event plays automatically; choose another
event to compare, and type a bus or site in the map's search box to find it.

The hand estimate of the settled frequency (60.200 Hz) assumes constant-power loads.
In this run the loads are constant impedance, so as voltages recover the remaining loads
draw more power and the frequency rises less. Run `--dyn-mode trip --dyn-load power` to
see the simulation and the hand estimate agree within about 4%.

### What-if 1: make DC-C less sensitive

Change DC-C's `ride_through_v_pu` from 0.80 to 0.70 and run again. DC-C now trips for 29
faults instead of 51, and 31 faults trip any site, 28 of them two or more sites. The worst
fault is still bus 16 at 730 MW: near DC-A, DC-B and DC-C the dip is deep enough to trip
all three anyway. Improving one site's ride-through narrows its
exposure, but does not by itself remove the common-mode event.

### What-if 2: faster fault clearing

Run with `--clearing-time 0.05`. DC-B rides through 0.05 s below its 0.60 pu threshold,
so with 0.05 s clearing it never trips. The worst fault drops to **480 MW** (DC-A and DC-C),
only two trip sets remain, and no fault exceeds the 500 MW limit. The clearing time is a single assumed value for all
faults; check it against the real protection at each location before relying on it.

### What-if 3: full ride-through curves

The example curve file gives two sites a curve instead of one step:

```
site_id,v_pu,t_s
DC-B,0.0,0.01
DC-B,0.3,0.05
DC-B,0.5,0.2
DC-C,0.0,0.0
DC-C,0.6,0.05
DC-C,0.7,0.5
```

DC-C (threshold 0.80 pu) now rides through dips down to 0.70 pu for up to 0.5 s, and dips
down to 0.60 pu for up to 0.05 s. Run

```
largeload-screen run ieee39 --sites my_examples/ieee39_sites_example.csv --ride-through my_examples/ieee39_curves_example.csv --dashboard curves.html --open
```

DC-C trips for 29 faults instead of 51 and DC-B for 12 instead of 17. The worst fault is
still bus 16 at 730 MW, but only 12 faults reach it instead of 16. The *Ride-through curves*
chart in the dashboard's *Fault-dip exposure* view draws each site's curve, with the
selected fault's dips as dots at the clearing time.

### What-if 4: demand coming back from backup

`ieee39_sites_return_example.csv` is the same four sites with `return_delay_s`: DC-A and
DC-B come back after 5 s, and half of DC-C's tripped demand after 10 s. For event 1 (bus 16,
730 MW), 640 MW come back: the frequency, which had risen to 60.20 Hz, falls back and
settles at 60.022 Hz, close to the hand estimate for the 90 MW that stay off (60.025 Hz).
The largest voltage drop when the demand returns is 0.043 pu, at bus 21 (DC-B). In the
dashboard the playback slows down at each return and the sites' × marks disappear.

### What-if 5: try other sites in the dashboard

In the *Sites* panel of the overview, change DC-D's bus from 4 to 26: DC-D still never
trips (its 0.20 s ride-through), but the map, Screens 1 to 3 and the key numbers update at
once. Select bus 29 on the map and choose *Add a site at bus 29* to add a 200 MW site there.
A banner shows the command to rerun with the edited sites, and *Download sites file* saves
them, so Screen 4 and the power-flow values of Screen 1 can be updated.

### What-if 6: onsite solar and batteries

`ieee39_sites_onsite_example.csv` gives the same four sites onsite generation:

| Site | Onsite | When the site trips | MW the grid loses |
|---|---|---|---|
| DC-A | 60 MW solar | goes off with the site | 300 − 60 = 240 |
| DC-B | idle 100 MW BESS, 2% droop | keeps running (and responds to frequency) | 250 |
| DC-C | 40 MW solar | keeps running while 90% of the load trips | 0.9 × 200 = 180 |
| DC-D | BESS charging at 50 MW | goes off with the site | 250 + 50 = 300 |

Screen 3's worst fault (bus 16) now trips 670 MW instead of 730 MW, because DC-A's solar goes
off with it. DC-C's loss does not shrink: its solar keeps running, so the grid loses the full
tripped load. In the dashboard, change DC-A's solar to 100 MW in the *Sites* panel: the worst
fault drops to 630 MW at once, and a *Rerun needed* box shows the command (with *Copy command*)
to update Screen 4.

### What-if 7: a battery's frequency response

Add a grid battery at bus 16, idle before the event:

```
largeload-screen run ieee39 --sites my_examples/ieee39_sites_onsite_example.csv --bess 16:200 --dashboard dashboard.html --open
```

Screen 4 now has two BESS with frequency response: the 200 MW grid BESS (5% droop) and DC-B's
100 MW onsite BESS (2% droop), both with a 36 mHz deadband. For event 1 (670 MW) they charge
up to 39 MW right after the fault and about 14 MW once the frequency settles. Each event is
also simulated with the BESS held at their starting output: the settled frequency is 60.130 Hz
with the BESS and 60.133 Hz without, so they lower the settled rise by 3.2 mHz. With
`--bess 16:500 --bess-droop 2` the BESS charge up to 117 MW and lower it by 9.7 mHz.

The effect is small in this case because its frequency rise is small: generator 39, the
equivalent of the rest of the interconnection, has a 50 s inertia constant and a governor, so
the frequency settles only about 0.1 Hz above the deadband. A BESS matters more in a weaker
system or with a larger loss. The dashboard's Screen 4 shows the trace without BESS response
(dashed) next to the simulated one, and a BESS output chart.

## 2. A PSS/E case with dynamic data (IEEE 14-bus)

```
largeload-screen check tests/data/ieee14.raw
largeload-screen run tests/data/ieee14.raw --sites s14.csv --dashboard d14.html
```

with `s14.csv`:

```
site_id,bus,p_mw,power_factor,pf_type,ride_through_v_pu,ride_through_t_s,trip_fraction,name
A,9,8,0.98,lagging,0.70,0.0,1.0,test
B,14,5,0.98,lagging,0.80,0.0,1.0,test
```

`ieee14.dyr` sits next to the `.raw` file, so it is read automatically. `check` reports
that every machine's sub-transient reactance came from the `.dyr` file, and that the
converted network's power flow matches PowSyBl's power flow of the `.raw` file.

Results: site A sees 563 MVA (X/R 9.7) and site B 327 MVA (X/R 3.4). Both are "ok" in
Screen 1. On a 259 MW system every one of the 30 faults (14 buses, 16 line midpoints) trips
at least one site, and 28 trip both. In Screen 4 the 13 MW loss raises the frequency to
60.217 Hz, settling at 60.088 Hz (hand estimate 60.097 Hz). The second trip set (site B
alone) has its worst fault at the middle of line 12-13, which Screen 4 simulates at a
temporary bus that splits the line. The last note confirms that ANDES's power flow starts
from Screen 1's operating point.

If you add much more demand to this small system (for example 75 MW), Screen 4 reports
that the dynamic model **did not initialize cleanly**: exciters are at their limits before
anything happens. The tool says so instead of showing results that would not be reliable.

## 3. Checking a result by hand

The three-bus case in `tests/test_hand_calc.py` can be worked on paper: generator
(X''d = 0.1 pu) at A, two j0.1 pu lines A–B–C, and a 1,000 MVA grid at C. Inverting the
3 × 3 admittance matrix gives Z-bus = j[[0.075, 0.05, 0.025], [0.05, 0.1, 0.05],
[0.025, 0.05, 0.075]]. For a fault at B, the voltage retained at A is
1 − Z_AB / Z_BB = 1 − 0.05 / 0.1 = 0.5 pu. A site at A with a 0.6 pu threshold trips;
one with a 0.4 pu threshold rides through. For a fault at the middle of line A–B,
Z_mm = 0.25 × 0.075 + 0.25 × 0.1 + 2 × 0.25 × 0.05 + 0.25 × 0.1 = 0.09375 and
Z_Am = 0.5 × 0.075 + 0.5 × 0.05 = 0.0625, so A retains 1 − 0.0625 / 0.09375 = 0.333 pu. The tool gives the same values; see
[verification.md](verification.md) for this and the other checks.
