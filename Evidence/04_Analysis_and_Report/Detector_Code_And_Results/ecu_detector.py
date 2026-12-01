#!/usr/bin/env python3
"""Offline behavioral checks for the four-stream ECU Fingerprinting project.

Standard library only. BLF support covers Classical CAN objects 1/86; CAN FD
is explicitly rejected. Also accepts this project's decoded CSV exports.
See README.md for policy, supported scope and interpretation limits.
"""
from __future__ import annotations
import argparse
import collections
import csv
import dataclasses
import datetime as dt
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import struct
import sys
import zlib

VERSION = '1.0.0'
BASE = struct.Struct('<4sHHLL')
FILE_HEADER = struct.Struct('<4sLBBBBBBBBQQLL8H8H')
LAYOUT = {
    0x100: {'EngineRPM': (0, 2, None), 'EngineTemp': (3, 1, None)},
    0x120: {'VehicleSpeed': (1, 2, None), 'BrakeApplied': (0, 1, 1)},
    0x140: {'DoorStatus': (0, 1, 1)},
    0x200: {'WarningLamp': (0, 1, 1)},
}
BOOLEAN_SIGNALS = {'BrakeApplied', 'DoorStatus', 'WarningLamp'}


@dataclasses.dataclass(frozen=True)
class Frame:
    ns: int
    channel: int
    can_id: int
    extended: bool
    tx: bool
    dlc: int
    data: bytes
    remote: bool = False

    @property
    def key(self):
        return (self.channel, self.can_id, self.extended, self.tx)


class ParseError(ValueError):
    pass


def exact_read(f, n):
    value = f.read(n)
    if len(value) != n:
        raise ParseError(f'Truncated BLF: expected {n} bytes, found {len(value)}')
    return value


def system_time(value):
    try:
        return dt.datetime(value[0], value[1], value[3], value[4], value[5],
                           value[6], value[7] * 1000)
    except ValueError:
        return None


class BLFReader:
    """Integer timestamps and bounded container streaming; no epoch float loss."""
    def __init__(self, path):
        self.path = Path(path)
        self.audit = {'format': 'BLF', 'complete': False,
                      'object_types': collections.Counter(),
                      'header_versions': collections.Counter(),
                      'containers': 0, 'frames': 0,
                      'can_statistics_records': 0,
                      'statistic_error_frame_sum': 0,
                      'statistic_overload_frame_sum': 0,
                      'bus_load_percent_min': None, 'bus_load_percent_max': None}

    def __iter__(self):
        tail = b''
        with self.path.open('rb') as f:
            h = FILE_HEADER.unpack(exact_read(f, FILE_HEADER.size))
            if h[0] != b'LOGG' or not FILE_HEADER.size <= h[1] <= self.path.stat().st_size:
                raise ParseError('Invalid BLF file header')
            exact_read(f, h[1] - FILE_HEADER.size)
            self.audit.update(header_object_count=h[12], header_file_bytes=h[10])
            start, end = system_time(h[14:22]), system_time(h[22:30])
            self.audit['header_span_s'] = (end - start).total_seconds() if start and end else None
            self.audit['header_timezone'] = 'unspecified'
            while True:
                header = f.read(BASE.size)
                if not header:
                    break
                if len(header) != BASE.size:
                    raise ParseError('Truncated outer object header')
                signature, hs, hv, size, kind = BASE.unpack(header)
                if signature != b'LOBJ' or size < BASE.size:
                    raise ParseError('Invalid outer BLF object')
                payload = exact_read(f, size - BASE.size)
                exact_read(f, size % 4)  # Vector/python-can outer padding convention
                if kind != 10:
                    raise ParseError(f'Unsupported top-level BLF object {kind}')
                if len(payload) < 16:
                    raise ParseError('Short container header')
                method, raw_size = struct.unpack_from('<H6xL4x', payload)
                if method == 0:
                    raw = payload[16:]
                elif method == 2:
                    raw = zlib.decompress(payload[16:])
                else:
                    raise ParseError(f'Unsupported BLF compression method {method}')
                if len(raw) != raw_size:
                    raise ParseError('Container decompressed length mismatch')
                self.audit['containers'] += 1
                data = tail + raw
                pos = 0
                while pos < len(data):
                    obj = data.find(b'LOBJ', pos, min(pos + 8, len(data)))
                    if obj < 0:
                        if len(data) - pos < BASE.size:
                            break
                        raise ParseError('Missing inner BLF signature')
                    if len(data) - obj < BASE.size:
                        pos = obj
                        break
                    _, hs, hv, size, kind = BASE.unpack_from(data, obj)
                    if hs < BASE.size or size < hs:
                        raise ParseError('Invalid inner BLF object size')
                    if obj + size > len(data):
                        pos = obj
                        break
                    self.audit['object_types'][kind] += 1
                    self.audit['header_versions'][hv] += 1
                    body = obj + hs
                    if kind in (100, 101, 104):
                        raise ParseError('CAN FD messages/errors are not supported by this Classical CAN detector')
                    ns = None
                    if hv in (1, 2):
                        minimum = 32 if hv == 1 else 40
                        if hs < minimum:
                            raise ParseError('Invalid timestamp header size')
                        flags = struct.unpack_from('<L', data, obj + 16)[0]
                        ticks = struct.unpack_from('<Q', data, obj + 24)[0]
                        if flags in (1, 2):
                            ns = ticks * (10000 if flags == 1 else 1)
                    if kind == 4:
                        if obj + size - body < 32:
                            raise ParseError('Short CAN statistics record')
                        stats = struct.unpack_from('<HH7L', data, body)
                        self.audit['can_statistics_records'] += 1
                        self.audit['statistic_error_frame_sum'] += stats[6]
                        self.audit['statistic_overload_frame_sum'] += stats[7]
                        load = stats[1] / 100
                        lo, hi = self.audit['bus_load_percent_min'], self.audit['bus_load_percent_max']
                        self.audit['bus_load_percent_min'] = load if lo is None else min(lo, load)
                        self.audit['bus_load_percent_max'] = load if hi is None else max(hi, load)
                    if kind in (1, 86):
                        if ns is None or obj + size - body < 16:
                            raise ParseError('Unsupported or truncated CAN frame timestamp/payload')
                        ch, flags, dlc, cid, payload = struct.unpack_from('<HBBL8s', data, body)
                        self.audit['frames'] += 1
                        yield Frame(ns, ch, cid & 0x1FFFFFFF, bool(cid & 0x80000000),
                                    bool(flags & 1), dlc, payload[:min(dlc, 8)], bool(flags & 128))
                    pos = obj + size
                tail = data[pos:]
        if tail and (len(tail) > 7 or any(tail)):
            raise ParseError(f'Unparsed/truncated BLF tail: {len(tail)} bytes')
        self.audit['complete'] = True
        self.audit['parsed_inner_objects'] = sum(self.audit['object_types'].values())
        self.audit['object_count_note'] = ('Header and parsed object counts may use different metadata '
                                         'counting conventions. Inventory is retained; CAN extraction errors fail explicitly.')


