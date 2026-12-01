#!/usr/bin/env python3
"""Traffic-only offline counterpart of LocalizationMonitor_v2.can.

Accepts original Classical CAN BLFs, or explicitly synthetic host-model CSVs.
The monitor diagnoses the specified speed dependency, not all ECU fault types.
"""
from __future__ import annotations
import argparse
import collections
import csv
import hashlib
import json
from pathlib import Path
import sys

STATES = {0: 'WAITING', 1: 'NORMAL', 2: 'BRAKE_DATA_PATH_PROBABLE_ORIGIN',
          3: 'DASHBOARD_OUTPUT_PROBABLE_ORIGIN', 4: 'MULTIPLE_OR_UNRESOLVED',
          5: 'INPUT_REFERENCE_UNRESOLVED', 6: 'COVERAGE_UNRESOLVED',
          7: 'SCHEMA_UNRESOLVED'}


class Localizer:
    def __init__(self):
        self.history = collections.deque(maxlen=64)
        self.last_brake = self.last_dashboard = None
        self.state, self.pending, self.pending_count = 0, -1, 0
        self.transitions = [{'time_s': 0.0, 'state': 0, 'label': STATES[0]}]
        self.counts = collections.Counter()

    def propose(self, state, ms):
        if state >= 4:
            self.pending, self.pending_count = -1, 0
        else:
            if state != self.pending:
                self.pending, self.pending_count = state, 0
            self.pending_count += 1
            if self.pending_count < (3 if state == 1 else 2):
                return
        if state != self.state:
            self.state = state
            self.transitions.append({'time_s': ms / 1000, 'state': state, 'label': STATES[state]})

    def brake(self, ms, dlc, remote, data):
        if dlc != 8 or remote or len(data) != 8:
            self.propose(7, ms)
            return
        self.last_brake = ms
        self.history.append((ms, data[4], data[1] + 256 * data[2]))

    def dashboard(self, ms, dlc, remote, data):
        self.last_dashboard = ms
        if dlc != 8 or remote or len(data) != 8 or data[7] != 2 or data[4] not in (0, 1):
            self.propose(7, ms)
            return
        display, counter, valid, age = data[1] + 256 * data[2], data[3], data[4], data[5] + 256 * data[6]
        if not valid or age > 100:
            self.propose(5, ms)
            return
        matches = [speed for t, c, speed in self.history if c == counter
                   and 0 <= ms - t <= 102 and abs(ms - t - age) <= 2]
        if len(matches) != 1:
            self.propose(5, ms)
            return
        parent = matches[0]
        parent_bad, mismatch = parent < 0 or parent > 50, display != parent
        state = 4 if parent_bad and mismatch else 2 if parent_bad else 3 if mismatch else 1
        self.propose(state, ms)

    def coverage(self, ms):
        if ms < 500:
            return
        brake_missing = self.last_brake is None or ms - self.last_brake > 150
        dash_missing = self.last_dashboard is None or ms - self.last_dashboard > 350
        if dash_missing:
            self.propose(6, ms)
        elif brake_missing:
            self.propose(5, ms)

    def feed(self, ms, cid, dlc, remote, data):
        self.counts[cid] += 1
        if cid == 0x120:
            self.brake(ms, dlc, remote, data)
        elif cid == 0x200:
            self.dashboard(ms, dlc, remote, data)


def csv_frames(path):
    with path.open(newline='') as f:
        for row in csv.DictReader(f):
            yield (int(row['timestamp_us']), int(row['can_id'], 0), int(row['dlc']),
                   bool(int(row['remote'])), bytes.fromhex(row['data_hex']), row['direction'])


def blf_frames(path):
    sys.path.insert(0, str(Path(__file__).resolve().parent / '_lib'))
    from ecu_detector import BLFReader
    for f in BLFReader(path):
        if f.channel == 1 and not f.extended and f.can_id in (0x120, 0x200):
            # CAPL timeNow()/this.time use 10-us ticks; retain 10-us resolution.
            yield ((f.ns // 10000) * 10, f.can_id, f.dlc, f.remote, f.data, 'Tx' if f.tx else 'Rx')


def evaluate(path, direction='auto'):
    reader = csv_frames if path.suffix.lower() == '.csv' else blf_frames
    directions = collections.Counter(x[5] for x in reader(path))
    if direction == 'auto':
        if len(directions) != 1:
            raise ValueError('Choose --direction Tx or Rx: capture has zero or multiple direction streams. Do not count Tx/Rx duplicates twice.')
        direction = next(iter(directions))
    monitor = Localizer()
    next_watchdog_us, last_us, frames = 50_000, -1, 0
    for us, cid, dlc, remote, data, d in reader(path):
        if d != direction:
            continue
        if us < last_us:
            raise ValueError('Timestamp regression: do not concatenate/restart traces without separate runs.')
        # Offline CANoe event ordering at identical times is unspecified. Replay
        # frame before watchdog at equality; host parity uses non-colliding times.
        while next_watchdog_us < us:
            monitor.coverage(next_watchdog_us / 1000)
            next_watchdog_us += 50_000
        monitor.feed(us / 1000, cid, dlc, remote, data)
        last_us, frames = us, frames + 1
    if not frames:
        raise ValueError('No selected Brake/Dashboard frames. Empty data is not NORMAL.')
    return {'source': str(path), 'source_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        'scope': 'SYNTHETIC host-model CSV' if path.suffix.lower() == '.csv' else 'recorded CAN BLF',
        'direction': direction, 'frames': frames, 'transitions': monitor.transitions,
        'final_state': STATES[monitor.state],
        'limits': ['Specified Brake-to-Dashboard speed dependency only.',
                   'Speed envelope 0..50 km/h is scenario-specific and provisional.',
                   'Outputs are probable data-path origins, not physical sender authentication.',
                   'No injection schedule or switches are read by the classifier.',
                   'No classification after EOF: total recording silence has unknown cause.',
                   'Event order at an exact watchdog/frame tie must be checked in native CANoe.']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--direction', choices=('auto', 'Tx', 'Rx'), default='auto')
    args = parser.parse_args()
    result = evaluate(args.input, args.direction)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / 'localization_result.json').write_text(json.dumps(result, indent=2) + '\n')
    with (args.output / 'localization_transitions.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=('time_s', 'state', 'label'))
        writer.writeheader()
        writer.writerows(result['transitions'])
    print(json.dumps({'frames': result['frames'], 'transitions': result['transitions']}, indent=2))


if __name__ == '__main__':
    main()
