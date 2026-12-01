#!/usr/bin/env python3
"""Generate explicitly synthetic BLFs and run predeclared software checks.

No hardware, CANoe automation, pip dependencies or detector modifications.
Generated results are software test evidence, never measured vehicle traffic.
"""
from __future__ import annotations
import argparse
import collections
import datetime
import hashlib
import json
from pathlib import Path
import random
import struct
import sys
import time
import zlib
import csv

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
sys.path.insert(0, str(PROJECT / 'ECU_Detector'))
from ecu_detector import BLFReader, Detector, Frame, save

TAG = 'ECU_SYNTHETIC_VALIDATION'
SEEDS = [101, 202, 303]
POLICY = {'period_tolerance_percent': 5.0, 'gap_s': 1.0, 'missing_periods': 3.0}
DURATION = 125
START, END = 40.0, 50.0
BASE = struct.Struct('<4sHHLL')
FH = struct.Struct('<4sLBBBBBBBBQQLL8H8H')
CASES = [
 {'name':'normal_reference', 'role':'synthetic_normal', 'expected':[], 'model':True},
 {'name':'normal_varied', 'role':'synthetic_normal', 'expected':[]},
 {'name':'engine_period_20ms', 'role':'synthetic_fault', 'expected':[('period_deviation','0x100',None)]},
 {'name':'counter_frozen', 'role':'synthetic_fault', 'expected':[('counter_repeat','0x100',None)]},
 {'name':'counter_jump', 'role':'synthetic_fault', 'expected':[('counter_sequence','0x100',None)]},
 {'name':'rpm_7000', 'role':'synthetic_fault', 'expected':[('signal_range','0x100','EngineRPM')]},
 {'name':'speed_200', 'role':'synthetic_fault', 'expected':[('signal_range','0x120','VehicleSpeed')]},
 {'name':'engine_silence', 'role':'synthetic_fault', 'expected':[('stream_timeout','0x100',None)],
  'secondary':[('period_deviation','0x100',None)], 'end':42.0},
 {'name':'unknown_id', 'role':'synthetic_fault', 'expected':[('unknown_can_id','0x555',None)]},
 {'name':'wrong_dlc', 'role':'synthetic_fault', 'expected':[('dlc_or_frame_type','0x100',None)]},
 {'name':'shared_observation_gap', 'role':'coverage_control', 'expected':[('recording_gap',None,None)],
  'end':42.0, 'max_delay_ms':2050.0},
 {'name':'rpm_stuck_in_range', 'role':'scenario_context_test', 'expected':[('scenario_mismatch','0x100','EngineRPM')],
  'start':5.0, 'end':8.0, 'model':True},
 {'name':'rpm_and_counter', 'role':'synthetic_fault', 'expected':[('signal_range','0x100','EngineRPM'),('counter_repeat','0x100',None)]},
 {'name':'policy_4pct_accepted', 'role':'policy_boundary_control', 'expected':[]},
 {'name':'policy_6pct_detected', 'role':'policy_boundary_control', 'expected':[('period_deviation','0x100',None)]},
]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def object_bytes(kind, ns, payload):
    payload += bytes((-len(payload)) % 4)
    size = 32 + len(payload)
    return BASE.pack(b'LOBJ',32,1,size,kind) + struct.pack('<LHHQ',2,0,0,ns) + payload


