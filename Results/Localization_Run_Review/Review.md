# Recorded ECU localization test: review

26 October 2026

**Result: both supplied recordings contain the version-2 Brake-to-Dashboard dependency and support all four expected diagnostic cases, followed by recovery. This completes the first targeted functional localization recording check.**

| Recording | CAN frames | Last measurement timestamp | Version-2 Dashboard frames |
|---|---:|---:|---:|
| Localization.blf | 10,765 | 102.410248 s | 1,024 |
| Localizationfast.blf | 1,619,886 | 14730.790248 s | 147,307 |

**Overlap correction:** all 10,765 frames of Localization.blf exactly match the leading frames of Localizationfast.blf, including integer timestamps, metadata and payloads. These files must not be counted as independent repetitions. There are 1,619,886 nonduplicated frame records across the pair. The longer file adds normal continuation after the same scripted test.

All durations refer to CAN measurement time. The name “fast” does not establish elapsed wall-clock time or real-time processing speed. Both source files were preserved as ordinary copies under Evidence/03_CAN_Logs/Localization_v2.

## Diagnosis and recovery

The packaged traffic-only offline observer gives the same transition sequence for both recordings. It never reads the injection schedule. The schedule is used separately here to check whether the expected test cases occurred.

| Scripted condition | Confirmed diagnosis | Offline confirmation (s) | Normal recovery (s) |
|---|---|---:|---:|
| Brake-origin fault | Brake data path: probable origin; Dashboard downstream effect | 10.10524 | 20.20524 |
| Dashboard-origin fault | Dashboard processing/output: probable origin | 30.10524 | 40.20524 |
| Conflicting faults | Conflicting evidence: multiple causes or unresolved | 50.00524 | 55.20524 |
| Brake input missing | Missing/stale input: unresolved cause | 65.10524 | 70.20524 |

This confirms two positive origin diagnoses and two appropriate unresolved outcomes in the shared sequence. Do not describe unresolved cases as successful identification of a specific faulty ECU. Four scripted conditions duplicated across overlapping files do not provide a general 100% localization-accuracy estimate.

The times above are reconstructed observer decisions from recorded traffic. They do not measure native CAPL execution time, Write-window latency or end-to-end hardware response. The raw BLFs alone do not prove that the live LocalizationMonitor node displayed those exact decisions.

## Recorded dependency evidence

| Phase | Example time (s) | Matched Brake speed | Dashboard speed | Input valid | Meaning |
|---|---:|---:|---:|---:|---|
| Brake-origin fault | 10.005248 | 200 | 200 | 1 | Brake_origin |
| Dashboard-origin fault | 30.005244 | 2 | 200 | 1 | Dashboard_origin |
| Conflicting faults | 50.005242 | 200 | 150 | 1 | conflicting |
| Brake input missing | 65.105246 | unavailable | 65535 | 0 | invalid_or_stale |

Examples above are the first matching evidence for each condition. The receiver can legitimately forward its last pre-fault input at a phase boundary; confirmation also waits for the specified persistence. Full raw examples are retained in raw_dependency_examples.csv.

## Data integrity and scope

- Every frame in both recordings was decoded independently with python-can and matched against the integer-timestamp reader: identifier, channel, format, direction, DLC, remote flag and payload. Epoch-float timestamp comparison allowed at most 600 ns.
- All observed Dashboard frames use layout version 2. This addresses the earlier lack of recorded Dashboard input-reference and displayed-speed evidence.
- All observed Brake counter transitions advance by one modulo 256, including across the intentional silence interval. No counter violations were found.
- CAN statistics report zero summed error-frame/overload counts. This is recorded simulation evidence, not proof about a physical bus.
- The short file is an exact timestamp-and-frame prefix of the long file. Additional repeated normal simulation time in the fast capture is useful stability evidence but is not an independent repetition, new operating scenario or physical-vehicle validation.
- The 0..50 km/h envelope is specific to the learned project scenario. Speed 200 is outside that envelope, not universally impossible.
- Probable origins refer to expected ECU data paths. The frames do not authenticate physical senders, establish malicious intent or exclude coordinated manipulations.
- Native target source/compiled files and live observer output were not supplied with these BLFs. The record confirms observed message behavior and offline diagnostic reproducibility.

## Implication for the paper

The evidence now supports a functional demonstration of dependency-aware discrimination between an abnormal upstream input that is faithfully propagated and a locally inconsistent downstream output. It also supports explicit abstention for conflicting or missing evidence.

Suggested measured-results wording: “A recorded CANoe dependency test reproduced the expected diagnostic sequence for upstream Brake data corruption, downstream Dashboard output corruption, conflicting observations and missing input. Offline replay distinguished the two attributable data-path cases and declined single-source attribution for the unresolved cases, with normal recovery following each condition. A longer capture containing the identical test prefix remained in the normal diagnostic state after recovery.”

This is an important improvement over message-ID lookup, but a distinct journal contribution still requires positioning against prior dependency/model-based diagnosis and broader evaluation. Do not claim general localization accuracy or physical ECU identification from this fixed two-node dependency test.

No repeat of this basic 80-second sequence is needed to establish its functional behavior. If further work is authorized, the useful next step is to vary fault severity, legitimate signal trajectories, input delay and background load, while retaining these recordings as regression evidence.

## Files

- Review_Summary.json: all counts, reader checks and source hashes.
- Localization/ and Localizationfast/: original offline outputs, verified cases and per-recording audits.
- raw_dependency_examples.csv: actual decoded parent/child examples.
- review_recordings.py: audit code. Original BLFs are preserved separately and not modified.
