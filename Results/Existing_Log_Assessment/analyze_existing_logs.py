#!/usr/bin/env python3
"""Re-evaluate original CANoe BLFs; retain provenance and bounded claims.

Run from any directory using Python 3.12. Plotting requires matplotlib.
This script never modifies source recordings or the existing detector.
"""
from __future__ import annotations

import collections
import csv
import hashlib
import json
import os
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'ECU_Detector'))
sys.dont_write_bytecode = True
from ecu_detector import BLFReader, Detector, save

BASELINE_PATH = ROOT / 'ECU_Detector/ECU_Fingerprints.json'
LOGS = ROOT / 'Evidence/03_CAN_Logs'
PERIODS = {0x100: 10.0, 0x120: 10.0, 0x140: 100.0, 0x200: 100.0}
RULE_FAMILY = {'period_deviation': 'timing', 'stream_timeout': 'timing',
               'counter_repeat': 'counter', 'counter_sequence': 'counter',
               'signal_range': 'payload'}
METHODS = {'Timing only': {'timing'}, 'Counter only': {'counter'},
           'Payload range only': {'payload'},
           'Combined timing + counter + payload': {'timing', 'counter', 'payload'}}
SCRIPTED = [
    {'label': 'Engine timing', 'id': 0x100, 'kind': 'period_deviation', 'family': 'timing', 'start': 20, 'end': 30},
    {'label': 'Brake timing', 'id': 0x120, 'kind': 'period_deviation', 'family': 'timing', 'start': 40, 'end': 50},
    {'label': 'Engine counter frozen', 'id': 0x100, 'kind': 'counter_repeat', 'family': 'counter', 'start': 60, 'end': 70},
    {'label': 'Engine RPM 7000', 'id': 0x100, 'kind': 'signal_range', 'family': 'payload', 'start': 80, 'end': 90},
]


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')


def write_csv(path, rows):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def signature(f):
    return struct.pack('<QHIBBBB', f.ns, f.channel, f.can_id,
                       f.extended, f.tx, f.dlc, f.remote) + f.data


class AuditedDetector(Detector):
    def __init__(self, baseline, keep_flags=False):
        super().__init__(baseline)
        self.family_counts = collections.Counter()
        self.keep_flags = keep_flags
        self.flag_records = []

    def flag(self, kind, frame, detail, signal='', occurrences=1):
        super().flag(kind, frame, detail, signal, occurrences)
        if kind in RULE_FAMILY:
            self.family_counts[RULE_FAMILY[kind]] += occurrences
        if self.keep_flags and frame is not None and kind in RULE_FAMILY:
            self.flag_records.append({'time_s': frame.ns / 1e9,
                'can_id': frame.can_id, 'kind': kind, 'signal': signal,
                'family': RULE_FAMILY[kind]})