class CSVReader:
    def __init__(self, path):
        self.path = Path(path)
        self.audit = {'format': 'decoded CSV', 'complete': False, 'frames': 0}

    def __iter__(self):
        with self.path.open(newline='', encoding='utf-8-sig') as f:
            for row in csv.DictReader(f):
                ns = int(Decimal(row['timestamp_relative_s']) * 1000000000)
                cid = int(row['can_id'], 0)
                direction = row.get('direction', 'Tx')
                if direction not in ('Tx', 'Rx'):
                    raise ParseError('CSV direction must be Tx or Rx')
                extended = row.get('extended', 'false').lower() in ('1', 'true')
                remote = row.get('remote', 'false').lower() in ('1', 'true')
                self.audit['frames'] += 1
                yield Frame(ns, int(row['channel']), cid, extended, direction == 'Tx',
                            int(row['dlc']), bytes.fromhex(row['data_hex']), remote)
        self.audit['complete'] = True


class Moments:
    def __init__(self):
        self.n = 0
        self.mean = self.m2 = 0.0
        self.minimum = self.maximum = None

    def add(self, x):
        self.n += 1
        delta = x - self.mean
        self.mean += delta / self.n
        self.m2 += delta * (x - self.mean)
        self.minimum = x if self.minimum is None else min(self.minimum, x)
        self.maximum = x if self.maximum is None else max(self.maximum, x)

    def result(self):
        return {'intervals': self.n, 'mean_ms': self.mean / 1e6 if self.n else None,
                'min_ms': self.minimum / 1e6 if self.n else None,
                'max_ms': self.maximum / 1e6 if self.n else None,
                'jitter_std_us': math.sqrt(max(0, self.m2 / self.n)) / 1000 if self.n else None,
                'interval_rate_hz': 1e9 / self.mean if self.n and self.mean > 0 else None}


