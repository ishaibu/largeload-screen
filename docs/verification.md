# Verification record

Development release 0.1.0.dev0. Every check below runs in the test suite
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

Also checked: radial network (zero retained voltage beyond the fault), bus-tie
switch merging, machine-rating base conversion, IBRs excluded as sources, and the
ride-through time rule.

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
off-nominal taps are left out of the classical model). As machine fluxes decay, the
time-domain dip deepens by up to 0.08 pu within 20 ms; the tool notes this limitation.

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

- Retained voltages against a commercial short-circuit program (planned: ETAP model of
  the IEEE 39-bus case).
- Large utility cases (thousands of buses) for run time.
