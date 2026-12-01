# Existing CAN Log Assessment

Assessment date: 26 October 2026

**Decision:** Existing logs support a reproducible demonstration and a retrospective comparison of timing, counter and payload checks. They do not yet establish a distinct journal-level method or the proposed fault-propagation localization claim. No new CANoe run was needed for this assessment.

## What was actually evaluated

Reprocessed **11 unique original BLF files containing 4,971,324 CAN frame records**. Byte hashes prevent duplicate files from being counted twice, but overlapping frame sequences remain and are explicitly audited below; the frame count is not a count of independent samples. Source logs, existing detector and baseline were left unchanged. All 9 matching earlier result sets were reproduced, including event counts, occurrence counts and first/last observation times. This is a consistency cross-check, not a newly executed independent-parser validation.

The existing offline detector was run unchanged with 5% period tolerance, a one-second observation-gap reset, a three-period missing-stream threshold and baseline payload ranges. The time-indexed scenario oracle was disabled. Comparisons enable subsets of those same rules; no additional model was trained and no threshold was optimized on the fault logs.

## Capture inventory

| Recording | Frames | Span (s) | Gaps >1 s | Timing / counter / payload violations |
|---|---:|---:|---:|---|
| 01_Early_Short_Validation_Capture | 84 | 0.380 | 0 | 0 / 0 / 0 |
| 01_Engine_Timing_20ms | 469,495 | 13001.340 | 1 | 138,085 / 0 / 0 |
| 02_Engine_Counter_Frozen | 1,518,510 | 6902.310 | 0 | 0 / 690,231 / 0 |
| 03_Engine_RPM_7000 | 698,656 | 3175.700 | 0 | 0 / 0 / 317,571 |
| 04_Brake_Timing_Single_Fault | 15,402 | 72.280 | 0 | 500 / 0 / 0 |
| 05_Four_Fault_Types_Sequential | 31,322 | 146.910 | 0 | 1,000 / 1,000 / 1,000 |
| 06_Brake_Timing_Returned_With_Wrong_RPM_Filename | 23,514 | 109.150 | 0 | 500 / 0 / 0 |
| 01_Normal_Training_Baseline | 537,042 | 2441.091 | 0 | 0 / 0 / 0 |
| 02_Normal_Validation_Training_Prefix | 238,284 | 1083.100 | 0 | 0 / 0 / 0 |
| 03_Normal_Short_Training_Prefix | 9,158 | 41.620 | 0 | 0 / 0 / 0 |
| 04_Normal_Long_Log_With_Observation_Gaps | 1,429,857 | 9082.060 | 2 | 0 / 0 / 0 |

Violation counts are repeated rule observations, not independent fault events. A capture span includes silent timeline gaps; span minus gaps is a descriptive coverage estimate, not certified continuous operating time. BLF statistics and recording gaps are retained separately from ECU fault flags.

## Component comparison on the recorded four-fault sequence

The main sequence contains **31,322 frames over 146.910 seconds**. Its source program schedules Engine timing, Brake timing, counter-freeze and RPM-range faults at 20–30, 40–50, 60–70 and 80–90 seconds. These are four sequential scripted episodes in one recording, not four simultaneous faults or independent repeated trials.

| Rule set | Scripted episodes detected | What it misses |
|---|---:|---|
| Timing only | 2/4 | Counter freeze and RPM anomaly |
| Counter only | 1/4 | Both timing faults and RPM anomaly |
| Payload range only | 1/4 | Both timing faults and counter freeze |
| Combined timing + counter + payload | 4/4 | None of these four scripted cases |

This demonstrates complementary functional coverage. It is not evidence of 100% general detection accuracy, superiority over state-of-the-art IDSs, or novel learning. The comparison is an ablation of the existing monitor, not a comparison of separately developed literature methods.

![Component comparison](figures/02_component_comparison.png)

| Fault signature | First violating observation (s) | Matching observations |
|---|---:|---:|
| Engine timing | 20.020242 | 500 |
| Brake timing | 40.020486 | 500 |
| Engine counter frozen | 60.010240 | 1,000 |
| Engine RPM 7000 | 80.000240 | 1,000 |

These are timestamped offline observations. Subtracting nominal schedule boundaries does not measure CANoe processing, UI, or end-to-end detection latency. Inter-arrival intervals may straddle a fault-removal boundary; the scripted comparison explicitly allows 50 ms after that boundary.

![Recorded fault timeline](figures/01_recorded_fault_timeline.png)

## Normal behavior and independence

The training capture contains 537,042 frames over 2441.091 seconds, with no anomaly groups under the existing rules. Its recorded bus-load statistics span 5.29–5.41%. Zero alerts on training data is an in-sample consistency result, not a held-out false-positive rate.

| Normal recording | Exact leading training frames | Entire recording is training prefix? |
|---|---:|---|
| 01_Normal_Training_Baseline (training source itself) | 537,042 | True |
| 02_Normal_Validation_Training_Prefix | 238,284 | True |
| 03_Normal_Short_Training_Prefix | 9,158 | True |
| 04_Normal_Long_Log_With_Observation_Gaps | 537,042 | False |