class Detector:
    def __init__(self, baseline, period_tolerance_percent=5.0, gap_s=1.0,
                 missing_periods=3.0, scenario_model=False):
        if period_tolerance_percent <= 0 or gap_s <= 0 or missing_periods <= 1:
            raise ValueError('Tolerances must be positive; missing-period multiplier must exceed 1')
        self.baseline = baseline
        self.tolerance = period_tolerance_percent / 100
        self.gap_ns = int(gap_s * 1e9)
        self.missing_periods = missing_periods
        self.scenario_model = scenario_model
        self.states = {}
        self.events = {}
        self.first_ns = self.last_ns = self.progress_ns = None
        self.count = 0
        self.global_gaps = []
        self.last_by_channel = {}
        for e in baseline['ecus']:
            key = (int(e.get('channel', 1)), int(e['can_id_decimal']),
                   e.get('frame_format', 'standard').startswith('extended'), e.get('direction', 'Tx') == 'Tx')
            self.states[key] = {'spec': e, 'count': 0, 'last': None, 'counter': None,
                                'moments': Moments(), 'since': None, 'missing': False,
                                'normal_envelope_exceedances': 0, 'counter_transitions': 0,
                                'counter_repeats': 0, 'counter_violations': 0, 'counter_wraps': 0,
                                'signals': {}}

    def flag(self, kind, frame, detail, signal='', occurrences=1):
        key = (kind, frame.key if frame else None, signal)
        t = frame.ns if frame else self.progress_ns
        event = self.events.setdefault(key, {'kind': kind,
                     'severity': 'coverage' if kind in ('recording_gap', 'channel_observation_gap') else 'anomaly',
                     'channel': frame.channel if frame else None,
                     'can_id': hex(frame.can_id) if frame else None,
                     'extended': frame.extended if frame else None,
                     'direction': ('Tx' if frame.tx else 'Rx') if frame else None,
                     'signal': signal or None, 'first_s': t / 1e9 if t is not None else None,
                     'last_s': t / 1e9 if t is not None else None, 'occurrences': 0, 'examples': []})
        event['last_s'] = t / 1e9 if t is not None else None
        event['occurrences'] += occurrences
        if len(event['examples']) < 5:
            event['examples'].append(detail)

    def reset_channel(self, channel, ns):
        for key, s in self.states.items():
            if key[0] == channel:
                s.update(last=None, counter=None, since=ns, missing=False)

    def feed(self, f):
        self.count += 1
        if self.first_ns is None:
            self.first_ns = self.last_ns = self.progress_ns = f.ns
            for s in self.states.values():
                s['since'] = f.ns
        if f.ns < self.progress_ns:
            self.flag('timestamp_regression', f, {'previous_progress_s': self.progress_ns / 1e9})
            return  # do not corrupt sequence state with an out-of-order frame
        global_gap = f.ns - self.progress_ns > self.gap_ns
        if global_gap:
            g = {'last_observed_s': self.progress_ns / 1e9, 'first_after_gap_s': f.ns / 1e9,
                 'gap_s': (f.ns - self.progress_ns) / 1e9}
            self.global_gaps.append(g)
            self.flag('recording_gap', None, g)
            self.events[('recording_gap', None, '')]['last_s'] = f.ns / 1e9
            for channel in {k[0] for k in self.states}:
                self.reset_channel(channel, f.ns)
            self.last_by_channel.clear()
        elif f.channel in self.last_by_channel and f.ns - self.last_by_channel[f.channel] > self.gap_ns:
            self.flag('channel_observation_gap', f, {'gap_s': (f.ns - self.last_by_channel[f.channel]) / 1e9})
            self.reset_channel(f.channel, f.ns)
        self.progress_ns = self.last_ns = f.ns
        self.last_by_channel[f.channel] = f.ns
        s = self.states.get(f.key)
        # Missing-stream timeouts only when other observations in that channel advance time.
        # End of file or all-bus silence is not proof of an ECU outage.
        for key, other in self.states.items():
            if key[0] != f.channel or key == f.key:
                continue
            anchor = other['last'] if other['last'] is not None else other['since']
            limit = other['spec']['timing']['expected_period_ms'] * 1e6 * self.missing_periods
            if anchor is not None and f.ns - anchor > limit and not other['missing']:
                phantom = Frame(f.ns, key[0], key[1], key[2], key[3], 0, b'')
                self.flag('stream_timeout', phantom, {'elapsed_ms': (f.ns - anchor) / 1e6,
                                                      'threshold_ms': limit / 1e6})
                other['missing'] = True
        if s is None:
            known_id = any(key[1] == f.can_id for key in self.states)
            self.flag('unexpected_stream' if known_id else 'unknown_can_id', f,
                      {'channel': f.channel, 'extended': f.extended, 'direction': 'Tx' if f.tx else 'Rx'})
            return
        s['count'] += 1
        period = s['spec']['timing']['expected_period_ms'] * 1e6
        if s['last'] is not None:
            interval = f.ns - s['last']
            s['moments'].add(interval)
            if abs(interval - period) > period * self.tolerance:
                self.flag('period_deviation', f, {'observed_ms': interval / 1e6,
                                                'expected_ms': period / 1e6})
            env = s['spec']['timing']['period_ms']
            if interval < env['min'] * 1e6 - 0.1 or interval > env['max'] * 1e6 + 0.1:
                s['normal_envelope_exceedances'] += 1  # diagnostic, not an alarm
        s['last'] = f.ns
        s['missing'] = False
        if not 0 <= f.can_id <= (0x1FFFFFFF if f.extended else 0x7FF):
            self.flag('invalid_identifier', f, {})
        expected_dlc = int(next(iter(s['spec'].get('dlc_counts', {'8': 0}))))
        if f.dlc != expected_dlc or len(f.data) != f.dlc or f.remote:
            self.flag('dlc_or_frame_type', f, {'dlc': f.dlc, 'payload_bytes': len(f.data),
                                             'expected_dlc': expected_dlc, 'remote': f.remote})
            s['counter'] = None
            return
        decoded = {}
        for name, (byte, width, mask) in LAYOUT.get(f.can_id, {}).items():
            value = int.from_bytes(f.data[byte:byte + width], 'little')
            if mask is not None:
                value &= mask
            decoded[name] = value
            observed = s['signals'].setdefault(name, {'min': value, 'max': value})
            observed['min'], observed['max'] = min(observed['min'], value), max(observed['max'], value)
            learned = s['spec']['signals'].get(name)
            if name in BOOLEAN_SIGNALS:
                low, high = 0, 1  # declared bit signal: both states allowed, even if training saw only 0
            elif learned:
                low, high = learned['min'], learned['max']
            else:
                continue
            if not low <= value <= high:
                self.flag('signal_range', f, {'value': value, 'minimum': low, 'maximum': high}, name)
        if self.scenario_model and f.can_id in (0x100, 0x120):
            tick = f.ns // 100000000
            phase, step = (tick // 50) % 5, tick % 50 + 1
            low, high, increment = (900, 2500, 50) if f.can_id == 0x100 else (0, 50, 2)
            expected = (min(low + increment * step, high) if phase == 1 else
                        max(high - increment * step, low) if phase == 3 else
                        high if phase == 2 else low)
            name = 'EngineRPM' if f.can_id == 0x100 else 'VehicleSpeed'
            if decoded[name] != expected:
                self.flag('scenario_mismatch', f, {'value': decoded[name], 'expected': expected,
                          'phase': int(phase)}, name)
            if f.can_id == 0x120 and decoded['BrakeApplied'] != int(phase >= 3):
                self.flag('scenario_mismatch', f, {'value': decoded['BrakeApplied'],
                          'expected': int(phase >= 3), 'phase': int(phase)}, 'BrakeApplied')
        if s['spec'].get('rolling_counter'):
            byte = int(s['spec']['rolling_counter'].get('byte', 4))
            current = f.data[byte]
            previous = s['counter']
            if previous is not None:
                step = (current - previous) % 256
                s['counter_transitions'] += 1
                if previous == 255 and current == 0:
                    s['counter_wraps'] += 1
                if step != 1:
                    s['counter_violations'] += 1
                    s['counter_repeats'] += step == 0
                    self.flag('counter_repeat' if step == 0 else 'counter_sequence', f,
                              {'previous': previous, 'current': current, 'modular_step': step})
            s['counter'] = current

    def finish(self):
        events = sorted(self.events.values(), key=lambda e: (e['first_s'] or 0, e['kind'], e['can_id'] or ''))
        streams = []
        for key, s in self.states.items():
            streams.append({'ecu': s['spec']['ecu'], 'can_id': hex(key[1]), 'channel': key[0],
                            'extended': key[2], 'direction': 'Tx' if key[3] else 'Rx',
                            'count': s['count'], 'timing_excluding_observation_gaps': s['moments'].result(),
                            'baseline_envelope_exceedances_diagnostic_only': s['normal_envelope_exceedances'],
                            'counter_transitions_excluding_gaps': s['counter_transitions'],
                            'counter_repeats': s['counter_repeats'],
                            'counter_rule_violations': s['counter_violations'],
                            'counter_wraps_excluding_gaps': s['counter_wraps'], 'signal_ranges': s['signals']})
        return {'detector_version': VERSION, 'mode': 'offline',
                'frames_seen': self.count, 'first_frame_s': self.first_ns / 1e9 if self.first_ns is not None else None,
                'last_frame_s': self.last_ns / 1e9 if self.last_ns is not None else None,
                'policy': {'period_tolerance_percent': self.tolerance * 100,
                           'observation_gap_s': self.gap_ns / 1e9,
                           'missing_period_multiplier': self.missing_periods,
                           'scenario_model_enabled': self.scenario_model,
                           'status': 'provisional engineering policy; not independently calibrated',
                           'boolean_states': 'both 0 and 1 allowed by bit-signal definition',
                           'other_signal_limits': 'learned baseline ranges; simulation scope'},
                'streams': streams, 'events': events, 'observation_gaps': self.global_gaps,
                'anomaly_event_groups': sum(e['severity'] == 'anomaly' for e in events),
                'coverage_event_groups': sum(e['severity'] == 'coverage' for e in events),
                'interpretation': 'Events aggregate rule violations by stream and signal; occurrences are not independent faults. '
                                  'No live latency, physical ECU identity, or independent false-positive performance is claimed. '
                                  'Whole-bus silence is reported as an observation gap with unknown cause.'}


def analyze(input_path, baseline_path, **policy):
    path = Path(input_path)
    before = path.stat()
    sha = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            sha.update(chunk)
    baseline = json.loads(Path(baseline_path).read_text(encoding='utf-8'))
    detector = Detector(baseline, **policy)
    reader = BLFReader(path) if path.suffix.lower() == '.blf' else CSVReader(path)
    for frame in reader:
        detector.feed(frame)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ParseError('Input changed while reading; rerun against a completed log')
    result = detector.finish()
    if not result['frames_seen']:
        raise ParseError('No supported CAN frames found; empty capture is not a clean validation result')
    # Driver errors are file-level evidence, not attributed to one sender.
    kinds = reader.audit.get('object_types', {})
    error_count = sum(kinds.get(k, 0) for k in (2, 3, 73, 104))
    loss_count = sum(kinds.get(k, 0) for k in (91, 125, 126))
    for kind, count in [('can_error_or_overload_records', error_count), ('explicit_data_loss_records', loss_count)]:
        if count:
            result['events'].append({'kind': kind, 'severity': 'coverage', 'channel': None,
                'can_id': None, 'signal': None, 'first_s': None, 'last_s': None,
                'occurrences': count, 'examples': [{'note': 'See BLF object inventory'}]})
            result['coverage_event_groups'] += 1
    result.update(input={'filename': path.name, 'bytes': before.st_size, 'sha256': sha.hexdigest()},
                  baseline_source_sha256=baseline.get('source', {}).get('sha256'), reader_audit=reader.audit)
    return result


def save(result, output):
    target = Path(output)
    target.mkdir(parents=True, exist_ok=True)
    (target / 'result.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    columns = ['kind', 'severity', 'channel', 'can_id', 'signal', 'first_s', 'last_s', 'occurrences', 'examples']
    with (target / 'alerts.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction='ignore')
        writer.writeheader()
        for e in result['events']:
            writer.writerow({**e, 'examples': json.dumps(e['examples'], separators=(',', ':'))})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, help='Completed Classical CAN BLF or project decoded CSV')
    parser.add_argument('--baseline', default=str(Path(__file__).with_name('ECU_Fingerprints.json')))
    parser.add_argument('--output', default='detector_results')
    parser.add_argument('--period-tolerance-percent', type=float, default=5.0)
    parser.add_argument('--gap-seconds', type=float, default=1.0)
    parser.add_argument('--missing-periods', type=float, default=3.0)
    parser.add_argument('--scenario-model', action='store_true',
                        help='Check the supplied 25-second CAPL sequence; assumes measurement-relative timestamps start at zero')
    args = parser.parse_args(argv)
    try:
        result = analyze(args.input, args.baseline, period_tolerance_percent=args.period_tolerance_percent,
                         gap_s=args.gap_seconds, missing_periods=args.missing_periods,
                         scenario_model=args.scenario_model)
        save(result, args.output)
    except (ValueError, OSError, KeyError, struct.error, zlib.error) as error:
        parser.exit(2, f'Analysis failed: {error}\n')
    print(f"Analyzed {result['frames_seen']:,} frames: {result['anomaly_event_groups']} anomaly groups, "
          f"{result['coverage_event_groups']} coverage groups. Results: {Path(args.output).resolve()}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
