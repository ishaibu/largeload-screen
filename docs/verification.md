# Verification record

Release 0.2.0. Every check below runs in the test suite
(`pytest`), except where marked "recorded".

## 1. Hand calculations (tests/test_hand_calc.py)

Three-bus 100 kV network on a 100 MVA base: generator (X''d = 0.1 pu) at A,
lines A–B and B–C of j0.1 pu, grid of 1,000 MVA (j0.1 pu) at C.

| Quantity | Hand value | Tool |
|---|---|---|
| Z-bus | j[[0.075, 0.05, 0.025], [0.05, 0.1, 0.05], [0.025, 0.05, 0.075]] | equal to 1e-12 |
| Short-circuit MVA at A / B | 1,333.3 / 1,000.0 | equal |
| Retained V at A, fault at B | 1 − 0.05/0.1 = 0.500 pu | equal |
| Retained V at B, fault at A | 1 − 0.05/0.075 = 0.333 pu | equal |
| Voltage step if a 100 MW + 50 Mvar site at B trips | (1.0·0 + 0.5·0.1) = 5.00 % | equal |
| Trip decisions for thresholds 0.6 and 0.4 pu | see test | equal |
| Fault at the middle of line A–B: Z_mm | 0.25·0.075 + 0.25·0.1 + 2·0.25·0.05 + 0.25·0.1 = 0.09375 | equal |
| Retained V at A / B, fault at the middle of A–B | 1 − 0.0625/0.09375 = 0.333 / 1 − 0.075/0.09375 = 0.200 pu | equal |

Also checked: radial network (zero retained voltage beyond the fault), bus-tie
switch merging, machine-rating base conversion, IBRs excluded as sources, and the
ride-through time rule.

## 1a. Faults along lines (tests/test_line_faults.py)

The closed form for a fault at a fraction *a* along a line is checked against the same
IEEE 39-bus network with the point added as a real bus (the line split in two): retained
voltages at all four example sites agree to 1 × 10⁻⁹ pu at 30%, 50% and 75% of line 16–17,
and on one of two parallel circuits. Bus-fault results do not change when the line is split.
A fault at 0.1% of a line from bus 16 is within 0.01 pu of the fault at bus 16.

## 1b. Ride-through curves (tests/test_line_faults.py)

The step rule is checked point by point (a point applies at its own voltage, no
interpolation between points, 0 s below the lowest point, no trip at or above the
threshold), and every Screen 2 trip decision on the IEEE 39-bus example with the example
curves equals the rule applied to the retained voltage. Curve files with unknown sites,
points at or above the threshold, negative times or duplicate points are rejected.

## 2. Independent short-circuit code (tests/test_screens.py)

LargeLoad-Screen's classical Z-bus code was written separately from SCR-Screen's.
On the IEEE 39-bus case with the same assumed data, the short-circuit MVA at all
39 buses agrees with SCR-Screen v0.6.1 to a largest relative difference of
1.7 × 10⁻¹⁵ (rounding error).

## 3. PSS/E import: power flow of the converted case vs. PowSyBl

For each case, PowSyBl solves the original `.raw` file and pandapower solves the
converted network (same slack bus, generator reactive limits enforced). Largest
differences over all buses:

