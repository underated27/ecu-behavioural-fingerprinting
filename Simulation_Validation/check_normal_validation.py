#!/usr/bin/env python3
"""Check a fresh normal CANoe capture against the frozen simulation policy."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys
import zlib

HERE=Path(__file__).resolve().parent
PROJECT=HERE.parent
sys.path.insert(0,str(PROJECT/'ECU_Detector'))
from ecu_detector import BLFReader,analyze,save


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def synthetic_tag(path):
    with Path(path).open('rb') as f:
        header=f.read(8)
        if len(header)!=8 or header[:4]!=b'LOGG':return False
        f.seek(struct.unpack_from('<L',header,4)[0])
        base=f.read(16)
        if len(base)!=16:return False
        sig,hs,hv,size,typ=struct.unpack('<4sHHLL',base)
        if sig!=b'LOBJ' or typ!=10:return False
        payload=f.read(size-16)
        method=struct.unpack_from('<H',payload)[0]
        raw=zlib.decompress(payload[16:]) if method==2 else payload[16:]
        return b'ECU_SYNTHETIC_VALIDATION' in raw


def prefix_checks(candidate,training):
    other=iter(BLFReader(training));exact=True;payload=True;count=0
    try:
        for frame in BLFReader(candidate):
            ref=next(other,None)
            if ref is None:exact=payload=False;break
            exact &= frame==ref
            payload &= (frame.channel,frame.can_id,frame.extended,frame.tx,frame.dlc,frame.data)==(ref.channel,ref.can_id,ref.extended,ref.tx,ref.dlc,ref.data)
            count+=1
    finally:other.close()
    return {'timestamp_and_payload_training_prefix_match':bool(exact),
            'payload_sequence_training_prefix_match':bool(payload),'compared_frames':count}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',type=Path,required=True)
    p.add_argument('--provenance',type=Path,required=True)
    p.add_argument('--suite',type=Path,default=HERE/'Software_Run')
    p.add_argument('--output',type=Path,default=HERE/'CANoe_Normal_Validation')
    args=p.parse_args()
    frozen=json.loads((args.suite/'Frozen_Policy.json').read_text())
    if digest(PROJECT/'ECU_Detector/ecu_detector.py')!=frozen['detector_sha256']:
        p.error('Detector differs from the frozen validation version; create a new suite before evaluation.')
    if digest(args.suite/'Frozen_Baseline.json')!=frozen['baseline_sha256']:
        p.error('Frozen baseline integrity mismatch')
    notes=json.loads(args.provenance.read_text())
    result=analyze(args.input,args.suite/'Frozen_Baseline.json',**frozen['policy'])
    save(result,args.output)
    prefix=prefix_checks(args.input,PROJECT/'Logs/Normal_CAN_Traffic.blf')
    span=result['reader_audit'].get('header_span_s')
    generated=synthetic_tag(args.input)
    checks={
        'minimum_150_second_header_span':span is not None and span>=149.99,
        'all_expected_streams_observed':all(s['count']>0 for s in result['streams']),
        'no_anomaly_groups':result['anomaly_event_groups']==0,
        'no_coverage_groups':result['coverage_event_groups']==0,
        'not_exact_training_payload_prefix':not prefix['payload_sequence_training_prefix_match'],
        'no_embedded_synthetic_tag':not generated,
        'new_CAPL_run_declared':notes.get('new_canoe_capl_run') is True,
        'not_synthetic_replay_declared':notes.get('synthetic_replay') is False,
        'not_used_for_training_or_tuning_declared':notes.get('used_for_training_or_tuning') is False,
        'setup_changes_documented':bool(notes.get('setup_changes','').strip()),
    }
    report={'software_checks_passed':all(checks.values()),'checks':checks,'prefix_comparison':prefix,
            'input':result['input'],'declared_provenance':notes,'hardware_ready':False,
            'scope':'Provenance fields are user declarations, not independently verified. Supervisor confirmation and CANoe replay/demo sign-off remain required.',
            'policy_tuning_note':'If this held-out capture fails, diagnose on separate calibration data; do not tune to it and then call it held-out.'}
    (args.output/'Normal_Validation_Checks.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
    return 0 if report['software_checks_passed'] else 1


if __name__=='__main__':sys.exit(main())
