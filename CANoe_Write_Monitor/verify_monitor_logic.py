#!/usr/bin/env python3
"""Exercise the C-compatible CAPL logic on synthetic BLFs; NOT a CAPL compiler or CANoe test."""
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
sys.dont_write_bytecode=True
sys.path.insert(0,str(ROOT/'ECU_Detector'))
from ecu_detector import BLFReader

EXPECTED={
 'normal_reference':set(), 'normal_varied':set(),
 'engine_period_20ms':{'PERIOD'}, 'brake_period_20ms':{'PERIOD'}, 'counter_frozen':{'COUNTER_REPEAT'},
 'counter_jump':{'COUNTER_SEQUENCE'}, 'rpm_7000':{'RPM_RANGE'},
 'speed_200':{'SPEED_RANGE'}, 'engine_silence':{'MISSING_STREAM','PERIOD'},
 'wrong_dlc':{'DLC_OR_RTR'}, 'shared_observation_gap':set(),
 'rpm_and_counter':{'RPM_RANGE','COUNTER_REPEAT'},
 'policy_4pct_accepted':set(), 'policy_6pct_detected':{'PERIOD'},
}
IDS={0x100:0,0x120:1,0x140:2,0x200:3}

def parse_events(text, recovery=False):
 title='RECOVERED: RULE BACK WITHIN BASELINE' if recovery else 'ALERT: ANOMALY DETECTED'
 time_label='Recovery Time' if recovery else 'Detection Time'
 pattern=(re.escape(title)+r"\s+CAN ID\s*:\s*0x([0-9A-F]+)\s+Associated ECU\s*:\s*(\w+)"
          +r"\s+Rule Code\s*:\s*(\w+)\s+"+time_label+r"\s*:\s*([0-9.]+) s")
 return [(t,ecu,cid,rule) for cid,ecu,rule,t in re.findall(pattern,text)]