def main():
    OUT.mkdir(exist_ok=True)
    baseline = json.loads(BASELINE_PATH.read_text())
    baseline_file = LOGS / 'Normal_and_Validation/01_Normal_Training_Baseline.blf'
    assert sha(baseline_file) == baseline['source']['sha256']
    # Exact frame comparison includes integer timestamps, metadata and payload.
    prefix_reference = [signature(f) for f in BLFReader(baseline_file)]
    files = sorted(LOGS.rglob('*.blf'))
    seen_hashes = set()
    inventories, prefixes, comparisons, results = [], [], [], {}
    plot_frames, main_flags = [], []
    old_root = ROOT / 'Evidence/04_Analysis_and_Report/Reviewed_CANoe_Results'
    old_by_hash = {}
    for p in old_root.glob('*/result.json'):
        d = json.loads(p.read_text())
        if d.get('input', {}).get('sha256'):
            old_by_hash[d['input']['sha256']] = d
    crosschecks = []
    threshold_rows = []
    continuation_summary = None
    for index, path in enumerate(files, 1):
        digest = sha(path)
        if digest in seen_hashes:
            raise AssertionError('Duplicate raw BLF would double-count evidence: ' + str(path))
        seen_hashes.add(digest)
        label = path.stem
        print(f'[{index}/{len(files)}] {label}', flush=True)
        is_main = label.startswith('05_Four_Fault')
        is_long_normal = label.startswith('04_Normal_Long_Log')
        detector = AuditedDetector(baseline, keep_flags=is_main)
        continuation_detector = AuditedDetector(baseline) if is_long_normal else None
        reader = BLFReader(path)
        prefix_matches = 0
        prefix_alive = True
        total_gaps_ns = 0
        last_time = None
        threshold_counts = collections.Counter()
        threshold_intervals = 0
        for n, f in enumerate(reader):
            if prefix_alive:
                if n < len(prefix_reference) and signature(f) == prefix_reference[n]:
                    prefix_matches += 1
                else:
                    prefix_alive = False
            if last_time is not None and f.ns - last_time > 1_000_000_000:
                total_gaps_ns += f.ns - last_time
            last_time = max(f.ns, last_time or f.ns)
            old_state = detector.states.get(f.key)
            previous = old_state['last'] if old_state else None
            channel_previous = detector.last_by_channel.get(f.channel)
            valid_interval = (previous is not None and f.ns >= detector.progress_ns
                and f.ns - detector.progress_ns <= detector.gap_ns
                and (channel_previous is None or f.ns - channel_previous <= detector.gap_ns))
            if valid_interval:
                nominal = PERIODS[f.can_id]
                dt_ms = (f.ns - previous) / 1e6
                threshold_intervals += 1
                relative = abs(dt_ms - nominal) / nominal * 100
                for pct in (0.1, 0.5, 1.0, 2.0, 5.0, 10.0):
                    if relative > pct + 1e-10:
                        threshold_counts[pct] += 1
            if is_main and f.can_id in (0x100, 0x120):
                plot_frames.append({'t': f.ns / 1e9, 'id': f.can_id,
                    'dt_ms': (f.ns - previous) / 1e6 if valid_interval else None,
                    'rpm': int.from_bytes(f.data[:2], 'little') if f.can_id == 0x100 else None,
                    'counter': f.data[4]})
            detector.feed(f)
            if continuation_detector is not None and n >= len(prefix_reference):
                continuation_detector.feed(f)
        assert reader.audit['complete']
        result = detector.finish()
        result.update(input={'path': str(path.relative_to(ROOT)), 'sha256': digest,
                             'bytes': path.stat().st_size}, reader_audit=reader.audit)
        save(result, OUT / 'recomputed' / label)
        results[label] = result
        gaps = result['observation_gaps']
        span = result['last_frame_s'] - result['first_frame_s']
        row = {'capture': label, 'source_path': str(path.relative_to(ROOT)),
            'sha256': digest, 'frames': result['frames_seen'], 'observed_span_s': span,
            'global_gaps': len(gaps), 'gap_total_s': total_gaps_ns / 1e9,
            'span_minus_global_gaps_s': span - total_gaps_ns / 1e9,
            'anomaly_rule_groups': result['anomaly_event_groups'],
            'coverage_rule_groups': result['coverage_event_groups'],
            'timing_violations': detector.family_counts['timing'],
            'counter_violations': detector.family_counts['counter'],
            'payload_violations': detector.family_counts['payload'],
            'bus_load_min_percent': reader.audit['bus_load_percent_min'],
            'bus_load_max_percent': reader.audit['bus_load_percent_max'],
            'CAN_statistics_records': reader.audit['can_statistics_records'],
            'error_statistic_sum': reader.audit['statistic_error_frame_sum'],
            'overload_statistic_sum': reader.audit['statistic_overload_frame_sum']}
        inventories.append(row)
        for method, families in METHODS.items():
            comparisons.append({'capture': label, 'method': method,
                'violating_rule_observations': sum(detector.family_counts[x] for x in families),
                'flagged_any': any(detector.family_counts[x] for x in families),
                'scope': 'component ablation of existing rules; not separately trained research algorithms'})
        if 'Normal_and_Validation' in str(path):
            prefixes.append({'capture': label, 'frames': result['frames_seen'],
                'exact_leading_frames_matching_training': prefix_matches,
                'entire_capture_is_training_prefix': prefix_matches == result['frames_seen'],
                'is_training_source_itself': path == baseline_file})
        for pct in (0.1, 0.5, 1.0, 2.0, 5.0, 10.0):
            threshold_rows.append({'capture': label, 'tolerance_percent': pct,
                'eligible_intervals': threshold_intervals,
                'violating_intervals': threshold_counts[pct],
                'scope': 'descriptive sensitivity, not threshold selection or held-out FPR'})
        if digest in old_by_hash:
            old = old_by_hash[digest]
            keys = ('frames_seen', 'anomaly_event_groups', 'coverage_event_groups')
            match = all(result[k] == old[k] for k in keys)
            def normalized_events(d):
                return sorted((e['kind'], e.get('can_id') or '', e.get('signal') or '',
                    e['occurrences'], e['first_s'], e['last_s']) for e in d['events'])
            match = match and normalized_events(result) == normalized_events(old)
            crosschecks.append({'capture': label, 'matches_previous_result': match})
            assert match, (label, 'new result differs from previous review')
        if is_main:
            main_flags = detector.flag_records
        if continuation_detector is not None:
            assert prefix_matches == len(prefix_reference)
            tail_result = continuation_detector.finish()
            tail_result['input'] = {'path': str(path.relative_to(ROOT)), 'sha256': digest,
                'first_excluded_frames': len(prefix_reference),
                'scope': 'Retrospective continuation beyond shared training prefix; independent-run provenance not established'}
            save(tail_result, OUT / 'continuation_beyond_training_prefix')
            tail_span = tail_result['last_frame_s'] - tail_result['first_frame_s']
            tail_gaps = sum(x['gap_s'] for x in tail_result['observation_gaps'])
            continuation_summary = {'capture': label, 'excluded_shared_training_frames': len(prefix_reference),
                'continuation_frames': tail_result['frames_seen'],
                'first_frame_s': tail_result['first_frame_s'], 'last_frame_s': tail_result['last_frame_s'],
                'span_minus_global_gaps_s': tail_span - tail_gaps,
                'anomaly_rule_groups': tail_result['anomaly_event_groups'],
                'coverage_rule_groups': tail_result['coverage_event_groups'],
                'scope': 'Retrospective temporal continuation, not an independent varied-scenario run or calibrated FPR estimate'}
    # This benchmark uses four pre-existing scripted episodes, not labels invented
    # from the detections. Timing comparisons include a 50-ms boundary allowance
    # because an interval can straddle the end of an injected condition.
    episode_rows = []
    for fault in SCRIPTED:
        matches = [x for x in main_flags if x['can_id'] == fault['id']
            and x['kind'] == fault['kind'] and fault['start'] <= x['time_s'] <= fault['end'] + 0.05]
        assert matches, fault
        for method, families in METHODS.items():
            hit = fault['family'] in families
            episode_rows.append({'capture': '05_Four_Fault_Types_Sequential',
                'fault': fault['label'], 'can_id': hex(fault['id']),
                'script_start_s': fault['start'], 'script_end_s': fault['end'],
                'method': method, 'correct_signature_observed': hit,
                'first_signature_s': matches[0]['time_s'] if hit else '',
                'matching_violations': len(matches) if hit else 0,
                'timing_interpretation': 'first offline rule-violating observation; not measured live latency'})
    assert sum(x['correct_signature_observed'] for x in episode_rows
               if x['method'].startswith('Combined')) == 4
    assert sum(x['correct_signature_observed'] for x in episode_rows
               if x['method'] == 'Timing only') == 2
    write_csv(OUT / 'capture_inventory.csv', inventories)
    write_csv(OUT / 'normal_independence.csv', prefixes)
    write_csv(OUT / 'component_comparison.csv', comparisons)
    write_csv(OUT / 'scripted_episode_comparison.csv', episode_rows)
    write_csv(OUT / 'timing_tolerance_sensitivity.csv', threshold_rows)
    write_json(OUT / 'previous_review_crosscheck.json', crosschecks)
    write_json(OUT / 'plot_source_main_capture.json', plot_frames)
    summary = {'assessment_date': '2026-10-26', 'original_unique_BLFs': len(files),
        'frames_reprocessed': sum(x['frames'] for x in inventories),
        'baseline_file_sha256': sha(baseline_file), 'baseline_json_sha256': sha(BASELINE_PATH),
        'detector_sha256': sha(ROOT / 'ECU_Detector/ecu_detector.py'),
        'prior_results_reproduced': len(crosschecks),
        'component_episode_hits': {method: sum(x['correct_signature_observed'] for x in episode_rows
            if x['method'] == method) for method in METHODS},
        'episode_denominator': 4,
        'claim_scope': 'Retrospective functional/component comparison on fixed scripted CANoe recordings; not independent generalization, fault-origin localization, physical identity or live runtime benchmarking.',
        'files': inventories, 'prefix_checks': prefixes,
        'continuation_beyond_training_prefix': continuation_summary}
    write_json(OUT / 'assessment_summary.json', summary)
    print(json.dumps({k: v for k, v in summary.items() if k not in ('files', 'prefix_checks')}, indent=2), flush=True)
    make_figures(plot_frames, episode_rows, inventories, results)
    make_report(summary, episode_rows, results)
    # Deliverable hashes make it possible to identify the exact assessed revision.
    write_json(OUT / 'deliverable_hashes.json', {str(p.relative_to(OUT)): sha(p)
        for p in sorted(OUT.rglob('*')) if p.is_file() and p.name != 'deliverable_hashes.json'})


