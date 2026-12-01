# Brake-to-Dashboard localization experiment, version 2

The existing network is retained. The new dependency uses standard Classical CAN
IDs 0x120 and 0x200 on CAN1. Both messages have DLC 8. All multibyte values are
unsigned and little-endian. The monitor is an independent receiving-only node.

## Message layouts

BrakeStatus 0x120 keeps the existing layout: BrakeApplied in byte 0 bit 0,
VehicleSpeed in bytes 1-2, and BrakeCounter in byte 4. Its nominal period is 10 ms.

DashboardStatus 0x200 is changed to the following layout, nominally every 100 ms:

| Bytes | Field | Meaning |
|---|---|---|
| 0 bit 0 | WarningLamp | 1 when input is invalid/stale |
| 1-2 | DisplayedSpeed | Forwarded speed; 65535 is the invalid-input sentinel |
| 3 | SourceBrakeCounter | Counter from the actual received Brake input |
| 4 bit 0 | InputValid | 1 only if a valid Brake frame was received within 100 ms |
| 5-6 | InputAgeMs | Integer milliseconds since receipt; saturates at 65535 |
| 7 | LayoutVersion | Must equal 2 |

InputAgeMs is calculated at Dashboard transmission request. The observer permits
up to 2 ms of discrepancy with observed parent/child receipt timestamps to allow
integer encoding and small transmission/delivery differences. This allowance is
provisional and must be reviewed on the target setup. A 105-ms first Dashboard
timer expiry avoids simultaneous nominal timer expiry with the 10-ms Brake task.

The observer stores 64 recent Brake frames. A child must match exactly one frame
by counter, age and recency. Counter wrap therefore does not require a trusted
global sequence number; matching is restricted to at most 102 ms. A repeated
counter can still be matched if its timestamp distinguishes it; if multiple
parents fit, the observer declines attribution. The counter/age metadata is
untrusted network evidence, not authentication.

## Diagnostic decisions

| State | Label | Evidence |
|---|---|---|
| 0 | WAITING | Initial state |
| 1 | NORMAL | Fresh unique parent; speed in envelope; exact forwarding |
| 2 | BRAKE DATA PATH, probable origin | Parent outside envelope; output follows parent |
| 3 | DASHBOARD OUTPUT, probable origin | Parent inside envelope; output differs |
| 4 | MULTIPLE OR UNRESOLVED | Parent outside envelope and output differs |
| 5 | INPUT REFERENCE UNRESOLVED | Invalid/stale input, no match, or ambiguous match |
| 6 | COVERAGE UNRESOLVED | Required streams unavailable; cause unproven |
| 7 | SCHEMA UNRESOLVED | Invalid DLC/type/validity flag or layout version |

The original normal recording learned speed bounds 0..50 km/h; the packaged
profile records that provenance. The forwarding relationship is a declared
application specification, rather than a learned causal law. Positive attribution
requires two observations; recovery to NORMAL requires three. The startup
coverage grace is 500 ms. The watchdog runs every 50 ms and flags a missing
Dashboard after 350 ms or a missing Brake input after 150 ms. An invalid-input
Dashboard report can establish an unresolved condition earlier.

This is hypothesis-based diagnosis within a small specified model. For example,
state 2 favors a Brake data-path explanation but cannot exclude a coordinated
Dashboard fault that happens to reproduce the same value. A sensor problem,
firmware bug and forged frame may also look identical. State 4 is not proof that
two ECUs are faulty. States 5/6 do not distinguish receiver failure, recording
loss, sender silence and bus problems without additional evidence.

## Evaluation

Evaluate three different outputs separately: anomaly detection, origin diagnosis,
and abstention. Compare against independently flagging every out-of-envelope
message, which would blame Dashboard for faithfully forwarded abnormal input.
Do not read fault controls/schedules in the classifier. Use them only as a separate
ground-truth record when evaluating a captured run.

The automatic 80-second sequence is a functional test. Claims about localization
accuracy, false downstream attribution and diagnosis coverage require independent
repeat runs and variation beyond this fixed schedule. Native CANoe CPU/UI latency,
physical sender identity, congestion diagnosis and general journal novelty are
not established by host tests.

Existing logs may be used to validate that legacy messages are refused; they
cannot be relabeled as if they contained DisplayedSpeed and the input reference.

## Verification

Run `python 03_Tools/verify_host_model.py` on a host with Python and clang. It
transforms the actual CAPL core/handlers into C, runs functional cases, simulates
delayed deliveries in both receiver orders, and compares the generated traffic
against the Python observer. It neither invokes Vector's compiler nor models
CAN wire arbitration. Generated traffic and outputs are marked SYNTHETIC.
