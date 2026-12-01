import copy
import importlib.util
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ecu_detector import Detector, Frame, BLFReader, ParseError, analyze
BASELINE = json.loads((ROOT / 'ECU_Fingerprints.json').read_text())


def frame(tick, cid=0x100, counter=None, rpm=900, dlc=8, channel=1, extended=False):
    data = bytearray(8)
    if cid == 0x100:
        data[:2] = rpm.to_bytes(2, 'little')
        data[3] = 85
    if cid in (0x100, 0x120):
        data[4] = (tick - 1) % 256 if counter is None else counter
    return Frame(tick * 10000000 + {0x100: 244000, 0x120: 494000,
                 0x140: 740000, 0x200: 992000}.get(cid, 0), channel, cid,
                 extended, True, dlc, bytes(data[:min(dlc, 8)]))


def normal_run(engine_filter=None, brake_offset=None):
    frames = []
    for tick in range(1, 301):
        e = frame(tick)
        if engine_filter is None or engine_filter(tick):
            frames.append(e)
        b = frame(tick, 0x120)
        if brake_offset:
            b = Frame(b.ns + brake_offset(tick), b.channel, b.can_id, b.extended,
                      b.tx, b.dlc, b.data)
        frames.append(b)
        if tick % 10 == 0:
            frames.extend([frame(tick, 0x140), frame(tick, 0x200)])
    return sorted(frames, key=lambda f: f.ns)


def run(frames, **kwargs):
    detector = Detector(BASELINE, **kwargs)
    for f in frames:
        detector.feed(f)
    return detector.finish()


class BehaviorTests(unittest.TestCase):
    def test_normal_including_counter_wrap(self):
        result = run(normal_run())
        self.assertEqual(result['anomaly_event_groups'], 0)
        self.assertEqual(result['streams'][0]['counter_wraps_excluding_gaps'], 1)

    def test_frozen_counter_separate_from_timing(self):
        frames = [Frame(f.ns, f.channel, f.can_id, f.extended, f.tx, f.dlc,
                  f.data[:4] + b'\x00' + f.data[5:]) if f.can_id == 0x100 else f
                  for f in normal_run()]
        result = run(frames)
        self.assertEqual({e['kind'] for e in result['events']}, {'counter_repeat'})
        self.assertEqual(result['events'][0]['occurrences'], 299)

    def test_payload_range_with_normal_sequence(self):
        frames = [Frame(f.ns, f.channel, f.can_id, f.extended, f.tx, f.dlc,
                  (7000).to_bytes(2, 'little') + f.data[2:]) if f.can_id == 0x100 else f
                  for f in normal_run()]
        result = run(frames)
        self.assertEqual({e['kind'] for e in result['events']}, {'signal_range'})
        self.assertEqual(result['events'][0]['occurrences'], 300)

    def test_20ms_cadence_and_collateral_brake_jitter(self):
        values = normal_run(engine_filter=lambda tick: tick % 2 == 0,
                            brake_offset=lambda tick: -240000 if tick % 2 else 0)
        # Preserve +1 for each transmitted engine frame, not for each nominal 10-ms slot.
        count = 0
        frames = []
        for f in values:
            if f.can_id == 0x100:
                f = Frame(f.ns, f.channel, f.can_id, f.extended, f.tx, f.dlc,
                          f.data[:4] + bytes([count % 256]) + f.data[5:])
                count += 1
            frames.append(f)
        result = run(frames)
        self.assertEqual({e['kind'] for e in result['events']}, {'period_deviation'})
        self.assertEqual({e['can_id'] for e in result['events']}, {'0x100'})
        self.assertGreater(result['streams'][1]['baseline_envelope_exceedances_diagnostic_only'], 0)

    def test_shared_gap_resets_counter_and_timing_state(self):
        before = normal_run()
        shifted = [Frame(f.ns + 10000000000, f.channel, f.can_id, f.extended,
                         f.tx, f.dlc, f.data) for f in normal_run()]
        result = run(before + shifted)
        self.assertEqual(result['anomaly_event_groups'], 0)
        self.assertEqual([e['kind'] for e in result['events']], ['recording_gap'])

    def test_single_stream_timeout_is_not_shared_gap(self):
        result = run(normal_run(engine_filter=lambda tick: tick < 20 or tick > 50))
        kinds = {e['kind'] for e in result['events']}
        self.assertIn('stream_timeout', kinds)
        self.assertNotIn('recording_gap', kinds)

    def test_same_id_different_format_is_not_merged(self):
        frames = normal_run()
        original = frames[0]
        frames[0] = Frame(original.ns, 1, 0x100, True, True, 8, original.data)
        result = run(frames)
        self.assertIn('unexpected_stream', {e['kind'] for e in result['events']})

    def test_short_payload_flags_dlc_and_does_not_crash(self):
        frames = normal_run()
        frames[0] = frame(1, dlc=2)
        result = run(frames)
        self.assertIn('dlc_or_frame_type', {e['kind'] for e in result['events']})

    def test_boolean_states_allowed_beyond_observed_zero(self):
        frames = [Frame(f.ns, f.channel, f.can_id, f.extended, f.tx, f.dlc,
                        b'\x01' + f.data[1:]) if f.can_id in (0x140, 0x200) else f
                  for f in normal_run()]
        self.assertEqual(run(frames)['anomaly_event_groups'], 0)

    def test_in_range_frozen_signal_can_require_scenario_context(self):
        f = frame(600, rpm=900)
        self.assertNotIn('signal_range', {e['kind'] for e in run([f])['events']})
        self.assertIn('scenario_mismatch', {e['kind'] for e in run([f], scenario_model=True)['events']})

    def test_reordered_input_is_reported(self):
        frames = normal_run()
        frames[0], frames[1] = frames[1], frames[0]
        self.assertIn('timestamp_regression', {e['kind'] for e in run(frames)['events']})


