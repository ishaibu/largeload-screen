# Limits and when to escalate

LargeLoad-Screen answers one question early and cheaply: **where could large loads drop
off the grid together, and how big would that be?** It does not decide whether a load can
connect. This page lists what each screen leaves out, and the results that should send a
case to a detailed study.

All thresholds below are the user's own. The tool ships no "official" limit. Requirements
for large computational loads are still being developed by NERC, FERC and individual
transmission owners; use the values your transmission owner or reliability coordinator
specifies, and check their current status.

## What each screen leaves out

| Screen | Simplification | Effect on the result |
|---|---|---|
| All | Test-system or assumed machine data (reported in the notes) | Results can be off by much more than the screens' own error. Replace assumed data first. |
| 1. Site strength | Post-trip power flow holds transformer taps and switched shunts fixed; reactive limits are enforced | Shows the voltage change before slow controls act. Taps and shunts usually reduce it over the following minutes. |
| 1. Site strength | No standard short-circuit-ratio threshold exists for loads | The load SCR is shown for context and is never flagged. |
| 2. Fault-dip exposure | Classical model: 1.0 pu pre-fault voltage, sub-transient machine reactances, loads and line charging ignored, nominal transformer ratios, IBRs contribute no fault current | Conservative at the fault instant (lower dips than the time-domain check by up to 0.02 pu), but the dip can **deepen** as machine fluxes decay: up to 0.08 pu after 20 ms in the IEEE 14-bus check. |
| 2. Fault-dip exposure | Three-phase bolted faults at buses and at chosen points along lines (50% by default) | Unbalanced faults (more common, usually shallower dips on some phases) are not screened; the deepest dip along a line can lie between the points screened. |
| 2. Fault-dip exposure | One clearing time for every fault; ride-through curves read as steps between the points given | Backup clearing and breaker failure are not modeled; a curve is only as good as its points. |
| 3. Common-mode trip | MW from Screen 2's trip decisions, at full site demand | Inherits all Screen 2 limits. Real demand varies hour to hour. |
| 4. Load-loss dynamics | The fault is cleared without disconnecting equipment | Post-fault network is stronger than after a real line trip. |
| 4. Load-loss dynamics | Site demand modeled like other loads (constant impedance by default); demand comes back from backup as one step after the delay you give | Ride-through behavior inside the site (UPS controls, staged reconnection, ramping back) is not simulated; one step is the fastest, harshest return. |
| 1, 3, 4 | Onsite solar and BESS at a fixed output for the studied hour, unity power factor, going off with the site or staying on as you set | Results hold for that hour only; output that changes with irradiance or charging schedules changes the MW lost. Without droop they are modeled as negative load (no inverter dynamics or fault current). |
| 4. Load-loss dynamics | BESS frequency response: generic ANDES ESD1 model, over-frequency only, state of charge not limiting, no battery fault current | Shows the order of magnitude of a battery's help after a load loss, not a specific product's response; under-frequency support (for example when demand comes back) is not modeled. |
| Dashboard editor | Screens 1 to 3 only, flat pre-fault voltage, networks up to 300 buses | Screen 4 and the power-flow values of Screen 1 need a rerun with the edited sites file. |
| 4. Load-loss dynamics | Only models ANDES supports; generators without a dynamic model are held at fixed output (reported) | Frequency response may be optimistic or pessimistic depending on what is missing. |
| 4. Load-loss dynamics | Built-in IEEE 39-bus dynamic case has its own load and dispatch | Use it to learn the tool, not to compare numbers with Screens 1–3 exactly. |
| Not screened | Oscillations from fluctuating computing load, harmonics, sub-synchronous interaction, protection coordination, thermal limits | Outside the scope of this tool. |

## When to escalate to a detailed study

Escalate a case when **any** of these is true:

1. **A common-mode loss exceeds your planning criterion.** Screen 3's worst fault, or any
   fault in its "over limit" list, trips more MW than the largest loss your system plans for.
   Next step: dynamic stability study on the full interconnection model with the real
   frequency-response data, and a review of the sites' ride-through requirements.
2. **A site is close to its threshold.** Retained voltage within about 0.1 pu above the
   site's threshold (amber in the dashboard: a dip 0.1 pu deeper would trip it). The classical dip can deepen during the fault.
   Next step: time-domain or EMT simulation of those faults with the site's actual
   ride-through settings.
3. **Screen 1 flags a site.** The post-trip voltage change exceeds your "flag" limit.
   Next step: steady-state contingency analysis with taps, switched shunts and voltage
   control, and a check against your voltage criteria.
4. **Screen 4 shows high voltages or did not complete.** The highest bus voltage after
   clearing or at the end exceeds equipment or planning limits, the rotor-angle spread
   is large, or the simulation did not initialize or stopped early.
   Next step: full dynamic study with validated models; for weak-grid or power-electronic
   interactions, an EMT study.
5. **The data are assumed.** The notes report assumed sub-transient reactances or
   ratings, unconverted elements in a PSS/E case, or a failed power-flow comparison in
   `check`. Correct the data and re-run before drawing any conclusion.
6. **Fast clearing is what saves a site.** If a site rides through only because the
   assumed clearing time is shorter than its ride-through time, confirm the actual
   clearing times, including backup and breaker-failure clearing, at the nearby buses.

7. **Demand coming back causes a large dip.** With `return_delay_s` set, the frequency falls
   below nominal or the voltage drop on return exceeds your limits.
   Next step: coordinate the sites' reconnection (staggered or ramped return) and study it
   with the sites' actual controls.

8. **The result depends on onsite generation or a battery.** The MW lost changes with
   whether the onsite solar and BESS disconnect with the site, or a BESS's frequency response
   is what keeps the frequency within your limits.
   Next step: confirm the site's actual behavior on a trip (protection and transfer scheme)
   and study the battery with its manufacturer model and controls.

## What a clean result means

A result with no flags, no near-threshold sites and a common-mode loss within your
criterion means the screen found **nothing that needs a closer look at this stage**, for
the data and settings used. It is not a finding that the load can connect, and it does not
show compliance with any standard or requirement.
