# Behavioural Fingerprinting for Automotive CAN Networks

**Explainable ECU stream monitoring, anomaly detection and probable fault localization using CANoe, CAPL and Python.**

This research project profiles expected message timing, rolling-counter progression, decoded signal values and payload structure. A separate dependency observer checks whether a Dashboard ECU faithfully forwards a recently observed Brake input. The repository preserves implementation files, recorded CAN traffic, analysis outputs and demonstration evidence.

> **Research scope:** ECU identification means mapping an observed message stream to its configured logical owner. The project evaluates simulated CANoe scenarios; it does not authenticate a physical transmitter or establish vehicle-wide detection accuracy.

## Start here

| Goal | Entry point |
|---|---|
| Understand the implementation | [Methodology](docs/METHODOLOGY.md) |
| Run the offline detector | [Python quick start](#python-quick-start) |
| Set up the four-ECU CANoe demonstration | [Panel package instructions](CANoe_Panel_Demo/START_HERE.txt) |
| Run the Brake → Dashboard localization experiment | [Localization setup](CANoe_Localization_v2/START_HERE.txt) |
| Inspect the recorded comparison | [Comparison and denominators](Results/Localization_Method_Comparison/Comparison.md) |
| Browse project evidence | [Evidence index](Evidence/00_Evidence_Index.html) — open locally after cloning |
| Understand data provenance and reproduce results | [Reproducibility guide](docs/REPRODUCIBILITY.md) |
| Find the research documents | [Paper](Paper/) · [Presentation](Presentation/) · [Reports](output/) |

## System overview

The original experiment uses Classical CAN on CAN1 at **500 kbit/s**, with four logical transmitting ECUs and a receiving monitor.

| Expected ECU owner | CAN ID | Nominal period | Payload |
|---|---|---|---|
| Engine | `0x100` | 10 ms | 8 bytes |
| Brake | `0x120` | 10 ms | 8 bytes |
| Body | `0x140` | 100 ms | 8 bytes |
| Dashboard | `0x200` | 100 ms | 8 bytes |

A behavioural fingerprint is a profile of the expected behaviour of one message stream. For example, EngineStatus normally arrives every 10 ms, advances its counter by one modulo 256 and follows the configured signal profile. A deviation produces an explainable rule alert.

The localization extension uses a **version-2 Dashboard payload**, adding displayed speed, the referenced Brake counter, input validity, input age and a layout version. Keep the original and version-2 databases separate.

## CANoe demonstration

![Four ECU streams and monitoring panel](Evidence/01_Latest_Panel_Demo/Selected_Video_Frames/01_All_Four_ECUs_Normal.png)

Actual project capture. Additional screenshots and fault demonstrations are retained in `Evidence/`.

## Implemented features

- Timing checks against a fixed engineering tolerance of 5%.
- Engine and Brake counter continuity, including valid `255 → 0` wraparound.
- Decoded signal-range and message-structure checks.
- Live panel demonstrations of adjacent signal jumps and reserved-bit violations.
- Missing-stream handling that distinguishes observation gaps from supported ECU fault evidence.
- Receiver-input matching using source counter, age agreement and a unique recent parent candidate.
- Explicit normal, probable-origin and unresolved outcomes with confirmation and recovery rules.
- Offline replay tools and comparison of independent owner mapping, upstream-first and dependency-aware policies.

## Python quick start

The core detector and localization replay use the Python standard library. Use **Python 3.10 or later**. CANoe is needed only for the Windows simulation and native CAPL workflow.

```sh
git clone https://github.com/underated27/ecu-behavioural-fingerprinting.git
cd ecu-behavioural-fingerprinting
python3 -m unittest discover -s ECU_Detector/tests -v

# Analyze recorded traffic using the supplied baseline.
python3 ECU_Detector/ecu_detector.py \
  --input Logs/Normal_CAN_Traffic.blf \
  --output run-results/normal

# Replay the localization recording; use contents/schema rather than filename
# alone when identifying the short and long captures.
python3 CANoe_Localization_v2/03_Tools/evaluate_localization.py \
  --input Localization.blf \
  --output run-results/localization
```

For logs containing both Tx and Rx observations, use the localization tool's `--direction Tx` or `--direction Rx` option to select a canonical direction. Avoid counting duplicated observations twice.

For the labelled four-dataset batch:

```sh
python3 ECU_Detector/evaluate.py --logs-dir Logs --output run-results/batch
```

See [reproducibility](docs/REPRODUCIBILITY.md) for the comparison workflow and evidence boundaries.

## Recorded findings

### Complementary anomaly detection

On the archived sequence containing **four scripted fault episodes**:

| Feature set | Episodes detected |
|---|---:|
| Timing only | 2 / 4 |
| Counter only | 1 / 4 |
| Range only | 1 / 4 |
| Combined | 4 / 4 |

These are episode-coverage counts in a controlled functional test, not a general 100% detection-accuracy claim. The normal baseline contains **537,042 frames**. A later normal continuation suffix contains **892,815 frames** with no anomaly groups under the fixed rules; it is a continuation rather than an independent operating-distribution test.

### Probable fault localization

| Scripted condition | Independent owner mapping | Upstream-first | Dependency-aware |
|---|---|---|---|
| Brake 200 → Dashboard 200 | Brake + Dashboard | Brake | Brake |
| Normal Brake → Dashboard 200 | Dashboard | Dashboard | Dashboard |
| Brake 200 → Dashboard 150 | Brake + Dashboard | Brake | Unresolved conflict |
| Brake input unavailable | Unresolved input | Unresolved input | Unresolved input |

Speeds are in km/h. Both programs are manipulated in the conflict case; the dependency observer's unresolved output is an abstention, not successful identification of both faults.

The comparison uses **8,298 frames** from one 0–80 s scoring window. Upstream-first and dependency-aware both match the two single-origin cases. Across three complete-data fault cases, all three policies have **2/3 exact matches**, while the dependency observer returns an attribution in **2/3** cases. The recorded evidence therefore does **not** establish an accuracy advantage over upstream-first. [Full comparison](Results/Localization_Method_Comparison/Comparison.md).

## Repository layout

```text
CANoe_Panel_Demo/       Four ECU programs, receiving monitor, DBC and panel bindings
CANoe_Localization_v2/  Dependency protocol, CAPL nodes, DBC and offline replay
ECU_Detector/          Offline BLF/CSV detector, baseline, batch evaluation and tests
CANoe_Write_Monitor/   Earlier live-monitor and replay demonstrations
CANoe_Quick_Run/       Earlier quick-run package
Logs/                 Compatible log entry points
Evidence/             Screenshots, raw CAN captures, software checks and evidence index
Results/              Recorded analyses, comparisons and provenance records
Simulation_Validation/ Host/synthetic validation tools and outputs
Paper/                Project-authored manuscript drafts and literature metadata
Presentation/         Presentation and Canva link
Archives/             Earlier project materials retained for provenance
output/               Project reports
.github/workflows/    Automated Python checks
```

## Videos and source inventory

Large original demonstration videos are distributed as a [release download](https://github.com/underated27/ecu-behavioural-fingerprinting/releases/tag/v0.1.0-research-snapshot). Extract the video archive **into the repository root** to restore the evidence index's relative video paths.

[Source inventory](docs/SOURCE_INVENTORY.csv) records every file discovered in the original folder and whether it was included, placed in the release archive or omitted. Temporary builds, caches, lock files, duplicate ZIP transfer packages and third-party research PDFs are omitted from the Git history. Project-authored documents, archived results and implementation assets are retained. Symlink targets are materialized to make the package portable.

## Limitations and next work

- A small scripted simulation and one known forwarding relation do not establish general intrusion-detection or root-cause performance.
- CAN IDs and source metadata are unauthenticated; coordinated manipulation can defeat consistency checks.
- Overlapping recordings and temporally correlated snapshots are not independent trials.
- The recorded data does not yet demonstrate the proposed in-range mismatch of Brake 20 → Dashboard 25 km/h with valid provenance.
- Hardware execution cost, physical-bus identity and end-to-end detection latency remain unmeasured.
- Historical setup notes describe what was available when each package was prepared. Consult later recorded reviews and source manifests for subsequent evidence; do not interpret earlier synthetic checks as CANoe measurements.

## Authors and use

Project contributors: **Harris Mohammed and Satyam**. Academic guide: **Dr. Arun M**, VIT, Vellore.

This is a research implementation. Manuscripts are drafts unless their individual metadata establishes publication. No publication acceptance, DOI or open-source licence is implied. See [rights notice](LICENSE_NOTICE.md) and [contribution guidance](CONTRIBUTING.md).
