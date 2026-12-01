#!/usr/bin/env python3
"""Exercise both CAPL programs in a simplified host scheduler, not Vector CANoe."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
sys.dont_write_bytecode=True
HERE=Path(__file__).resolve().parent
from verify_monitor_logic import parse_events


def section(text, marker):
 start=text.index('{',text.index(marker));depth=1;i=start+1
 while depth:
  if text[i]=='{':depth+=1
  elif text[i]=='}':depth-=1
  i+=1
 return text[start+1:i-1]


def convert(text):
 text=re.sub(r'\bmsTimer\b','int32_t',text)
 text=re.sub(r'\bdword\b','uint32_t',text)
 text=re.sub(r'\blong\b','int32_t',text)
 text=re.sub(r'\b(demoEngine|demoBrake|demoBody|demoDashboard)\.byte\(([^)]+)\)',r'\1.data[\2]',text)
 text=re.sub(r'output\((demoEngine|demoBrake|demoBody|demoDashboard)\)',r'host_output(&\1)',text)
 return text


def main():
 monitor=(HERE/'ECU_Write_Monitor.can').read_text();sender=(HERE/'Brake_Timing_Demo_Source.can').read_text()
 gv=section(monitor,'variables');sv=section(sender,'variables')
 sv=re.sub(r'message CAN1\.0x([0-9A-Fa-f]+) (\w+) = \{dlc = 8\};',r'struct HostMessage \2 = {0x\1, {0}};',sv)
 core='// Project-specific live demonstration'+monitor.split('// Project-specific live demonstration',1)[1].split('\non start',1)[0]
 sender_functions=sender.split('void updateDemoValues',1)[1].split('\non start',1)[0]
 sender_functions='void updateDemoValues'+sender_functions
 harness=r'''#include <stdio.h>
#include <stdint.h>
#include <stdarg.h>
#include <assert.h>
static int32_t hostNowMs=0;
struct HostMessage {int32_t id; unsigned char data[8];};
static uint32_t timeNow(void) {return (uint32_t)hostNowMs*100;}
static void write(const char *format, ...) {va_list ap;va_start(ap,format);vprintf(format,ap);va_end(ap);puts("");}
#define setTimer(timer,delay) ((timer)=hostNowMs+(delay))
'''+convert(gv+sv+core)+r'''
static uint32_t outputFrames[4]={0,0,0,0};
static void host_output(struct HostMessage *m) {
 int32_t i=m->id==0x100?0:m->id==0x120?1:m->id==0x140?2:3;
 outputFrames[i]++;
 observeFrame(i,hostNowMs,8,0,m->data[0],m->data[1],m->data[2],m->data[3],m->data[4]);
}
'''+convert(sender_functions)
 for label,text,marker in [('monitor_start',monitor,'on start'),('sender_start',sender,'on start'),
  ('status_tick',monitor,'on timer statusTimer'),('engine_tick',sender,'on timer engineTxTimer'),
  ('brake_tick',sender,'on timer brakeTxTimer'),('body_tick',sender,'on timer bodyTxTimer'),
  ('dashboard_tick',sender,'on timer dashboardTxTimer'),('monitor_stop',monitor,'on stopMeasurement')]:
  harness+='\nstatic void '+label+'(void) {\n'+convert(section(text,marker))+'\n}\n'
 harness+=r'''
int main(void) {
 int32_t t,r,active=0;
 monitor_start();sender_start();
 for(t=1;t<=60000;t++) {
  hostNowMs=t;
  if(engineTxTimer==t) engine_tick();
  if(brakeTxTimer==t) brake_tick();
  if(bodyTxTimer==t) body_tick();
  if(dashboardTxTimer==t) dashboard_tick();
  if(statusTimer==t) status_tick();
 }
 monitor_stop();
 assert(outputFrames[0]==6000 && outputFrames[1]==5500 && outputFrames[2]==600 && outputFrames[3]==600);
 assert(demoBrakePeriod==10 && demoFaultActive==0);
 assert(gEpisodes[1][0]==1 && gViolations[1][0]==500);
 for(t=0;t<4;t++)for(r=0;r<8;r++) {
  active+=gActive[t][r];
  if(t!=1 || r!=0)assert(gViolations[t][r]==0);
 }
 assert(active==0);
 return 0;
}
'''
 tmp=HERE/'tmp';tmp.mkdir(exist_ok=True)
 (tmp/'live_demo_host.c').write_text(harness)
 subprocess.run(['clang','-std=c11','-O2','-Wall','-Wextra','-Werror',str(tmp/'live_demo_host.c'),'-o',str(tmp/'live_demo_host')],check=True)
 run=subprocess.run([str(tmp/'live_demo_host')],text=True,capture_output=True,check=True)
 text=run.stdout;alerts=parse_events(text);recoveries=parse_events(text,True)
 assert alerts==[('40.020','BrakeECU','120','PERIOD')],alerts
 assert recoveries==[('50.030','BrakeECU','120','PERIOD')],recoveries
 assert text.count('Inject Brake ECU Timing Fault')==1
 assert text.count('Restore BrakeECU to 10 ms')==1
 for ecu in ['EngineECU','BrakeECU','BodyECU','DashboardECU']:
  assert re.search(re.escape(ecu)+r'\s+NORMAL',text.split('FAULT INJECTION')[0])
 assert re.search(r'BrakeECU\s+ANOMALY',text)
 assert 'Observed Period : 20.000 ms' in text
 (HERE/'Expected_Live_Demo_Output.txt').write_text('SIMPLIFIED HOST-SCHEDULER EXAMPLE ONLY; NOT RECORDED IN CANoe.\nActual arbitration, CANoe events, placement and timestamps require CANoe validation.\n\n'+text)
 report={'status':'passed','method':'Converted CAPL globals, functions and timer/start/stop bodies into C; simulated four timers and observer synchronously for 60 seconds. No bus arbitration or actual Vector event dispatch.',
  'source_hashes':{name:hashlib.sha256((HERE/name).read_bytes()).hexdigest() for name in ['ECU_Write_Monitor.can','Brake_Timing_Demo_Source.can']},
  'CAPL_compiled_in_CANoe':False,'executed_in_CANoe':False,'modeled_duration_s':60,'modeled_frames':12700,
  'modeled_stream_counts':{'0x100':6000,'0x120':5500,'0x140':600,'0x200':600},
  'command_changes':{'fault_on_s':40,'fault_off_s':50},'first_timing_alert_s':40.020,'recovery_after_three_valid_intervals_s':50.030,
  'expected_fault_ID':'0x120','expected_fault_type':'TIMING ANOMALY','timing_alert_episodes':1,'violating_intervals':500,
  'other_rule_violations':0,'all_rule_states_normal_at_end':True,
  'interpretation':'These are host-model results, not measured CANoe or hardware latency.'}
 (HERE/'Live_Demo_Host_Verification.json').write_text(json.dumps(report,indent=2)+'\n')
 print(json.dumps(report,indent=2))

if __name__=='__main__':main()
