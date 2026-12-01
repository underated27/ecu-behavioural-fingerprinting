#!/usr/bin/env python3
"""Exercise actual CAPL functions via C conversion, not the Vector compiler.

No wire-level arbitration is modeled. Explicit delayed delivery and receiver-order
variations test the causal data flow without giving the observer fault controls.
"""
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
sys.dont_write_bytecode = True
from evaluate_localization import evaluate

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / '04_Host_Validation'


def section(text, marker):
    a = text.index('{', text.index(marker))
    depth, b = 1, a + 1
    while depth:
        depth += (text[b] == '{') - (text[b] == '}')
        b += 1
    return text[a+1:b-1]


def convert(text):
    text = re.sub(r'message CAN1\.0x([0-9A-Fa-f]+) (\w+);', r'struct HostMessage \2 = {0x\1, 8, {0}};', text)
    text = re.sub(r'\bmsTimer\b', 'int64_t', text)
    text = re.sub(r'\bdword\b', 'uint32_t', text)
    text = re.sub(r'\blong\b', 'int32_t', text)
    text = re.sub(r'\b(b_msg|d_msg)\.byte\(([^)]+)\)', r'\1.data[\2]', text)
    text = re.sub(r'output\((b_msg|d_msg)\)', r'host_output(&\1)', text)
    text = re.sub(r'this\.byte\(([^)]+)\)', r'hostRx.data[\1]', text)
    text = text.replace('this.dir', 'hostRx.dir').replace('this.dlc', 'hostRx.dlc')
    text = text.replace('this.rtr', 'hostRx.rtr').replace('this.time', 'hostRx.time')
    return text