def make_figures(frames, episode_rows, inventories, results):
    os.environ.setdefault('MPLCONFIGDIR', '/private/tmp/invehicle-mpl-config')
    sys.path.insert(0, '/private/tmp/invehicle-research-plot-deps')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10,
        'axes.spines.top': False, 'axes.spines.right': False, 'savefig.facecolor': 'white'})
    figdir = OUT / 'figures'
    figdir.mkdir(exist_ok=True)
    engine = [x for x in frames if x['id'] == 0x100]
    brake = [x for x in frames if x['id'] == 0x120]
    fig, axes = plt.subplots(4, 1, figsize=(11, 9), sharex=True, layout='constrained')
    fig.suptitle('Recorded CANoe traffic: four scripted fault episodes\nShading: scheduled faults; dashed lines: monitor upper/lower limits', fontsize=13)
    for ax, data, field, ylabel, band in [
        (axes[0], engine, 'dt_ms', 'Engine interval (ms)', (20, 30)),
        (axes[1], brake, 'dt_ms', 'Brake interval (ms)', (40, 50)),
        (axes[3], engine, 'rpm', 'Engine RPM', (80, 90))]:
        pairs = [(x['t'], x[field]) for x in data if x[field] is not None]
        ax.plot(*zip(*pairs), lw=0.8, color='#176b87')
        ax.axvspan(*band, color='#e9b44c', alpha=.25)
        ax.set_ylabel(ylabel)
    steps = [((engine[i]['counter'] - engine[i-1]['counter']) % 256) for i in range(1, len(engine))]
    axes[2].step([x['t'] for x in engine[1:]], steps, where='post', lw=.8, color='#176b87')
    axes[2].axvspan(60, 70, color='#e9b44c', alpha=.25)
    axes[2].set_ylabel('Counter step\n(modulo 256)')
    axes[2].set_ylim(-.2, 1.3)
    axes[2].set_yticks([0, 1])
    for ax in axes[:2]:
        ax.axhline(10.5, color='#b44c43', ls='--', lw=.8)
        ax.axhline(9.5, color='#b44c43', ls='--', lw=.8)
        ax.set_ylim(8, 22)
    axes[3].axhline(2500, color='#b44c43', ls='--', lw=.8)
    axes[-1].set_xlabel('CANoe measurement time (s); not video playback time')
    for ax in axes:
        ax.set_xlim(0, 100)
        ax.grid(axis='y', alpha=.2)
    for ext in ('png', 'svg'):
        fig.savefig(figdir / f'01_recorded_fault_timeline.{ext}', dpi=180)
    plt.close(fig)
    names = list(METHODS)
    matrix = np.array([[int(x['correct_signature_observed']) for x in episode_rows if x['method'] == m] for m in names])
    fig, ax = plt.subplots(figsize=(10, 4.6), layout='constrained')
    ax.imshow(matrix, vmin=0, vmax=1, cmap=matplotlib.colors.ListedColormap(['#e9edf0', '#287b8e']), aspect='auto')
    ax.set_xticks(range(4), ['Engine\ntiming', 'Brake\ntiming', 'Counter\nfreeze', 'RPM\n7000'])
    ax.set_yticks(range(4), ['Timing only', 'Counter only', 'Payload range only', 'Combined rules'])
    for i in range(4):
        for j in range(4):
            ax.text(j, i, 'Detected' if matrix[i,j] else 'Not detected', ha='center', va='center',
                color='white' if matrix[i,j] else '#4a5660', fontsize=10)
    ax.set_title('Component comparison on four pre-existing scripted episodes', pad=16)
    ax.set_xlabel('Same recording and existing thresholds for all methods\nDescriptive functional coverage; not a generalization estimate', labelpad=12)
    for ext in ('png', 'svg'):
        fig.savefig(figdir / f'02_component_comparison.{ext}', dpi=180)
    plt.close(fig)
    normal = next(x for k,x in results.items() if k.startswith('01_Normal_Training'))
    labels, jitter = [], []
    for s in normal['streams']:
        labels.append(s['ecu'].replace('ECU', '') + '\n' + s['can_id'])
        jitter.append(s['timing_excluding_observation_gaps']['jitter_std_us'])
    fig, ax = plt.subplots(figsize=(8, 4.4), layout='constrained')
    bars = ax.bar(labels, jitter, color='#287b8e', width=.58)
    ax.bar_label(bars, fmt='%.3f', padding=4)
    ax.set_ylim(0, max(jitter)*1.23)
    ax.set_ylabel('Inter-arrival standard deviation (microseconds)')
    ax.set_title('Normal training recording: timing variation by message stream')
    ax.set_xlabel('Simulation measurements; not physical oscillator fingerprints')
    ax.grid(axis='y', alpha=.2)
    ax.set_axisbelow(True)
    for ext in ('png', 'svg'):
        fig.savefig(figdir / f'03_normal_timing_variation.{ext}', dpi=180)
    plt.close(fig)