An exact timestamp/metadata/payload prefix is not an independent validation run. The long normal file also begins with the entire training sequence, so counting its full contents as an independent holdout would be incorrect. It has observation gaps and should not be treated as uninterrupted driving evidence.

**Additional useful evidence already available:** after excluding the 537,042 shared training-prefix frames from the long normal file, the remaining **892,815 frames** produced **0 anomaly groups**. The suffix covers about **67.64 minutes** after subtracting its large global gaps. Two gap episodes are retained as one aggregated coverage-rule group. This is a retrospective temporal-continuation check on records outside the baseline source file. It is useful engineering evidence, but independent-run provenance, new operating scenarios and prospective threshold calibration have not been established.

![Normal timing variation](figures/03_normal_timing_variation.png)

The separate timing-tolerance table describes behavior at 0.1%, 0.5%, 1%, 2%, 5% and 10% tolerances. It is exploratory sensitivity analysis, not validation-based threshold selection. Do not choose the best-looking threshold from the test faults and report it as held-out performance.

## Evidence corrections

- The returned file historically named Fault_EngineRPM_7000.blf corresponds to the Brake timing signature. The canonical evidence name correctly identifies this; a separate true Engine RPM 7000 capture exists and was evaluated here.
- The four-fault recording demonstrates sequential, not simultaneous, injection.
- Expected ECU labels are derived from the CAN ID ownership map. This is not authenticated physical sender identification or a measured root-origin localization accuracy.
- Current payload limits describe the provided simulation: Engine RPM 900–2500, temperature 85 C and speed 0–50 km/h. An RPM of 7000 is outside this learned scenario, not a universally impossible automotive value.
- The recorded Dashboard message contains a warning-lamp bit; it does not provide the wheel-speed-to-displayed-speed dependency needed by the proposed propagation experiment. Body and Dashboard signals have little or no variation in the reviewed baseline.

## Strongest defensible paper direction

**Current evidence supports:** a reproducible CANoe case study showing that complementary timing, counter and payload checks cover different fault manifestations, with explicit recording-gap handling and dataset-leakage checks.

**Candidate title:** “A Reproducible Evaluation of Timing, Counter and Payload Checks for ECU Behavioral Monitoring in CANoe.” This is an engineering evaluation scope; publication novelty has not been established.

**Defensible result wording:** “On a recorded four-episode scripted CANoe sequence, the combined rule monitor identified all four expected fault signatures, while timing-only checks identified the two timing episodes. Evaluation of the normal recordings revealed exact training-prefix reuse in two nominal validation captures, limiting claims about generalization.”

The mathematical fact that combining relevant rules covers more types of faults is expected. It should not be promoted as a new scientific discovery. A journal submission needs a further distinct methodological or benchmark contribution and relevant published-method comparisons.

## What can be done without collecting anything else

1. Use the recomputed tables and figures as the baseline evaluation section.
2. Document training-prefix leakage, the mislabeled recording and observation gaps transparently.
3. Compare any future proposed detector offline against these exact versioned recordings.
4. Preserve the current sequential recordings as regression tests; avoid multiplying their frames into fictitious independent trials.

## Additional evidence only if pursuing the proposed localization claim

| Missing claim | Minimum targeted evidence |
|---|---|
| Independent false-alarm behavior | One genuinely new, provenance-recorded normal run with legitimate scenario variations; more runs for statistical estimates |
| Upstream origin versus downstream symptom | Add an actual receiving/transforming Dashboard data path and record upstream and downstream faults separately |
| Local fault versus congestion | Controlled background-load changes, plus local faults under those loads, with independent ground-truth labels |
| Robustness/generalization | Independent repeats and held-out severities or scenarios; report uncertainty by run |
| Physical hardware performance | Real ESP32/interface measurements; existing simulation traces cannot establish this |

No single arbitrary duration guarantees publication-quality evidence. Choose additional runs around the precise claim and observed variability, not a fixed 150-second requirement.

## Reproducibility

See assessment_summary.json for source hashes and counts, recomputed/*/result.json for full results, scripted_episode_comparison.csv for the four-episode benchmark, and deliverable_hashes.json for generated-file integrity. The analysis script is included. Original BLFs remain outside the output bundle.

Prior source-schedule and evidence review: [Review conclusions](../../Evidence/04_Analysis_and_Report/Reviewed_CANoe_Results/Review_Conclusions.json). Source programs: [Multi_Fault.can](../../Evidence/02_Earlier_CANoe_Demos/Project_Files/Combined_Demo_CAPL/Multi_Fault.can) and [Single_Fault.can](../../Evidence/02_Earlier_CANoe_Demos/Project_Files/Combined_Demo_CAPL/Single_Fault.can).

Related-work anchors (already checked in this chat): [CIDS, 2016](https://www.usenix.org/conference/usenixsecurity16/technical-sessions/presentation/cho); [IVN cause-and-effect fault detection, 2018](https://www.scitepress.org/PublishedPapers/2018/67926/); [CADD, 2024](https://raid2024.github.io/papers/raid2024-5.pdf). This is not an exhaustive novelty search.