def main():
    OUT.mkdir(exist_ok=True)
    names = ('BrakeECU_v2.can', 'DashboardECU_v2.can', 'LocalizationMonitor_v2.can')
    brake, dash, monitor = [ (BASE / '01_CAPL' / n).read_text() for n in names ]
    globals_c = convert('\n'.join(section(x, 'variables') for x in (brake, dash, monitor)))
    monitor_core = convert(monitor[monitor.index('void m_publish'):monitor.index('\non start')])
    monitor_core = monitor_core.replace('m_state = state;', 'm_state = state; host_state(state, nowMs);')
    c = r'''#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdarg.h>
#include <string.h>
#include <assert.h>
#define rx 0
#define tx 1
struct HostMessage {int32_t id, dlc; unsigned char data[8];};
struct HostRx {int32_t dir,dlc,rtr; uint32_t time; unsigned char data[8];};
static struct HostRx hostRx;
static int64_t hostNowUs;
static int hostQuiet=0, hostOrder=0;
static int hostDelayUs=240;
static FILE *hostCapture, *hostStates;
static uint32_t timeNow(void) { return (uint32_t)(hostNowUs/10); }
static void write(const char *format, ...) {
 if(hostQuiet)return;
 va_list ap;va_start(ap,format);vprintf(format,ap);va_end(ap);puts("");
}
#define setTimer(timer,delay) ((timer)=hostNowUs+(int64_t)(delay)*1000)
static void host_state(int state,double ms) {
 if(hostStates)fprintf(hostStates,"%.6f,%d\n",ms/1000,state);
}
static void host_output(struct HostMessage *m);
''' + globals_c + '\n' + monitor_core
    handlers = [('b_start',brake,'on start'),('b_tick',brake,'on timer b_txTimer'),
        ('d_start',dash,'on start'),('d_tick',dash,'on timer d_txTimer'),
        ('d_receive',dash,'on message CAN1.0x120'),
        ('m_start',monitor,'on start'),('m_tick',monitor,'on timer m_watchdog'),
        ('m_brake',monitor,'on message CAN1.0x120'),('m_dashboard',monitor,'on message CAN1.0x200')]
    for name,text,marker in handlers:
        c += '\nstatic void '+name+'(void) {\n'+convert(section(text,marker))+'\n}\n'
    c += r'''
struct Queued {struct HostMessage msg; int64_t due;};
static struct Queued queue[16];static int qlen;
static void host_output(struct HostMessage *m) {
 assert(qlen<16);queue[qlen].msg=*m;queue[qlen].due=hostNowUs+hostDelayUs;qlen++;
}
static void deliver(struct HostMessage *m) {
 hostRx.dir=rx;hostRx.dlc=m->dlc;hostRx.rtr=0;hostRx.time=timeNow();
 memcpy(hostRx.data,m->data,8);
 if(hostCapture) {
  fprintf(hostCapture,"%lld,0x%X,%d,0,",(long long)hostNowUs,m->id,m->dlc);
  for(int j=0;j<8;j++)fprintf(hostCapture,"%02x",m->data[j]);
  fprintf(hostCapture,",Tx\n");
 }
 if(m->id==0x120) {
  if(hostOrder==0){m_brake();d_receive();}else{d_receive();m_brake();}
 }else if(m->id==0x200)m_dashboard();
}
static void reset(void) {hostNowUs=0;qlen=0;m_start();}
static void parent(double ms,int speed,int counter) {
 hostNowUs=(int64_t)(ms*1000);m_observeBrake(ms,8,0,speed,counter);
}
static void child(double ms,int speed,int counter,int age,int valid,int version) {
 hostNowUs=(int64_t)(ms*1000);m_observeDashboard(ms,8,0,speed,counter,valid,age,version);
}
static int tests=0;
static void units(void) {
 hostQuiet=1;
 reset();for(int i=0;i<3;i++){parent(100+i*100,20,i);child(105+i*100,20,i,5,1,2);}assert(m_state==1);tests++;
 reset();for(int i=0;i<2;i++){parent(100+i*100,200,i);child(105+i*100,200,i,5,1,2);}assert(m_state==2);tests++;
 reset();for(int i=0;i<2;i++){parent(100+i*100,20,i);child(105+i*100,200,i,5,1,2);}assert(m_state==3);tests++;
 reset();for(int i=0;i<2;i++){parent(100+i*100,20,i);child(105+i*100,25,i,5,1,2);}assert(m_state==3);tests++;
 reset();parent(100,200,1);child(105,150,1,5,1,2);assert(m_state==4);tests++;
 reset();parent(100,20,1);child(205,20,1,105,1,2);assert(m_state==5);tests++;
 reset();parent(100,20,1);child(105,65535,1,5,0,2);assert(m_state==5);tests++;
 reset();parent(100,20,1);parent(101,20,1);child(105,20,1,4,1,2);assert(m_state==5);tests++;
 reset();parent(100,20,10);parent(110,30,11);
 child(115,20,10,15,1,2);child(116,20,10,16,1,2);child(117,20,10,17,1,2);assert(m_state==1);tests++;
 reset();for(int i=0;i<300;i++){parent(100+i*10,20,i%256);child(105+i*10,20,i%256,5,1,2);}assert(m_state==1);tests++;
 reset();parent(100,20,1);child(105,20,1,5,1,0);assert(m_state==7);tests++;
 reset();m_observeDashboard(105,4,0,0,0,0,0,2);assert(m_state==7);tests++;
 reset();m_observeBrake(100,8,1,20,1);assert(m_state==7);tests++;
 reset();parent(100,20,1);child(105,20,1,5,2,2);assert(m_state==7);tests++;
 reset();m_checkCoverage(500);assert(m_state==6);tests++;
 reset();parent(495,20,1);m_checkCoverage(500);assert(m_state==6);tests++;
 reset();parent(300,20,1);child(305,20,1,5,1,2);m_checkCoverage(500);assert(m_state==5);tests++;
 reset();for(int i=0;i<3;i++){parent(100+i*100,20,i);child(105+i*100,20,i,5,1,2);}assert(m_state==1);
 for(int i=0;i<2;i++){parent(400+i*100,200,i+3);child(405+i*100,200,i+3,5,1,2);}assert(m_state==2);
 for(int i=0;i<2;i++){parent(600+i*100,20,i+5);child(605+i*100,20,i+5,5,1,2);}assert(m_state==2);
 parent(800,20,7);child(805,20,7,5,1,2);assert(m_state==1);tests++;
 reset();memset(&hostRx,0,sizeof(hostRx));hostRx.dir=tx;hostRx.dlc=8;m_brake();m_dashboard();assert(!m_brakeSeen&&!m_dashboardSeen);tests++;
 reset();parent(100,20,1);child(105,200,1,5,1,2);child(106,200,99,6,1,2);assert(m_state==5&&m_pendingCount==0);tests++;
 reset();parent(100,20,1);child(105,20,99,5,1,2);assert(m_state==5);tests++;
 hostQuiet=0;printf("HOST UNIT CASES PASSED: %d\n",tests);
}
int main(int argc,char **argv) {
 assert(argc==5);units();hostOrder=atoi(argv[3]);hostDelayUs=atoi(argv[4]);
 hostCapture=fopen(argv[1],"w");hostStates=fopen(argv[2],"w");assert(hostCapture&&hostStates);
 fprintf(hostCapture,"timestamp_us,can_id,dlc,remote,data_hex,direction\n");
 fprintf(hostStates,"time_s,state\n");
 reset();b_start();d_start();
 while(1) {
  int64_t next=b_txTimer;
  if(d_txTimer<next)next=d_txTimer;if(m_watchdog<next)next=m_watchdog;
  for(int j=0;j<qlen;j++)if(queue[j].due<next)next=queue[j].due;
  if(next>80000000)break;assert(next>hostNowUs);hostNowUs=next;
  for(int j=0;j<qlen;){if(queue[j].due==next){struct HostMessage m=queue[j].msg;queue[j]=queue[--qlen];deliver(&m);}else j++;}
  if(b_txTimer==next)b_tick();if(d_txTimer==next)d_tick();if(m_watchdog==next)m_tick();
 }
 assert(m_state==1);fclose(hostCapture);fclose(hostStates);return 0;
}
'''
    source = OUT / 'host_model.c'
    source.write_text(c)
    executable = OUT / 'host_model'
    subprocess.run(['clang','-std=c11','-O2','-Wall','-Wextra','-Werror',str(source),'-o',str(executable)],check=True)
    runs=[]
    for order,delay in [(0,240),(1,240),(0,400)]:
        name=f'order{order}_delay{delay}us'
        capture=OUT/f'SYNTHETIC_{name}.csv'
        states=OUT/f'SYNTHETIC_{name}_states.csv'
        run=subprocess.run([str(executable),str(capture),str(states),str(order),str(delay)],capture_output=True,text=True)
        if run.returncode:
            raise RuntimeError(run.stderr + '\n' + run.stdout[-4000:])
        (OUT/f'SYNTHETIC_{name}_Write.txt').write_text('HOST MODEL ONLY; NOT RECORDED IN VECTOR CANoe.\n\n'+run.stdout)
        actual=[(float(r['time_s']),int(r['state'])) for r in csv.DictReader(states.open())]
        offline=evaluate(capture)
        expected=[(x['time_s'],x['state']) for x in offline['transitions']]
        assert len(actual)==len(expected),(actual,expected)
        assert all(a[1]==b[1] and abs(a[0]-b[0])<1e-6 for a,b in zip(actual,expected)),(actual,expected)
        assert [x[1] for x in actual]==[0,1,2,1,3,1,4,1,5,1],actual
        # Brake queues a final frame at exactly 80 s; it arrives after capture ends.
        assert offline['frames']==8298,offline['frames']
        (OUT/f'SYNTHETIC_{name}_offline.json').write_text(json.dumps(offline,indent=2)+'\n')
        runs.append({'name':name,'frames':offline['frames'],'C_CAPL_core_matches_Python_replay':True,
                     'state_sequence':[x[1] for x in actual],'transitions':offline['transitions']})
    report={'status':'passed','host_unit_cases':21,'automatic_schedule_variants':len(runs),
            'source_sha256':{n:hashlib.sha256((BASE/'01_CAPL'/n).read_bytes()).hexdigest() for n in names},
            'native_CANoe_compilation':False,'executed_in_CANoe':False,
            'method':'Convert actual CAPL variable/function/handler bodies into C; explicitly queue CAN deliveries; compare with offline Python observer.',
            'limitations':['No CAN wire arbitration, bit errors or Vector runtime/event-dispatch validation.',
                           'Host results are synthetic and do not establish real-world accuracy or latency.'],
            'runs':runs}
    (OUT/'Host_Validation.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({'status':'passed','unit_cases':21,'schedule_variants':len(runs),'frames_each':8298,'CANoe_tested':False},indent=2))


if __name__=='__main__':
    main()