def make_report(summary, episodes, results):
    inventory = summary['files']
    baseline = next(x for x in inventory if x['capture'].startswith('01_Normal_Training'))
    multi = next(x for x in inventory if x['capture'].startswith('05_Four_Fault'))
    main_result = results[multi['capture']]
    lines = [
        '# Existing CAN Log Assessment', '', 'Assessment date: 26 October 2026', '',
        '**Decision:** Existing logs support a reproducible demonstration and a retrospective comparison of timing, counter and payload checks. They do not yet establish a distinct journal-level method or the proposed fault-propagation localization claim. No new CANoe run was needed for this assessment.', '',
        '## What was actually evaluated', '',
        f'Reprocessed **{summary["original_unique_BLFs"]} unique original BLF files containing {summary["frames_reprocessed"]:,} CAN frame records**. Byte hashes prevent duplicate files from being counted twice, but overlapping frame sequences remain and are explicitly audited below; the frame count is not a count of independent samples. Source logs, existing detector and baseline were left unchanged. All {summary["prior_results_reproduced"]} matching earlier result sets were reproduced, including event counts, occurrence counts and first/last observation times. This is a consistency cross-check, not a newly executed independent-parser validation.', '',
        'The existing offline detector was run unchanged with 5% period tolerance, a one-second observation-gap reset, a three-period missing-stream threshold and baseline payload ranges. The time-indexed scenario oracle was disabled. Comparisons enable subsets of those same rules; no additional model was trained and no threshold was optimized on the fault logs.', '',
        '## Capture inventory', '',
        '| Recording | Frames | Span (s) | Gaps >1 s | Timing / counter / payload violations |',
        '|---|---:|---:|---:|---|']
    for r in inventory:
        lines.append(f'| {r["capture"]} | {r["frames"]:,} | {r["observed_span_s"]:.3f} | {r["global_gaps"]} | {r["timing_violations"]:,} / {r["counter_violations"]:,} / {r["payload_violations"]:,} |')
    lines += ['', 'Violation counts are repeated rule observations, not independent fault events. A capture span includes silent timeline gaps; span minus gaps is a descriptive coverage estimate, not certified continuous operating time. BLF statistics and recording gaps are retained separately from ECU fault flags.', '',
        '## Component comparison on the recorded four-fault sequence', '',
        f'The main sequence contains **{multi["frames"]:,} frames over {multi["observed_span_s"]:.3f} seconds**. Its source program schedules Engine timing, Brake timing, counter-freeze and RPM-range faults at 20–30, 40–50, 60–70 and 80–90 seconds. These are four sequential scripted episodes in one recording, not four simultaneous faults or independent repeated trials.', '',
        '| Rule set | Scripted episodes detected | What it misses |', '|---|---:|---|',
        '| Timing only | 2/4 | Counter freeze and RPM anomaly |',
        '| Counter only | 1/4 | Both timing faults and RPM anomaly |',
        '| Payload range only | 1/4 | Both timing faults and counter freeze |',
        '| Combined timing + counter + payload | 4/4 | None of these four scripted cases |', '',
        'This demonstrates complementary functional coverage. It is not evidence of 100% general detection accuracy, superiority over state-of-the-art IDSs, or novel learning. The comparison is an ablation of the existing monitor, not a comparison of separately developed literature methods.', '',
        '![Component comparison](figures/02_component_comparison.png)', '',
        '| Fault signature | First violating observation (s) | Matching observations |', '|---|---:|---:|']
    for e in episodes:
        if e['method'].startswith('Combined'):
            lines.append(f'| {e["fault"]} | {e["first_signature_s"]:.6f} | {e["matching_violations"]:,} |')
    lines += ['', 'These are timestamped offline observations. Subtracting nominal schedule boundaries does not measure CANoe processing, UI, or end-to-end detection latency. Inter-arrival intervals may straddle a fault-removal boundary; the scripted comparison explicitly allows 50 ms after that boundary.', '',
        '![Recorded fault timeline](figures/01_recorded_fault_timeline.png)', '',
        '## Normal behavior and independence', '',
        f'The training capture contains {baseline["frames"]:,} frames over {baseline["observed_span_s"]:.3f} seconds, with no anomaly groups under the existing rules. Its recorded bus-load statistics span {baseline["bus_load_min_percent"]:.2f}–{baseline["bus_load_max_percent"]:.2f}%. Zero alerts on training data is an in-sample consistency result, not a held-out false-positive rate.', '',
        '| Normal recording | Exact leading training frames | Entire recording is training prefix? |', '|---|---:|---|']
    for p in summary['prefix_checks']:
        suffix = ' (training source itself)' if p['is_training_source_itself'] else ''
        lines.append(f'| {p["capture"]}{suffix} | {p["exact_leading_frames_matching_training"]:,} | {p["entire_capture_is_training_prefix"]} |')
    continuation = summary['continuation_beyond_training_prefix']
    lines += ['', 'An exact timestamp/metadata/payload prefix is not an independent validation run. The long normal file also begins with the entire training sequence, so counting its full contents as an independent holdout would be incorrect. It has observation gaps and should not be treated as uninterrupted driving evidence.', '',
        f'**Additional useful evidence already available:** after excluding the {continuation["excluded_shared_training_frames"]:,} shared training-prefix frames from the long normal file, the remaining **{continuation["continuation_frames"]:,} frames** produced **{continuation["anomaly_rule_groups"]} anomaly groups**. The suffix covers about **{continuation["span_minus_global_gaps_s"] / 60:.2f} minutes** after subtracting its large global gaps. Two gap episodes are retained as one aggregated coverage-rule group. This is a retrospective temporal-continuation check on records outside the baseline source file. It is useful engineering evidence, but independent-run provenance, new operating scenarios and prospective threshold calibration have not been established.', '',
        '![Normal timing variation](figures/03_normal_timing_variation.png)', '',
        'The separate timing-tolerance table describes behavior at 0.1%, 0.5%, 1%, 2%, 5% and 10% tolerances. It is exploratory sensitivity analysis, not validation-based threshold selection. Do not choose the best-looking threshold from the test faults and report it as held-out performance.', '',
        '## Evidence corrections', '',
        '- The returned file historically named Fault_EngineRPM_7000.blf corresponds to the Brake timing signature. The canonical evidence name correctly identifies this; a separate true Engine RPM 7000 capture exists and was evaluated here.',
        '- The four-fault recording demonstrates sequential, not simultaneous, injection.',
        '- Expected ECU labels are derived from the CAN ID ownership map. This is not authenticated physical sender identification or a measured root-origin localization accuracy.',
        '- Current payload limits describe the provided simulation: Engine RPM 900–2500, temperature 85 C and speed 0–50 km/h. An RPM of 7000 is outside this learned scenario, not a universally impossible automotive value.',
        '- The recorded Dashboard message contains a warning-lamp bit; it does not provide the wheel-speed-to-displayed-speed dependency needed by the proposed propagation experiment. Body and Dashboard signals have little or no variation in the reviewed baseline.', '',
        '## Strongest defensible paper direction', '',
        '**Current evidence supports:** a reproducible CANoe case study showing that complementary timing, counter and payload checks cover different fault manifestations, with explicit recording-gap handling and dataset-leakage checks.', '',
        '**Candidate title:** “A Reproducible Evaluation of Timing, Counter and Payload Checks for ECU Behavioral Monitoring in CANoe.” This is an engineering evaluation scope; publication novelty has not been established.', '',
        '**Defensible result wording:** “On a recorded four-episode scripted CANoe sequence, the combined rule monitor identified all four expected fault signatures, while timing-only checks identified the two timing episodes. Evaluation of the normal recordings revealed exact training-prefix reuse in two nominal validation captures, limiting claims about generalization.”', '',
        'The mathematical fact that combining relevant rules covers more types of faults is expected. It should not be promoted as a new scientific discovery. A journal submission needs a further distinct methodological or benchmark contribution and relevant published-method comparisons.', '',
        '## What can be done without collecting anything else', '',
        '1. Use the recomputed tables and figures as the baseline evaluation section.',
        '2. Document training-prefix leakage, the mislabeled recording and observation gaps transparently.',
        '3. Compare any future proposed detector offline against these exact versioned recordings.',
        '4. Preserve the current sequential recordings as regression tests; avoid multiplying their frames into fictitious independent trials.', '',
        '## Additional evidence only if pursuing the proposed localization claim', '',
        '| Missing claim | Minimum targeted evidence |', '|---|---|',
        '| Independent false-alarm behavior | One genuinely new, provenance-recorded normal run with legitimate scenario variations; more runs for statistical estimates |',
        '| Upstream origin versus downstream symptom | Add an actual receiving/transforming Dashboard data path and record upstream and downstream faults separately |',
        '| Local fault versus congestion | Controlled background-load changes, plus local faults under those loads, with independent ground-truth labels |',
        '| Robustness/generalization | Independent repeats and held-out severities or scenarios; report uncertainty by run |',
        '| Physical hardware performance | Real ESP32/interface measurements; existing simulation traces cannot establish this |', '',
        'No single arbitrary duration guarantees publication-quality evidence. Choose additional runs around the precise claim and observed variability, not a fixed 150-second requirement.', '',
        '## Reproducibility', '',
        'See assessment_summary.json for source hashes and counts, recomputed/*/result.json for full results, scripted_episode_comparison.csv for the four-episode benchmark, and deliverable_hashes.json for generated-file integrity. The analysis script is included. Original BLFs remain outside the output bundle.', '',
        'Prior source-schedule and evidence review: [Review conclusions](../../Evidence/04_Analysis_and_Report/Reviewed_CANoe_Results/Review_Conclusions.json). Source programs: [Multi_Fault.can](../../Evidence/02_Earlier_CANoe_Demos/Project_Files/Combined_Demo_CAPL/Multi_Fault.can) and [Single_Fault.can](../../Evidence/02_Earlier_CANoe_Demos/Project_Files/Combined_Demo_CAPL/Single_Fault.can).', '',
        'Related-work anchors (already checked in this chat): [CIDS, 2016](https://www.usenix.org/conference/usenixsecurity16/technical-sessions/presentation/cho); [IVN cause-and-effect fault detection, 2018](https://www.scitepress.org/PublishedPapers/2018/67926/); [CADD, 2024](https://raid2024.github.io/papers/raid2024-5.pdf). This is not an exhaustive novelty search.', '']
    (OUT / 'Assessment.md').write_text('\n'.join(lines))


if __name__ == '__main__':
    main()