def systemtime(value):
    return (value.year,value.month,(value.weekday()+1)%7,value.day,
            value.hour,value.minute,value.second,value.microsecond//1000)


def write_blf(path, frames, metadata):
    """Focused Classical CAN writer with compressed containers and provenance."""
    text = json.dumps({'tag':TAG,'provenance':'SYNTHETIC SOFTWARE TEST - NOT CANOE/HARDWARE CAPTURE',
                       **metadata},sort_keys=True,separators=(',',':')).encode('ascii')
    raw = bytearray(object_bytes(65,0,struct.pack('<4L',0,0,len(text),0)+text))
    for f in frames:
        cid = f.can_id | (0x80000000 if f.extended else 0)
        payload = struct.pack('<HBBL8s',f.channel,(1 if f.tx else 0)|(128 if f.remote else 0),
                              f.dlc,cid,f.data.ljust(8,b'\0'))
        raw.extend(object_bytes(1,f.ns,payload))
    containers = bytearray()
    uncompressed_bytes = 144
    for pos in range(0,len(raw),131072):
        part = raw[pos:pos+131072]
        compressed = zlib.compress(part,6)
        size = 32 + len(compressed)
        containers.extend(BASE.pack(b'LOBJ',16,1,size,10))
        containers.extend(struct.pack('<H6xL4x',2,len(part)))
        containers.extend(compressed)
        containers.extend(bytes(size%4))
        uncompressed_bytes += 32+len(part)
    epoch = datetime.datetime(2026,10,16,tzinfo=datetime.timezone.utc)
    stop = epoch+datetime.timedelta(microseconds=frames[-1].ns//1000)
    # Application ID 0 denotes an unspecified writer, not CANoe impersonation.
    head = FH.pack(b'LOGG',144,0,0,0,0,2,6,8,1,144+len(containers),
                   uncompressed_bytes,len(frames)+1,0,*systemtime(epoch),*systemtime(stop))
    content = head + bytes(144-len(head)) + containers
    if path.exists() and path.read_bytes()!=content:
        raise RuntimeError(f'Refusing to replace different data: {path}; use a new suite directory')
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(content)


def model_values(ns, profile):
    tick = ns//100000000
    dwell, rpm_high, speed_high = profile
    phase = (tick//dwell)%5
    step = tick%dwell+1
    rpm = min(900+50*step,rpm_high) if phase==1 else max(rpm_high-50*step,900) if phase==3 else rpm_high if phase==2 else 900
    speed = min(2*step,speed_high) if phase==1 else max(speed_high-2*step,0) if phase==3 else speed_high if phase==2 else 0
    return int(rpm),int(speed),int(phase>=3)


def generate_frames(case,seed):
    rng = random.Random(seed)
    name = case['name'];start=int(case.get('start',START)*1e9);end=int(case.get('end',END)*1e9)
    profile = ((rng.choice([40,60,70]),rng.choice([2100,2300,2500]),rng.choice([30,40,50]))
               if name=='normal_varied' else (50,2500,50))
    frames=[]
    for cid,period,offset in [(0x100,10000000,244000),(0x120,10000000,494000),
                              (0x140,100000000,744000),(0x200,100000000,994000)]:
        nominal=period;last_counter=None;initial=(254+seed)%256;jumped=False
        while nominal<=DURATION*1000000000:
            active=start<=nominal<end
            rpm,speed,brake=model_values(nominal,profile)
            data=bytearray(8)
            if cid==0x100:
                if active and name in ('rpm_7000','rpm_and_counter'):rpm=7000
                if active and name=='rpm_stuck_in_range':rpm=900
                data[:2]=rpm.to_bytes(2,'little');data[3]=85
            elif cid==0x120:
                if active and name=='speed_200':speed=200
                data[0]=brake;data[1:3]=speed.to_bytes(2,'little')
            elif cid==0x140:
                data[0]=int(name=='normal_varied' and speed==0 and (nominal//7000000000)%2==1)
            else:
                data[0]=int(name=='normal_varied' and speed==0 and (nominal//11000000000)%2==1)
            silent = active and name=='engine_silence' and cid==0x100
            if cid in (0x100,0x120):
                freeze=active and cid==0x100 and name in ('counter_frozen','rpm_and_counter')
                value=initial if last_counter is None else last_counter if freeze else (last_counter+1)%256
                if active and name=='counter_jump' and cid==0x100 and not jumped:
                    value=(value+5)%256;jumped=True
                data[4]=value
                if not silent:last_counter=value
            dlc=4 if active and name=='wrong_dlc' and cid==0x100 else 8
            ns=nominal+offset+rng.randint(-8,8)*1000
            hidden=active and name=='shared_observation_gap'
            if not silent and not hidden:
                frames.append(Frame(ns,1,cid,False,True,dlc,bytes(data[:dlc])))
            delta=period
            if cid==0x100 and active:
                if name=='engine_period_20ms':delta=20000000
                elif name=='policy_4pct_accepted':delta=10400000
                elif name=='policy_6pct_detected':delta=10600000
            nominal+=delta
    if name=='unknown_id':
        for ns in range(start,end,100000000):
            frames.append(Frame(ns+1250000,1,0x555,False,True,8,b'SYNTHETI'))
    frames.sort(key=lambda f:f.ns)
    return frames,{'dwell_100ms_ticks':profile[0],'rpm_high':profile[1],'speed_high':profile[2]}


class TracingDetector(Detector):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.trace=[];self.observation_ns=0
    def feed(self,frame):
        self.observation_ns=frame.ns
        return super().feed(frame)
    def flag(self,kind,frame,detail,signal='',occurrences=1):
        super().flag(kind,frame,detail,signal,occurrences)
        self.trace.append({'observation_time_s':self.observation_ns/1e9,'kind':kind,
                          'can_id':hex(frame.can_id) if frame else None,'signal':signal or None,
                          'occurrences':occurrences,'detail':detail})


def event_key(e):return e['kind'],e['can_id'],e['signal']


def score(case,trace):
    start=case.get('start',START);end=case.get('end',END)
    required=[tuple(v) for v in case['expected']]
    allowed=required+[tuple(v) for v in case.get('secondary',[])]
    # Predeclared 60-ms tail covers an interval ending just after fault recovery.
    # This is response matching, not an extension of the actual injected fault.
    window=(start,end+0.060)
    false=[e for e in trace if event_key(e) not in allowed or not window[0]<=e['observation_time_s']<=window[1]]
    objectives=[]
    for key in required:
        found=[e for e in trace if event_key(e)==key and window[0]<=e['observation_time_s']<=window[1]]
        first=min((e['observation_time_s'] for e in found),default=None)
        delay_ms=(first-start)*1000 if first is not None else None
        limit=case.get('max_delay_ms',50.0)
        objectives.append({'kind':key[0],'can_id':key[1],'signal':key[2],
                           'found':bool(found),'first_observation_s':first,
                           'modeled_trace_response_ms':delay_ms,'acceptance_limit_ms':limit,
                           'within_predeclared_limit':delay_ms is not None and 0<=delay_ms<=limit,
                           'flagged_observations':sum(e['occurrences'] for e in found)})
    passed=not false and all(o['within_predeclared_limit'] for o in objectives)
    return {'passed':passed,'objectives':objectives,'unexpected_alert_observations':len(false),
            'unexpected_examples':false[:5],'response_matching_window_s':list(window),
            'latency_scope':'Modeled injection-to-observation timestamp delay in a generated trace, NOT CPU/online/hardware latency'}


def run(root,seeds):
    root.mkdir(parents=True,exist_ok=True)
    baseline_path=PROJECT/'ECU_Detector/ECU_Fingerprints.json'
    baseline_bytes=baseline_path.read_bytes();baseline=json.loads(baseline_bytes)
    frozen={'detector_sha256':sha(PROJECT/'ECU_Detector/ecu_detector.py'),
            'baseline_sha256':hashlib.sha256(baseline_bytes).hexdigest(),'policy':POLICY,
            'scenario_model':'enabled only for explicitly labeled exact-CAPL cases',
            'status':'frozen before test generation; provisional engineering policy, not field calibrated'}
    frozen_path=root/'Frozen_Policy.json'
    if frozen_path.exists() and json.loads(frozen_path.read_text())!=frozen:
        raise RuntimeError('Detector, baseline or policy differs from the frozen suite. Use --output with a new directory.')
    frozen_path.write_text(json.dumps(frozen,indent=2)+'\n')
    (root/'Frozen_Baseline.json').write_bytes(baseline_bytes)
    rows=[];manifest=[]
    for case in CASES:
        for seed in seeds:
            stem=f"SYNTHETIC_{case['name']}_seed{seed}"
            path=root/'generated_blfs'/f'{stem}.blf'
            labels={'provenance':'SYNTHETIC - SOFTWARE TEST, NOT MEASURED CANOE OR HARDWARE',
                    'case':case['name'],'seed':seed,'duration_nominal_s':DURATION,'role':case['role'],
                    'fault_window_nominal_s':[case.get('start',START),case.get('end',END)] if case['expected'] else None,
                    'expected_primary_rules':case['expected'],'allowed_secondary_rules':case.get('secondary',[]),
                    'scenario_model_enabled':bool(case.get('model')),
                    'generator_limitations':'Timer-level synthetic data with bounded timestamp perturbation. No wire-level arbitration, clock drift, electrical errors or CANoe execution is modeled.',
                    'nominal_epoch':'2026-10-16T00:00:00Z; assigned synthetic timestamp anchor, not a capture clock'}
            frames,profile=generate_frames(case,seed)
            labels['normal_profile']=profile
            write_blf(path,frames,{'case':case['name'],'seed':seed,'role':case['role']})
            labels['blf_sha256']=sha(path);labels['frame_count']=len(frames)
            label_path=root/'labels'/f'{stem}.json';label_path.parent.mkdir(exist_ok=True)
            label_path.write_text(json.dumps(labels,indent=2)+'\n')
            detector=TracingDetector(baseline,**POLICY,scenario_model=bool(case.get('model')))
            reader=BLFReader(path);count=0
            # Verify generated bytes round-trip exactly before scoring behavior.
            for index,frame in enumerate(reader):
                if frame!=frames[index]:raise RuntimeError(f'BLF round-trip mismatch: {stem}:{index}')
                detector.feed(frame);count+=1
            if count!=len(frames):raise RuntimeError(f'Frame count mismatch: {stem}')
            result=detector.finish();result['input_provenance']=labels['provenance'];result['reader_audit']=reader.audit
            scored=score(case,detector.trace)
            case_out=root/'results'/stem
            save(result,case_out)
            (case_out/'score.json').write_text(json.dumps(scored,indent=2,allow_nan=False)+'\n')
            with (case_out/'observation_trace.csv').open('w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=['observation_time_s','kind','can_id','signal','occurrences','detail']);w.writeheader()
                for e in detector.trace:w.writerow({**e,'detail':json.dumps(e['detail'],separators=(',',':'))})
            delays=[o['modeled_trace_response_ms'] for o in scored['objectives'] if o['modeled_trace_response_ms'] is not None]
            rows.append({'case':case['name'],'seed':seed,'role':case['role'],'frames':count,
                         'passed':scored['passed'],'primary_objectives':len(case['expected']),
                         'objectives_detected':sum(o['found'] for o in scored['objectives']),
                         'unexpected_alert_observations':scored['unexpected_alert_observations'],
                         'max_modeled_trace_response_ms':max(delays) if delays else '',
                         'scenario_model_enabled':bool(case.get('model')),'file':str(path.relative_to(root))})
            manifest.append({'file':str(path.relative_to(root)),'labels':str(label_path.relative_to(root)),
                             'sha256':labels['blf_sha256'],'case':case['name'],'seed':seed,'frames':count})
            print(f"{'PASS' if scored['passed'] else 'FAIL'} {stem}: {count:,} frames",flush=True)
    with (root/'Validation_Summary.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=rows[0].keys());w.writeheader();w.writerows(rows)
    summary={'provenance':'SYNTHETIC SOFTWARE VALIDATION ONLY',
             'scenario_count':len(CASES),'seeds':seeds,'files':len(rows),
             'passed':sum(r['passed'] for r in rows),'failed':sum(not r['passed'] for r in rows),
             'frames':sum(r['frames'] for r in rows),
             'primary_objectives':sum(r['primary_objectives'] for r in rows),
             'objectives_detected':sum(r['objectives_detected'] for r in rows),
             'unexpected_alert_observations':sum(r['unexpected_alert_observations'] for r in rows),
             'hardware_ready':False,'remaining_gates':['Fresh varied normal CANoe capture with provenance and frozen-policy evaluation',
                'Supervisor-observed CANoe import/replay and demonstration sign-off'],
             'limitations':['Generated cases do not establish independent CANoe/hardware FPR or generalization.',
                            'Modeled trace response times are not measured online/hardware detection latencies.',
                            'Generated files have not been opened or replayed by Vector CANoe in this environment.'],
             'results':rows}
    (root/'Validation_Summary.json').write_text(json.dumps(summary,indent=2,allow_nan=False)+'\n')
    (root/'Synthetic_Dataset_Manifest.json').write_text(json.dumps({'tag':TAG,'files':manifest,'policy':frozen},indent=2)+'\n')
    print(json.dumps({k:v for k,v in summary.items() if k!='results'},indent=2))
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=HERE/'Software_Run')
    parser.add_argument('--seeds',type=int,nargs='+',default=SEEDS)
    args=parser.parse_args()
    result=run(args.output.resolve(),args.seeds)
    return 1 if result['failed'] else 0


if __name__=='__main__':sys.exit(main())