def object_bytes(ns, counter):
    return struct.pack('<4sHHLLLHHQHBBL8s', b'LOBJ', 32, 1, 48, 86,
                       2, 0, 0, ns, 1, 1, 8, 0x100,
                       b'\x84\x03\x00\x55' + bytes([counter]) + b'\x00\x00\x00')


def blf_bytes(chunks):
    container_data = bytearray()
    for chunk in chunks:
        payload = struct.pack('<H6xL4x', 2, len(chunk)) + zlib.compress(chunk)
        size = 16 + len(payload)
        container_data += struct.pack('<4sHHLL', b'LOBJ', 16, 1, size, 10) + payload + bytes(size % 4)
    h = struct.pack('<4sLBBBBBBBBQQLL8H8H', b'LOGG', 144,
                    *([0] * 8), 144 + len(container_data), 0, 2, 0,
                    *([0] * 16))
    return h + bytes(144 - len(h)) + container_data


class ReaderTests(unittest.TestCase):
    def test_split_object_across_compressed_containers(self):
        data = object_bytes(10000000, 0) + object_bytes(20000000, 1)
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / 'split.blf'
            p.write_bytes(blf_bytes([data[:55], data[55:]]))
            reader = BLFReader(p)
            values = list(reader)
            self.assertEqual([v.ns for v in values], [10000000, 20000000])
            self.assertEqual([v.data[4] for v in values], [0, 1])
            self.assertTrue(reader.audit['complete'])

    def test_truncation_fails_instead_of_reporting_clean(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / 'bad.blf'
            p.write_bytes(blf_bytes([object_bytes(10000000, 0)])[:-5])
            with self.assertRaises((ParseError, zlib.error)):
                list(BLFReader(p))

    def test_empty_capture_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / 'empty.blf'
            p.write_bytes(blf_bytes([]))
            with self.assertRaises(ParseError):
                analyze(p, ROOT / 'ECU_Fingerprints.json')


if __name__ == '__main__':
    unittest.main()
