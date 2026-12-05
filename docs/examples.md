# Worked examples

Three short walk-throughs. The numbers are what LargeLoad-Screen 0.1.0.dev0 prints;
they come from test systems with assumed data and describe no real system.

## 1. Four data centers on the IEEE 39-bus system

```
largeload-screen example my_examples
largeload-screen run ieee39 --sites my_examples/ieee39_sites_example.csv --loss-limit 500 --dashboard dashboard.html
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

**Screen 2 (fault-dip exposure).** With a 0.10 s clearing time:

| Site | Faults that trip it (of 39) |
|---|---|
| DC-A | 13 |
| DC-B | 8 |
| DC-C | 25 |
| DC-D | 0 |

DC-D never trips: its 0.20 s ride-through time is longer than the 0.10 s clearing time.
DC-C, the most sensitive site (0.80 pu threshold), trips for almost two-thirds of all
bus faults.

**Screen 3 (common-mode trip).** One fault at bus 16 trips DC-A, DC-B and DC-C together:
**730 MW** (100% of 300 + 250 MW, plus 90% of 200 MW). Seven bus faults trip more than the
500 MW limit; 14 faults trip two or more sites. In the co-trip table, DC-A and DC-C trip
together for 13 faults, which is every fault that trips DC-A.

The 25 faults that trip any site fall into **4 distinct trip sets**: DC-A + DC-B + DC-C
(730 MW, 7 faults, worst at bus 16), DC-A + DC-C (480 MW, 6 faults, worst at bus 4),
DC-B + DC-C (430 MW, 1 fault, at bus 35) and DC-C alone (180 MW, 11 faults, worst at bus 5).

**Screen 4 (load-loss dynamics).** ANDES simulates the bus 16 fault, cleared in 0.10 s,
with the three sites disconnected at the fault instant. The center-of-inertia frequency
peaks at 60.200 Hz and settles at 60.145 Hz. The highest bus voltage after clearing is
1.122 pu (bus 19), and 1.077 pu (bus 35) at the end of the 20 s run.

By default Screen 4 also simulates the worst fault of the next two trip sets, so each event
trips a different group of sites: bus 4 (480 MW, DC-A and DC-C) peaks at 60.146 Hz and settles
at 60.091 Hz; bus 35 (430 MW, DC-B and DC-C) peaks at 60.098 Hz and settles at 60.083 Hz. The
smaller the loss, the smaller the rise, close to in proportion. To simulate the highest-ranked
faults even when they trip the same sites (here bus 16, 24 and 21, all 730 MW), add
`--dyn-pick fault`. In the dashboard, the worst event plays automatically; choose another
event to compare, and type a bus or site in the map's search box to find it.

The hand estimate of the settled frequency (60.200 Hz) assumes constant-power loads.
In this run the loads are constant impedance, so as voltages recover the remaining loads
draw more power and the frequency rises less. Run `--dyn-mode trip --dyn-load power` to
see the simulation and the hand estimate agree within about 4%.

### What-if 1: make DC-C less sensitive

Change DC-C's `ride_through_v_pu` from 0.80 to 0.70 and run again. DC-C now trips for 14
faults instead of 25, and only 14 faults trip any site, all of them faults that trip two
or more sites. The worst fault is still bus 16 at 730 MW: near DC-A, DC-B and DC-C the dip
is deep enough to trip all three anyway. Improving one site's ride-through narrows its
exposure, but does not by itself remove the common-mode event.

### What-if 2: faster fault clearing

Run with `--clearing-time 0.05`. DC-B rides through 0.05 s below its 0.60 pu threshold,
so with 0.05 s clearing it never trips. The worst fault drops to **480 MW** (DC-A and DC-C)
and no fault exceeds the 500 MW limit. The clearing time is a single assumed value for all
faults; check it against the real protection at each location before relying on it.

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
Screen 1. On a 259 MW system every bus fault trips at least one site, and 13 of 14 trip
both. In Screen 4 the 13 MW loss raises the frequency to 60.217 Hz, settling at
60.088 Hz (hand estimate 60.097 Hz). The last note confirms that ANDES's power flow starts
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
one with a 0.4 pu threshold rides through. The tool gives the same values; see
[verification.md](verification.md) for this and the other checks.
