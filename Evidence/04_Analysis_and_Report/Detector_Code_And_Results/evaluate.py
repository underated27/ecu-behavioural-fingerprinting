#!/usr/bin/env python3
"""Run labeled project logs and produce an automated functional-check table."""
import argparse
import csv
import json
from pathlib import Path
import sys
from ecu_detector import analyze, save


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    here = Path(__file__).resolve().parent
    parser.add_argument('--logs-dir', required=True)
    parser.add_argument('--manifest', default=str(here / 'datasets.json'))
    parser.add_argument('--baseline', default=str(here / 'ECU_Fingerprints.json'))
    parser.add_argument('--output', default='batch_results')
    args = parser.parse_args(argv)
    cases = json.loads(Path(args.manifest).read_text(encoding='utf-8'))['datasets']
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    failed = False
    for case in cases:
        path = Path(args.logs_dir) / case['filename']
        print(f"Analyzing {case['name']}: {path}", flush=True)
        try:
            result = analyze(path, args.baseline)
            save(result, output / case['name'])
            anomalies = [e for e in result['events'] if e['severity'] == 'anomaly']
            expected = case['expected_kind']
            matches = [e for e in anomalies if e['kind'] == expected and e['can_id'] == case.get('can_id')
                       and (not case.get('signal') or e['signal'] == case['signal'])]
            other = [e for e in anomalies if e not in matches]
            passed = (bool(matches) and not other) if expected else not anomalies
            status = ('expected_behavior_observed' if passed else 'review_required')
            if result['coverage_event_groups']:
                status += '_with_coverage_events'
            rows.append({'dataset': case['name'], 'filename': case['filename'],
                         'frames': result['frames_seen'], 'expected_kind': expected or 'none',
                         'expected_can_id': case.get('can_id', ''),
                         'expected_rule_occurrences': sum(e['occurrences'] for e in matches),
                         'first_expected_flag_s': min((e['first_s'] for e in matches), default=''),
                         'other_anomaly_groups': len(other),
                         'coverage_groups': result['coverage_event_groups'],
                         'status': status, 'dataset_role': case['role']})
            failed |= not passed
        except Exception as error:
            failed = True
            rows.append({'dataset': case['name'], 'filename': case['filename'],
                         'status': 'analysis_failed', 'error': str(error)})
            print(f'  Analysis failed: {error}', file=sys.stderr)
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with (output / 'Evaluation_Summary.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    (output / 'Evaluation_Summary.json').write_text(json.dumps({
        'scope': 'Functional checks on named labeled logs; not independent accuracy/FPR/latency validation',
        'normal_independence': 'The supplied normal validation log exactly repeats the original training prefix',
        'results': rows}, indent=2) + '\n', encoding='utf-8')
    print(f'Functional-check table saved in {output.resolve()}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
