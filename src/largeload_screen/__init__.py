"""LargeLoad-Screen: interconnection screening for large loads such as data centers.

Screens in this release:
    1. Site strength: short-circuit level, X/R, short-circuit ratio of the load,
       voltage sensitivity (dV/dP, dV/dQ) and the voltage step when the site trips.
    2. Fault-dip exposure: the voltage each site retains during a three-phase
       fault at every bus, compared with the site's ride-through threshold.
    3. Common-mode trip: the MW that one fault can trip across several sites.
    4. Load-loss dynamics: a time-domain simulation (ANDES) of the worst event:
       frequency rise, rate of change of frequency and overvoltages.

These are screening calculations. They show where to look; they do not replace
detailed dynamic or electromagnetic transient (EMT) studies.
"""

__version__ = "0.1.0.dev0"

from .errors import InputError  # noqa: F401
