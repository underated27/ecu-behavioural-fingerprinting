#!/usr/bin/env python3
"""Verify four live-demo fault modes in a simplified host scheduler, NOT CANoe."""
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
sys.dont_write_bytecode=True
HERE=Path(__file__).resolve().parent
from verify_monitor_logic import parse_events
from verify_live_demo import section,convert
sys.path.insert(0,str(HERE.parent/'Simulation_Validation'))
from run_validation import write_blf,TracingDetector,POLICY
from ecu_detector import Frame,save,BLFReader


def main():
 monitor=(HERE/'ECU_Write_Monitor.can').read_text();sender=(HERE/'Multi_Fault_Demo_Source.can').read_text()
 gv=section(monitor,'variables');sv=section(sender,'variables')
 sv=re.sub(r'message CAN1\.0x([0-9A-Fa-f]+) (\w+) = \{dlc = 8\};',r'struct HostMessage \2 = {0x\1, {0}};',sv)
 core='// Project-specific live demonstration'+monitor.split('// Project-specific live demonstration',1)[1].split('\non start',1)[0]
 functions='void updateDemoValues'+sender.split('void updateDemoValues',1)[1].split('\non start',1)[0]
 harness=r'''#include <stdio.h>
#include <stdint.h>
#include <stdarg.h>
#include <assert.h>
static int32_t hostNowMs=0;
static FILE *capture;
struct HostMessage {int32_t id; unsigned char data[8];};
struct Record {int32_t ms,id; unsigned char data[8];};
static uint32_t timeNow(void) {return (uint32_t)hostNowMs*100;}
static void write(const char *format, ...) {va_list ap;va_start(ap,format);vprintf(format,ap);va_end(ap);puts("");}
#define setTimer(timer,delay) ((timer)=hostNowMs+(delay))
'''+convert(gv+sv+core)+r'''
static uint32_t outputFrames[4]={0,0,0,0};
static void host_output(struct HostMessage *m) {
 int32_t i=m->id==0x100?0:m->id==0x120?1:m->id==0x140?2:3;
 struct Record record; record.ms=hostNowMs;record.id=m->id;
 for(int32_t j=0;j<8;j++)record.data[j]=m->data[j];
 assert(fwrite(&record,sizeof(record),1,capture)==1);
 outputFrames[i]++;
 observeFrame(i,hostNowMs,8,0,m->data[0],m->data[1],m->data[2],m->data[3],m->data[4]);
}
'''+convert(functions)
 for label,text,marker in [('monitor_start',monitor,'on start'),('sender_start',sender,'on start'),
  ('status_tick',monitor,'on timer statusTimer'),('engine_tick',sender,'on timer engineTxTimer'),
  ('brake_tick',sender,'on timer brakeTxTimer'),('body_tick',sender,'on timer bodyTxTimer'),
  ('dashboard_tick',sender,'on timer dashboardTxTimer'),('monitor_stop',monitor,'on stopMeasurement')]:
  harness+='\nstatic void '+label+'(void) {\n'+convert(section(text,marker))+'\n}\n'
 harness+=r'''
int main(int argc,char **argv) {
 int32_t t,r,active=0;
 if(argc!=2 || sizeof(struct Record)!=16) return 2;
 capture=fopen(argv[1],"wb");if(!capture)return 3;
 monitor_start();sender_start();
 for(t=1;t<=100000;t++) {
  hostNowMs=t;
  if(engineTxTimer==t)engine_tick();
  if(brakeTxTimer==t)brake_tick();
  if(bodyTxTimer==t)body_tick();
  if(dashboardTxTimer==t)dashboard_tick();
  if(statusTimer==t)status_tick();
 }
 monitor_stop();fclose(capture);
 assert(outputFrames[0]==9500 && outputFrames[1]==9500 && outputFrames[2]==1000 && outputFrames[3]==1000);
 assert(demoEnginePeriod==10 && demoBrakePeriod==10 && demoFaultMode==0);
 assert(gEpisodes[0][0]==1 && gViolations[0][0]==500);
 assert(gEpisodes[1][0]==1 && gViolations[1][0]==500);
 assert(gEpisodes[0][1]==1 && gViolations[0][1]==1000);
 assert(gEpisodes[0][4]==1 && gViolations[0][4]==1000);
 for(t=0;t<4;t++)for(r=0;r<8;r++) {
  active+=gActive[t][r];
  if(!((t==0 && (r==0 || r==1 || r==4)) || (t==1 && r==0)))assert(gViolations[t][r]==0);
 }
 assert(active==0);return 0;
}
'''
 tmp=HERE/'tmp';tmp.mkdir(exist_ok=True)
 (tmp/'multi_demo_host.c').write_text(harness)
 subprocess.run(['clang','-std=c11','-O2','-Wall','-Wextra','-Werror',str(tmp/'multi_demo_host.c'),'-o',str(tmp/'multi_demo_host')],check=True)
 run=subprocess.run([str(tmp/'multi_demo_host'),str(tmp/'multi_frames.bin')],text=True,capture_output=True,check=True)
 text=run.stdout;alerts=parse_events(text);recoveries=parse_events(text,True)
 expected_alerts=[('20.020','EngineECU','100','PERIOD'),('40.020','BrakeECU','120','PERIOD'),('60.010','EngineECU','100','COUNTER_REPEAT'),('80.000','EngineECU','100','RPM_RANGE')]
 expected_recoveries=[('30.030','EngineECU','100','PERIOD'),('50.030','BrakeECU','120','PERIOD'),('70.030','EngineECU','100','COUNTER_REPEAT'),('90.020','EngineECU','100','RPM_RANGE')]
 assert alerts==expected_alerts,alerts
 assert recoveries==expected_recoveries,recoveries
 assert text.count('FAULT INJECTION')==4 and text.count('FAULT REMOVAL')==4
 for ecu in ['EngineECU','BrakeECU','BodyECU','DashboardECU']:assert re.search(re.escape(ecu)+r'\s+NORMAL',text.split('FAULT INJECTION')[0])
 (HERE/'Expected_MultiFault_Output.txt').write_text('SIMPLIFIED HOST-SCHEDULER EXAMPLE ONLY; NOT RECORDED IN CANoe.\nActual CANoe event dispatch, arbitration and timestamps remain to be validated.\n\n'+text)
 frames=[Frame(ms*1000000,1,cid,False,True,8,data) for ms,cid,data in struct.iter_unpack('<ii8s',(tmp/'multi_frames.bin').read_bytes())]
 assert len(frames)==21000
 folder=HERE/'Multi_Fault_Replay';folder.mkdir(exist_ok=True)
 path=folder/'SYNTHETIC_four_faults_hostmodel.blf'
 write_blf(path,frames,{'case':'four_fault_live_source_hostmodel','role':'synthetic_faults','nominal_duration_s':100,
  'source':'C-converted CAPL source under simplified synchronous scheduler; NOT CANoe','wire_arbitration_modeled':False})
 assert list(BLFReader(path))==frames
 baseline=json.loads((HERE.parent/'ECU_Detector/ECU_Fingerprints.json').read_text())
 detector=TracingDetector(baseline,**POLICY)
 for f in frames:detector.feed(f)
 result=detector.finish();save(result,folder/'offline_result')
 required={('period_deviation','0x100',None):(20,30.06),('period_deviation','0x120',None):(40,50.06),('counter_repeat','0x100',None):(60,70.06),('signal_range','0x100','EngineRPM'):(80,90.06)}
 seen=set()
 for e in detector.trace:
  key=(e['kind'],e['can_id'],e['signal']);assert key in required,(key,e)
  lo,hi=required[key];assert lo<=e['observation_time_s']<=hi,(key,e)
  seen.add(key)
 assert seen==set(required) and result['anomaly_event_groups']==4 and result['coverage_event_groups']==0
 report={'status':'passed','provenance':'SYNTHETIC HOST MODEL; not CANoe or hardware measurements',
  'method':'Converted source/observer functions and timer bodies to C; synchronous 100-second scheduler; frame-by-frame checks and unchanged offline detector comparison. No bus arbitration.',
  'source_hashes':{name:hashlib.sha256((HERE/name).read_bytes()).hexdigest() for name in ['ECU_Write_Monitor.can','Multi_Fault_Demo_Source.can']},
  'CAPL_compiled_in_CANoe':False,'executed_in_CANoe':False,'modeled_duration_s':100,'frames':len(frames),
  'modeled_counts':{'0x100':9500,'0x120':9500,'0x140':1000,'0x200':1000},
  'fault_windows_s':{'Engine_timing':[20,30],'Brake_timing':[40,50],'Engine_counter_frozen':[60,70],'Engine_RPM_7000':[80,90]},
  'host_alerts':[{'time_s':float(t),'ECU':ecu,'CAN_ID':'0x'+cid,'rule':rule} for t,ecu,cid,rule in alerts],
  'host_recoveries':[{'time_s':float(t),'ECU':ecu,'CAN_ID':'0x'+cid,'rule':rule} for t,ecu,cid,rule in recoveries],
  'alert_episodes':4,'recovery_events':4,'unexpected_rule_violations':0,'all_rule_states_normal_at_end':True,
  'offline_comparison':{'anomaly_event_groups':4,'coverage_event_groups':0,'no_unexpected_keys_or_windows':True},
  'BLF':str(path.relative_to(HERE)),'BLF_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
  'limitations':['Host-model times are not measured CANoe/hardware latency.','The source is one CAPL node representing four message streams.','Replay encodes faults but does not issue live injection announcements.']}
 (HERE/'Multi_Fault_Host_Verification.json').write_text(json.dumps(report,indent=2)+'\n')
 (folder/'Labels_and_Verification.json').write_text(json.dumps(report,indent=2)+'\n')
 print(json.dumps({k:v for k,v in report.items() if k not in {'host_alerts','host_recoveries','limitations','method'}},indent=2))

if __name__=='__main__':main()
