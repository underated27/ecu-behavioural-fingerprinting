# Offline localization method comparison

26 October 2026

**Main finding:** dependency-aware localization avoids blaming Dashboard for faithfully forwarded abnormal Brake data. However, a simple upstream-first heuristic also gets the two single-origin cases right. The present recording therefore demonstrates a benefit over naive owner mapping, not general superiority over simple alternatives.

## Study and fairness

Used the first 80 measurement seconds of the existing Localization.blf once: **8,298 recorded frames**. Localizationfast.blf has an identical prefix and is not another trial. No frames were modified and no synthetic fault was added to the recorded comparison.

All methods use the same scenario speed envelope (0..50 km/h), version-2 schema checks, invalid-input/age checks and missing-stream watchdog. Positive attributions need two Dashboard observations; recovery to NORMAL needs three. Unresolved conditions are immediate. A fixed 0.5-second guard after each scheduled boundary is applied equally when scoring steady-state output; transition times are retained separately.

The dependency observer is imported unchanged from the validated package. Its complete state-transition list exactly reproduces the prior recording review. The declared injection plan is used only for scoring after decisions have been made.

## Methods

1. **Independent checks + owner mapping:** check the latest Brake speed and Dashboard speed separately against their normal envelopes; interpret flagged stream owners as candidate origins. Both may be selected. This is intentionally the direct anomaly-to-owner strategy, not a claim that independent range checks themselves perform causal localization.
2. **Upstream-first heuristic:** use the same independent checks, but when both are abnormal always select Brake as the known upstream node. It knows the graph direction but performs no source-counter/time matching or forwarding-consistency test.
3. **Dependency-aware observer:** match the recent Brake input by source counter and age, check exact forwarding, then select Brake, Dashboard, or an unresolved outcome. Its state 4 is abstention, not a positive two-ECU diagnosis.

These are engineering baselines and a component comparison. They are not reproduced state-of-the-art literature methods.

## Recorded case outcomes

| Scripted condition | Independent + owner mapping | Upstream-first | Dependency-aware |
|---|---|---|---|
| Brake 200, Dashboard faithfully 200 | Brake + Dashboard | Brake | Brake |
| Brake normal, Dashboard 200 | Dashboard | Dashboard | Dashboard |
| Brake 200, Dashboard 150 | Brake + Dashboard | Brake | Unresolved conflict |
| Brake input unavailable | Unresolved input | Unresolved input | Unresolved input |

In the first row Dashboard transmits bad data but correctly performs its forwarding function. Selecting Dashboard as an additional fault origin is downstream over-attribution; detecting its bad data is not itself a false alarm.

In the third row both programs are deliberately manipulated in the declared test plan. Independent owner selection happens to match that injected two-node set. The dependency observer conservatively refuses a definite origin set because the observed contradiction does not establish its unique physical cause. This abstention must not be scored as successful identification of both faults.

## Counts, with denominators

| Measure | Independent + owner mapping | Upstream-first | Dependency-aware |
|---|---:|---:|---:|
| Exact owner set on two single-origin cases | 1/2 | 2/2 | 2/2 |
| Extra Dashboard selection in one propagation case | 1/1 | 0/1 | 0/1 |
| Cases returning an origin set, among three complete-data fault cases | 3/3 | 3/3 | 2/3 |
| Exact declared injected set, among those three cases | 2/3 | 2/3 | 2/3, plus one abstention |
| Exact set when an origin set is returned | 2/3 | 2/3 | 2/2 |
| Origin-set outputs across all four scripted conditions | 3/4 | 3/4 | 2/4 |
| Origin attributions on scored normal Dashboard snapshots | 0/475 | 0/475 | 0/475 |

These are descriptive counts on one scripted sequence. The normal snapshots are temporally correlated and exclude fixed transition guards. They do not establish independent false-positive performance. The two single-origin cases are not a sample large enough for a general localization-accuracy claim.

## What the comparison actually supports

- Dependency reasoning prevents naive blame of a correctly forwarding downstream ECU in the recorded propagation case.
- More conservative attribution reduces the number of situations with a definite origin set. That is a coverage trade-off, not automatically better overall accuracy.
- The simple upstream-first rule is equally correct on both recorded single-origin cases. The existing data does not show that source-counter/age matching is necessary to solve those two particular cases.
- The dependency observer explicitly handles contradictory input/output and missing evidence without forcing a single origin.
- The current recorded conflict case is not an example where the dependency method positively localizes both faults better than independent checks.

## Suitable paper wording

“On the recorded upstream-propagation case, independent anomaly-to-owner mapping selected both Brake and Dashboard, whereas dependency-aware reasoning selected the Brake data path and treated Dashboard as affected downstream. An upstream-first heuristic achieved the same single-origin decisions on this sequence. Dependency-aware reasoning additionally withheld a definite origin set under conflicting evidence, reducing attribution coverage. These results are functional observations from one scripted test, rather than a general accuracy estimate.”

## Most informative next experiment, if extending the evidence

Record a Dashboard-only corruption that stays **inside 0..50 km/h**, for example changing a valid input speed of 20 to an output of 25. Independent ranges and upstream-first would see both values inside their envelopes; forwarding consistency can still identify a downstream mismatch. This behavior passed a separate software unit check but **has not been demonstrated by the current real recording**, and is excluded from all recorded-study counts above.

Other useful tests are legitimate variable forwarding delays, stale-but-plausible references and independently varied repetitions. These test whether input matching adds value beyond a simple priority rule. They improve validation; they do not by themselves establish novelty over existing dependency/model-based diagnosis research.

## Reproducibility

Comparison_Summary.json contains hashes, definitions and results. per_case_comparison.csv contains one row per method/case. dashboard_decisions_80s.csv retains every Dashboard decision, including excluded transition observations. The three transition files retain temporal behavior. compare_methods.py includes six separate logic checks; those checks are excluded from recorded metrics. The original recordings and deployed CAPL programs were not changed.