| Case | PSS/E version | Buses | Largest ΔV (pu) | Largest Δangle (deg) | Notes |
|---|---|---|---|---|---|
| IEEE 14-bus | 32 | 14 | 1.7e-8 | 4.4e-7 | in test suite |
| IEEE 39-bus | 33 | 39 | 5.4e-10 | 2.5e-8 | in test suite |
| IEEE 39-bus, phase shifts +10° / −8° | 33 | 39 | 5.4e-10 | 2.5e-8 | in test suite; both winding orientations |
| IEEE 39-bus written as version 35 | 35 | 39 | 1.6e-9 | 7.7e-8 | in test suite |
| WSCC 9-bus with three-winding transformer | 33 | 9 | 6.3e-6 | 4.1e-4 | in test suite; a zero-impedance winding |
| WSCC 9-bus | 33 | 9 | 2.0e-8 | 1.7e-6 | recorded |
| Kundur two-area | 32 | 10 | 1.2e-9 | 2.7e-7 | recorded |
| Nordic 44 | 33 | 44 | 1.2e-6 | 3.1e-5 | recorded; line end shunts, 1,000 MVA base |
| NPCC 140-bus | 32 | 140 | 8.7e-6 | 6.4e-4 | recorded; 70 lines between different nominal voltages |
| WECC 179-bus | 32 | 179 | 4.8e-6 | 3.1e-4 | recorded; 40 switched shunts |

The recorded cases are the PSS/E test files distributed with ANDES 2.0.0.

Issues found and fixed while building the import, each now covered by a case above:
- pandapower's own PowSyBl converter gave wrong generator voltages and failed on a
  zero-impedance transformer winding, so a dedicated converter is used.
- The slack is the generator at the case's type-3 bus (PowSyBl marks the bus, not a
  generator).
- Lines between buses of different nominal voltage are per-unit branches in PSS/E;
  they are converted back to per unit on each bus's base.
- Line end shunts (GI, BI, GJ, BJ) are kept as separate end shunts.

## 4. .dyr reading (tests/test_psse.py)

- The X''d position in GENROU and GENSAL records matches the parameter lists in
  ANDES's PSS/E mapping file.
- X''d values read from `ieee14.dyr` equal the values ANDES reads from the same file.
- MBASE, ZR and ZX are read from `.raw` generator records in both the version 33 and
  version 35 layouts.
- WMOD is read from full 28-field version 33 generator records (I, ID, PG, QG, QT, QB, VS,
  IREG, MBASE, ZR, ZX, RT, XT, GTAP, STAT, RMPCT, PT, PB, O1, F1 to O4, F4, WMOD, WPF): a record
  with WMOD = 2 is not counted as a fault source, and a record with F4 = 1.0 and WMOD = 0 is.

## 5. Screen 3 common-mode trip (tests/test_dynamics.py)

On the three-bus hand case, with site SA (100 MW, threshold 0.6 pu) at A and SB
(80 MW, 50% trips, threshold 0.4 pu) at B:

| Fault at | Sites that trip (Screen 2) | MW tripped (hand) | Tool |
|---|---|---|---|
| A | SA (0 pu), SB (0.333 pu) | 100 + 40 = 140 | 140 |
| B | SA (0.5 pu), SB (0 pu) | 140 | 140 |
| C | SB (0.333 pu) | 40 | 40 |

Worst fault: bus A (tied with B at 140 MW; average dip 0.167 pu at A against 0.25 pu at B).
The co-trip counts (SA–SB: 2 faults) and the faults over a 100 MW limit (A and B) also match.

## 6. Screen 4 against hand estimates (tests/test_dynamics.py)

Site trips alone (`--dyn-mode trip`), constant-power loads, RoCoF over 0.05 s, 30 s simulated:

| Case | MW lost | Initial RoCoF: hand / simulated | Settled rise: hand / simulated |
|---|---|---|---|
| IEEE 39-bus (built-in) | 730 | 0.2415 / 0.2491 Hz/s (+3.2%) | 0.2002 / 0.2089 Hz (+4.3%) |
| IEEE 14-bus (.raw + .dyr) | 19 | 0.2235 / 0.2316 Hz/s (+3.6%) | 0.1425 / 0.1487 Hz (+4.4%) |

Hand formulas: initial RoCoF = ΔP·f0 ÷ ΣM (M = 2H, system base); settled rise from
Σ min(gain_i·Δf, headroom_i) = ΔP over the governors. In the IEEE 14-bus case one
governor is already at its minimum and another reaches it, so the headroom term matters:
without it the estimate would be 0.114 Hz (23% low). The remaining few percent come from
network losses and voltage changes that the hand estimates ignore.