def main():
 tmp=HERE/'tmp';tmp.mkdir(exist_ok=True)
 source=(HERE/'ECU_Write_Monitor.can').read_text()
 variables=source.split('variables\n{\n',1)[1].split('\n}\n',1)[0]
 variables=variables.replace('  msTimer statusTimer;\n','')
 core=source.split('// Project-specific live demonstration',1)[1].split('\non start',1)[0]
 core='// Project-specific live demonstration'+core
 body=re.sub(r'\bdword\b','uint32_t',variables+'\n'+core)
 body=re.sub(r'\blong\b','int32_t',body)
 harness='''#include <stdio.h>
#include <stdint.h>
#include <stdarg.h>
static void write(const char *format, ...) {
 va_list ap; va_start(ap,format); vprintf(format,ap); va_end(ap); puts("");
}
'''+body+'''
struct Record { double ms; int32_t i,dlc,remote,b0,b1,b2,b3,b4; };
int main(int argc,char **argv) {
 struct Record x; FILE *f; double last=0, next=5000;
 if(argc!=2 || sizeof(x)!=40) return 2;
 f=fopen(argv[1],"rb"); if(!f) return 3; resetMonitor();
 while(fread(&x,sizeof(x),1,f)==1) {
  while(next<=x.ms) { printStatus(next); next+=5000; }
  observeFrame(x.i,x.ms,x.dlc,x.remote,x.b0,x.b1,x.b2,x.b3,x.b4); last=x.ms;
 }
 if(ferror(f)) return 4; fclose(f); printSummary(last); return 0;
}
'''
 (tmp/'monitor_host.c').write_text(harness)
 subprocess.run(['clang','-std=c11','-O2','-Wall','-Wextra','-Werror',str(tmp/'monitor_host.c'),'-o',str(tmp/'monitor_host')],check=True)
 manifest=json.loads((ROOT/'Simulation_Validation/Software_Run/Synthetic_Dataset_Manifest.json').read_text())
 entries=manifest['files']+[{'case':'brake_period_20ms','seed':101,'file':'SYNTHETIC_brake_period_20ms_seed101.blf','local_path':str(HERE/'Brake_Timing_Replay/SYNTHETIC_brake_period_20ms_seed101.blf')}];rows=[];frames_total=0
 for entry in entries:
  case=entry['case']
  if case not in EXPECTED:continue
  path=Path(entry['local_path']) if 'local_path' in entry else ROOT/'Simulation_Validation/Software_Run'/entry['file']
  data=bytearray();frames=0
  for f in BLFReader(path):
   if f.can_id not in IDS:continue
   b=list(f.data[:5])+[0]*5
   # Match the CAPL this.time 10-microsecond timestamp resolution.
   data.extend(struct.pack('<d8i',(f.ns//10000)/100.0,IDS[f.can_id],f.dlc,int(f.remote),*b[:5]));frames+=1
  (tmp/'frames.bin').write_bytes(data)
  run=subprocess.run([str(tmp/'monitor_host'),str(tmp/'frames.bin')],text=True,capture_output=True,check=True)
  text=run.stdout
  name=Path(entry['file']).stem
  (tmp/(name+'.txt')).write_text(text)
  alerts=parse_events(text)
  recovered=parse_events(text,True)
  kinds={a[3] for a in alerts}
  assert kinds==EXPECTED[case],(case,kinds,EXPECTED[case])
  assert len(alerts)==len(EXPECTED[case]),(case,'unexpected repetition',alerts)
  assert {r[3] for r in recovered}==EXPECTED[case],(case,'missing recovery',recovered)
  end=40.0 if case=='counter_jump' else (42.0 if case=='engine_silence' else 50.0)
  assert all(40<=float(a[0])<=end+0.06 for a in alerts),(case,alerts)
  assert all(end<=float(r[0])<=end+0.10 for r in recovered),(case,recovered)
  if case=='shared_observation_gap':assert '[COVERAGE] Discontinuous' in text
  row={'case':case,'seed':entry['seed'],'frames':frames,'alerts':len(alerts),'recoveries':len(recovered),'rules':sorted(kinds),'status':'passed'}
  rows.append(row);frames_total+=frames
  if case in {'rpm_7000','brake_period_20ms'} and entry['seed']==101:
   (HERE/('Expected_Write_Output_RPM7000.txt' if case=='rpm_7000' else 'Expected_Replay_Output_Brake20ms.txt')).write_text('HOST-LOGIC EXAMPLE FROM SYNTHETIC INPUT; NOT CAPTURED IN CANoe.\nCAPL startup lines are not exercised by this host harness.\nActual CANoe replay timestamps may differ.\n\n'+text)
 assert len(rows)==40, ('Expected 39 existing runs plus one Brake20ms run',len(rows))
 # Additional checks beyond the generated suite: malformed short DLC and temperature.
 def edge(records,rule):
  data=b''.join(struct.pack('<d8i',*r) for r in records)
  (tmp/'frames.bin').write_bytes(data)
  out=subprocess.run([str(tmp/'monitor_host'),str(tmp/'frames.bin')],text=True,capture_output=True,check=True).stdout
  kinds={e[3] for e in parse_events(out)}
  assert kinds=={rule},(rule,kinds)
  assert parse_events(out,True),(rule,'no recovery')
  return {'rule':rule,'status':'passed'}
 extras=[]
 # Keep other-stream missing deadlines beyond these short probes.
 extras.append(edge([(10,0,8,0,132,3,0,90,0),(20,0,8,0,132,3,0,85,1),(30,0,8,0,132,3,0,85,2),(40,0,8,0,132,3,0,85,3)],'TEMP_RANGE'))
 extras.append(edge([(10,0,4,0,0,0,0,0,0),(20,0,8,0,132,3,0,85,0),(30,0,8,0,132,3,0,85,1),(40,0,8,0,132,3,0,85,2)],'DLC_OR_RTR'))
 report={'status':'passed','method':'Extract C-compatible functions and globals from CAPL source, compile with clang, feed decoded BLF observations at 10-us resolution. CANoe event handlers and UI wiring are NOT executed.',
  'CAPL_compiled_in_CANoe':False,'CANoe_replay_performed':False,
  'source_sha256':hashlib.sha256((HERE/'ECU_Write_Monitor.can').read_bytes()).hexdigest(),
  'supported_scenario_runs':len(rows),'scenario_count':len(EXPECTED),'frames':frames_total,'extra_probes':extras,
  'outside_monitor_scope':['unknown CAN IDs','exact-CAPL in-range context model','physical sender identity','complete parity with offline detector'],
  'results':rows}
 (HERE/'Host_Logic_Verification.json').write_text(json.dumps(report,indent=2)+'\n')
 print(json.dumps({k:v for k,v in report.items() if k!='results'},indent=2))

if __name__=='__main__':main()
