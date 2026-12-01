#!/usr/bin/env python3
"""Generate a labeled synthetic BrakeStatus 20-ms replay and check its actual bytes."""
import hashlib
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
sys.dont_write_bytecode=True
sys.path.insert(0,str(HERE.parent/'Simulation_Validation'))
from run_validation import generate_frames,write_blf,TracingDetector,score,POLICY
from ecu_detector import Frame,BLFReader,save


def main():
 out=HERE/'Brake_Timing_Replay';out.mkdir(exist_ok=True)
 original,profile=generate_frames({'name':'normal_reference'},101)
 frames=[];counter=None
 for f in original:
  if f.can_id==0x120:
   tick=f.ns//10000000
   if 4000<=tick<5000 and (tick-4000)%2==1:continue
   b=bytearray(f.data)
   counter=b[4] if counter is None else (counter+1)%256
   b[4]=counter
   f=Frame(f.ns,f.channel,f.can_id,f.extended,f.tx,f.dlc,bytes(b),f.remote)
  frames.append(f)
 path=out/'SYNTHETIC_brake_period_20ms_seed101.blf'
 write_blf(path,frames,{'case':'brake_period_20ms','seed':101,'role':'synthetic_fault','fault_window_s':[40,50],
   'note':'No fault-injection Write announcement during replay; use the paired live CAPL source for that.'})
 parsed=list(BLFReader(path));assert parsed==frames
 baseline=json.loads((HERE.parent/'ECU_Detector/ECU_Fingerprints.json').read_text())
 detector=TracingDetector(baseline,**POLICY)
 for f in parsed:detector.feed(f)
 result=detector.finish();save(result,out/'offline_result')
 scored=score({'name':'brake_period_20ms','expected':[('period_deviation','0x120',None)]},detector.trace)
 assert scored['passed'],scored
 events=result['events'];assert len(events)==1 and events[0]['can_id']=='0x120'
 labels={'provenance':'SYNTHETIC SOFTWARE TEST; NOT CAPTURED IN CANoe','case':'brake_period_20ms','seed':101,
  'duration_nominal_s':125,'fault_window_nominal_s':[40,50],'nominal_period_ms':10,'fault_period_ms':20,
  'CAN_ID':'0x120','ECU':'BrakeECU','normal_profile':profile,'counter_policy':'increments per transmitted frame; normal modulo-256 wrap',
  'frame_count':len(frames),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
  'CANoe_open_or_replay_performed':False,'injection_announcement':'Live CAPL source only; replay observer does not invent an injection command.',
  'wire_arbitration_modeled':False,'offline_score':scored}
 (out/'Labels_and_Verification.json').write_text(json.dumps(labels,indent=2)+'\n')
 print(json.dumps({k:v for k,v in labels.items() if k not in {'offline_score','normal_profile'}},indent=2))

if __name__=='__main__':main()