For the IEEE 14-bus case, ANDES's power flow with the sites added matches Screen 1's
power flow to 2 × 10⁻⁸ pu at every bus (generator reactive limits enforced in both).

## 7. Screen 2 against the time-domain dip (tests/test_dynamics.py)

IEEE 14-bus case, Screen 2 with power-flow pre-fault voltages, against ANDES bus voltages
at the first time step after the fault (recorded values for four faults):

| Fault bus | Site | Screen 2 | ANDES at fault instant | ANDES 20 ms later |
|---|---|---|---|---|
| 4 | A / B / C | 0.291 / 0.351 / 0.315 | 0.304 / 0.365 / 0.332 | 0.244 / 0.287 / 0.264 |
| 5 | A / B / C | 0.364 / 0.383 / 0.368 | 0.378 / 0.397 / 0.386 | 0.303 / 0.313 / 0.307 |
| 9 | A / B / C | 0.000 / 0.203 / 0.090 | 0.001 / 0.211 / 0.100 | 0.000 / 0.175 / 0.083 |
| 14 | A / B / C | 0.551 / 0.000 / 0.565 | 0.561 / 0.000 / 0.579 | 0.514 / 0.000 / 0.527 |

At the fault instant Screen 2 is within 0.02 pu and always the lower value (loads and
off-nominal taps are left out of the classical model). The same holds for faults at the
middle of lines (simulated at a temporary bus that splits the line): for lines 4–5 and 2–4
in the test, and recorded for eight lines, the differences are 0.006 to 0.018 pu, all with
Screen 2 lower. As machine fluxes decay, the
time-domain dip deepens by up to 0.08 pu within 20 ms; the tool notes this limitation.

**Fault clearing (since 0.3.1).** On the IEEE 14-bus case, the fault at the middle of line
12–13 (site B, 5 MW, trips) now clears: the frequency settles at 60.033 Hz against a hand
estimate of 60.038 Hz. In 0.3.0 the temporary bus stayed at 0 V after clearing and the
frequency settled at 59.521 Hz. All 30 IEEE 14-bus faults (14 buses, 16 line midpoints) and
all 34 IEEE 39-bus line-midpoint faults that exist as lines in the dynamic case complete in
fault mode. If a faulted bus stays below 0.5 pu from 0.5 s after clearing, the event is
reported as not completed.

## 8. Load return from backup (tests/test_dynamics.py)

IEEE 39-bus, trips alone with constant-power loads, fault at bus 16 (730 MW tripped);
with the example return file, DC-A (300 MW) and DC-B (250 MW) come back after 5 s and
half of DC-C's 180 MW after 10 s: 640 MW back, 90 MW stay off.

| Quantity | Hand | Tool |
|---|---|---|
| MW back | 300 + 250 + 0.5 × 180 = 640 | 640 |
| Settled rise (governor droops on the 90 MW that stay off) | 0.2002 × 90/730 = 0.0247 Hz | hand estimate 0.0247 Hz; simulated 0.027 Hz (within 10%) |

The step return pulls the frequency below its settled value and drops the voltage at the
sites (0.043 pu at bus 21 in the default fault-mode example).

## 9. Dashboard site editor (tests/test_dashboard.py)

The page recomputes Screens 1 to 3 in the browser. With the run's own sites it reproduces
the run's Screen 2 trip decisions exactly and its retained voltages to 5 × 10⁻⁵ pu (the
page stores them to four decimals), and Screen 3 exactly. With edited sites (one moved,
one added with a leading power factor and a curve, one trip fraction changed) it equals a
Python run with the same sites file: retained voltages to 1 × 10⁻⁵ pu, every trip decision,
short-circuit MVA, X/R, the instantaneous voltage step, the worst fault, the co-trip table
and the trip sets.

