# Methodology

1. Inventory CAN streams and decode their signals using the experiment's DBC.
2. Build a normal profile from the baseline recording. Preserve nominal periods, timestamp jitter, counter progression, observed signal ranges and structural expectations.
3. Apply fixed checks to received frames. The timing residual is `abs(delta_t - T) / T`; a residual above `0.05` violates the operational policy. Rolling-counter advancement must equal one modulo 256. Ranges describe this simulation's profile, not universal vehicle safety limits.
4. Retain rule-level evidence and recovery transitions. Treat whole-capture gaps as unknown coverage rather than asserting an ECU failure. Missing-stream inference needs other observed traffic to advance time.
5. In the separate version-2 experiment, match each Dashboard report to exactly one recent Brake input using source counter and age. The history contains 64 Brake frames. Reported input age must be at most 100 ms, actual matched age at most 102 ms, and age disagreement at most 2 ms.
6. Check the known identity-forwarding relation. A correctly forwarded abnormal input supports a probable Brake data-path origin; inconsistency with a valid normal input supports a probable Dashboard output origin. Invalid, ambiguous, stale or conflicting evidence causes an unresolved result.
7. Confirm an origin after two consistent child reports and recover after three normal reports. Evaluate on declared case windows only after replay decisions have been generated; injection labels must not drive detector decisions.
8. Compare feature coverage and attribution policies with explicit denominators. Report exact matches and attribution coverage together.

Implementation: `CANoe_Localization_v2/Protocol_and_Diagnosis.md`, CAPL sources and Python replay. Recorded interpretation: `Results/Localization_Method_Comparison/Comparison.md`.