A linear estimate of the post-trip steady-state voltage change was tried for the editor
and rejected: on the example it gave 0.4 to 0.8% where the power flow gives 2.8 to 4.3%,
because generators reach their reactive limits. The editor therefore shows "rerun" for the
power-flow columns.

## 10. Onsite solar and BESS (tests/test_onsite_bess.py)

MW the grid loses with the onsite example (Screen 3):

| Site | Hand | Tool |
|---|---|---|
| DC-A: 300 MW load, 60 MW solar, disconnects | 300 − 60 = 240 | 240 |
| DC-B: 250 MW, BESS stays | 250 | 250 |
| DC-C: 200 MW, trip fraction 0.9, 40 MW solar stays | 0.9 × 200 = 180 | 180 |
| DC-D: 250 MW, BESS charging 50 MW, disconnects | 250 + 50 = 300 | 300 |
| Worst fault (bus 16: DC-A, DC-B, DC-C) | 240 + 250 + 180 = 670 | 670 (Screen 3 and Screen 4) |

Screen 1: the instantaneous voltage step equals (P·R + Q·X) ÷ S_base with P the MW lost, at
every site; a 300 MW site with 100 MW of solar gives the same power-flow voltages as a plain
200 MW site (to 1 × 10⁻⁶ pu).

## 11. BESS frequency response (tests/test_onsite_bess.py)

ANDES ESD1 droop: ΔP = (Δf − deadband) ÷ (R × f0) × rating, charging for over-frequency.
Prototype check: a 300 MW BESS, 5% droop, 36 mHz deadband, settled rise 0.1335 Hz:
(0.1335 − 0.036) ÷ (0.05 × 60) × 300 = 9.75 MW; simulated 9.7 MW.

Test case: onsite example, trip mode, constant-power loads, 670 MW lost, grid BESS 500 MW and
DC-B's 100 MW BESS, both at 2% droop:

| Quantity | Hand | Tool |
|---|---|---|
| BESS output at the end, from the droop at the simulated settled frequency (60.172 Hz) | −68.06 MW | −68.06 MW (test tolerance 0.5 MW) |
| Settled frequency with BESS (governors + BESS droop and deadband) | 60.166 Hz | 60.172 Hz (within 5%) |
| Settled frequency without BESS response | 60.184 Hz | 60.191 Hz (within 5%) |
| Settled rise lowered by the BESS | 18 mHz | 19 mHz (test tolerance 25%) |

The settled-frequency hand estimate solves Σ min(gain × max(Δf − deadband, 0), range) = ΔP
piece by piece; it is tested on its own with hand values (deadband not reached, BESS at its
limit, not enough range).

## 12. Dashboard theme switch and rerun box (tests/test_onsite_bess.py)

In a real browser: Auto follows the device's light or dark setting, Light and Dark override
it, and the choice is kept after a reload. Editing a site shows the *Rerun needed* box with the
command; *Copy command* copies it. With onsite generation, the page's Screens 1 to 3 equal a
Python run with the same edited sites (MW lost, instantaneous voltage step, worst fault and
trip sets).

## Issues found and fixed while building Screens 3 and 4

- ANDES reads the reactive-limit and load-model settings only when it creates the models;
  changing them afterwards had no effect (the power flow ignored reactive limits and
  differed from Screen 1 by 0.15 pu). They are now passed at load time.
- Governor set points are known only after the dynamic initialization, so the hand
  estimate is computed after it (it was reporting "not available").
- ANDES's `Toggler` is another name for `Toggle`, so pre-existing events were counted twice.
- A simulation whose initialization failed still ran to the end; it is now reported as not
  completed, with the reason.
- Ties for the worst fault are broken by the deepest average dip instead of bus order.

## Not yet verified

- BESS frequency response against a detailed battery model or field data (the ESD1 model with
  ANDES example values is generic).

- Retained voltages against a commercial short-circuit program (planned: ETAP model of
  the IEEE 39-bus case).
- Large utility cases (thousands of buses) for run time.
