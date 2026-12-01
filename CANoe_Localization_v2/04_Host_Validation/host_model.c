#include <stdio.h>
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

  int64_t b_txTimer;
  struct HostMessage b_msg = {0x120, 8, {0}};
  int32_t b_counter;
  int32_t b_previousMode;


  int64_t d_txTimer;
  struct HostMessage d_msg = {0x200, 8, {0}};
  int32_t d_haveInput;
  int32_t d_inputSpeed;
  int32_t d_inputCounter;
  int32_t d_previousMode;
  uint32_t d_lastInputTicks;


  int64_t m_watchdog;
  int32_t m_historyCounter[64];
  int32_t m_historySpeed[64];
  double m_historyTime[64];
  int32_t m_historyCount;
  int32_t m_historyNext;
  int32_t m_brakeSeen;
  int32_t m_dashboardSeen;
  double m_lastBrakeMs;
  double m_lastDashboardMs;
  int32_t m_state;
  int32_t m_pendingState;
  int32_t m_pendingCount;

void m_publish(int32_t state, double nowMs)
{
  if (state == m_state) return;
  m_state = state; host_state(state, nowMs);
  write("[LOCALIZATION] %.3f s state=%d", nowMs / 1000.0, state);
  if (state == 0) write("WAITING: observing the version-2 dependency.");
  if (state == 1) write("NORMAL: fresh Brake input and consistent Dashboard output.");
  if (state == 2)
  {
    write("PROBABLE ORIGIN: Brake data path (expected owner of 0x120).");
    write("DOWNSTREAM EFFECT: Dashboard forwards the observed abnormal Brake input.");
  }
  if (state == 3)
  {
    write("PROBABLE ORIGIN: Dashboard processing/output (expected owner of 0x200).");
    write("EVIDENCE: matched Brake input is inside the scenario envelope; output differs.");
  }
  if (state == 4) write("UNRESOLVED: abnormal Brake input plus inconsistent Dashboard output; multiple causes possible.");
  if (state == 5) write("UNRESOLVED INPUT: missing/stale, unmatchable or ambiguous input reference; no source attribution.");
  if (state == 6) write("COVERAGE UNRESOLVED: required stream unavailable; cause not established.");
  if (state == 7) write("SCHEMA UNRESOLVED: invalid/legacy frame layout; use the v2 DBC and transmitters.");
  write("Scope: expected ECU data paths, not authenticated physical senders or proven malicious intent.");
}

void m_propose(int32_t state, double nowMs)
{
  int32_t needed;
  // Unresolved states are immediate; positive attribution requires two frames.
  // Recovery to NORMAL requires three consistent Dashboard observations.
  if (state >= 4)
  {
    m_pendingState = -1;
    m_pendingCount = 0;
    m_publish(state, nowMs);
    return;
  }
  if (state != m_pendingState)
  {
    m_pendingState = state;
    m_pendingCount = 0;
  }
  m_pendingCount++;
  needed = 2;
  if (state == 1) needed = 3;
  if (m_pendingCount >= needed) m_publish(state, nowMs);
}

void m_observeBrake(double nowMs, int32_t dlc, int32_t remote, int32_t speed, int32_t counter)
{
  if (dlc != 8 || remote)
  {
    m_propose(7, nowMs);
    return;
  }
  m_brakeSeen = 1;
  m_lastBrakeMs = nowMs;
  m_historyCounter[m_historyNext] = counter;
  m_historySpeed[m_historyNext] = speed;
  m_historyTime[m_historyNext] = nowMs;
  m_historyNext = (m_historyNext + 1) % 64;
  if (m_historyCount < 64) m_historyCount++;
}

void m_observeDashboard(double nowMs, int32_t dlc, int32_t remote, int32_t display,
                        int32_t counter, int32_t valid, int32_t age, int32_t version)
{
  int32_t i;
  int32_t matches;
  int32_t inputSpeed;
  int32_t parentBad;
  int32_t mismatch;
  int32_t proposal;
  double actualAge;
  double ageError;
  m_dashboardSeen = 1;
  m_lastDashboardMs = nowMs;
  if (dlc != 8 || remote || version != 2 || (valid != 0 && valid != 1))
  {
    m_propose(7, nowMs);
    return;
  }
  if (!valid || age > 100)
  {
    m_propose(5, nowMs);
    return;
  }
  matches = 0;
  inputSpeed = 0;
  for (i = 0; i < m_historyCount; i++)
  {
    actualAge = nowMs - m_historyTime[i];
    ageError = actualAge - age;
    if (ageError < 0.0) ageError = -ageError;
    // Two-ms allowance: encoded integer age plus receipt/transmission skew.
    if (m_historyCounter[i] == counter && actualAge >= 0.0 &&
        actualAge <= 102.0 && ageError <= 2.0)
    {
      matches++;
      inputSpeed = m_historySpeed[i];
    }
  }
  if (matches != 1)
  {
    m_propose(5, nowMs);
    return;
  }
  parentBad = inputSpeed < 0 || inputSpeed > 50;
  mismatch = display != inputSpeed;
  proposal = 1;
  if (parentBad && !mismatch) proposal = 2;
  if (!parentBad && mismatch) proposal = 3;
  if (parentBad && mismatch) proposal = 4;
  m_propose(proposal, nowMs);
}

void m_checkCoverage(double nowMs)
{
  if (nowMs < 500.0) return;
  if ((!m_brakeSeen || nowMs - m_lastBrakeMs > 150.0) &&
      (!m_dashboardSeen || nowMs - m_lastDashboardMs > 350.0)) m_propose(6, nowMs);
  else if (!m_dashboardSeen || nowMs - m_lastDashboardMs > 350.0) m_propose(6, nowMs);
  else if (!m_brakeSeen || nowMs - m_lastBrakeMs > 150.0) m_propose(5, nowMs);
}

static void b_start(void) {

  b_counter = 0;
  b_previousMode = -1;
  b_msg.dlc = 8;
  setTimer(b_txTimer, 10);
  write("[SOURCE] Brake v2: speed fault 10..20 s and 50..55 s; silence 65..70 s.");

}

static void b_tick(void) {

  int32_t b_mode;
  int32_t b_speed;
  int32_t b_tick;
  int32_t b_phase;
  int32_t b_step;
  int32_t b_i;
  double b_ms;
  b_ms = timeNow() / 100.0;
  b_mode = 0;
  if ((b_ms >= 10000.0 && b_ms < 20000.0) ||
      (b_ms >= 50000.0 && b_ms < 55000.0)) b_mode = 1;
  if (b_ms >= 65000.0 && b_ms < 70000.0) b_mode = 2;
  if (b_mode != b_previousMode)
  {
    write("[INJECTION] %.3f s Brake mode=%d (0 normal, 1 speed=200, 2 silence)", b_ms / 1000.0, b_mode);
    b_previousMode = b_mode;
  }
  if (b_mode != 2)
  {
    b_tick = b_ms / 100.0;
    b_phase = (b_tick / 50) % 5;
    b_step = b_tick % 50 + 1;
    b_speed = 0;
    if (b_phase == 1)
    {
      b_speed = 2 * b_step;
      if (b_speed > 50) b_speed = 50;
    }
    if (b_phase == 2) b_speed = 50;
    if (b_phase == 3)
    {
      b_speed = 50 - 2 * b_step;
      if (b_speed < 0) b_speed = 0;
    }
    if (b_mode == 1) b_speed = 200;
    for (b_i = 0; b_i < 8; b_i++) b_msg.data[b_i] = 0;
    b_msg.data[0] = b_phase >= 3;
    b_msg.data[1] = b_speed & 255;
    b_msg.data[2] = (b_speed >> 8) & 255;
    b_msg.data[4] = b_counter;
    host_output(&b_msg);
    b_counter = (b_counter + 1) % 256;
  }
  setTimer(b_txTimer, 10);

}

static void d_start(void) {

  d_haveInput = 0;
  d_inputSpeed = 0;
  d_inputCounter = 0;
  d_previousMode = -1;
  d_lastInputTicks = 0;
  d_msg.dlc = 8;
  // Offset reduces same-timestamp timer and arbitration ambiguity.
  setTimer(d_txTimer, 105);
  write("[SOURCE] Dashboard v2 receives CAN1.0x120; own corruption 30..40 s and 50..55 s.");

}

static void d_tick(void) {

  int32_t d_mode;
  int32_t d_age;
  int32_t d_valid;
  int32_t d_display;
  int32_t d_i;
  uint32_t d_elapsed;
  double d_ms;
  d_ms = timeNow() / 100.0;
  d_mode = 0;
  if (d_ms >= 30000.0 && d_ms < 40000.0) d_mode = 1;
  if (d_ms >= 50000.0 && d_ms < 55000.0) d_mode = 2;
  if (d_mode != d_previousMode)
  {
    write("[INJECTION] %.3f s Dashboard mode=%d (0 forward, 1 output=200, 2 output=150)", d_ms / 1000.0, d_mode);
    d_previousMode = d_mode;
  }
  d_age = 65535;
  if (d_haveInput)
  {
    d_elapsed = timeNow() - d_lastInputTicks;
    d_age = d_elapsed / 100;
    if (d_age > 65535) d_age = 65535;
  }
  d_valid = d_haveInput && d_age <= 100;
  d_display = d_inputSpeed;
  if (!d_valid) d_display = 65535;
  else if (d_mode == 1) d_display = 200;
  else if (d_mode == 2) d_display = 150;
  for (d_i = 0; d_i < 8; d_i++) d_msg.data[d_i] = 0;
  d_msg.data[0] = !d_valid;
  d_msg.data[1] = d_display & 255;
  d_msg.data[2] = (d_display >> 8) & 255;
  d_msg.data[3] = d_inputCounter;
  d_msg.data[4] = d_valid;
  d_msg.data[5] = d_age & 255;
  d_msg.data[6] = (d_age >> 8) & 255;
  d_msg.data[7] = 2;
  host_output(&d_msg);
  setTimer(d_txTimer, 100);

}

static void d_receive(void) {

  if (hostRx.dir != rx || hostRx.dlc != 8 || hostRx.rtr != 0) return;
  d_inputSpeed = hostRx.data[1] + 256 * hostRx.data[2];
  d_inputCounter = hostRx.data[4];
  // Receipt timestamp from this node's measurement clock.
  d_lastInputTicks = timeNow();
  d_haveInput = 1;

}

static void m_start(void) {

  m_historyCount = 0;
  m_historyNext = 0;
  m_brakeSeen = 0;
  m_dashboardSeen = 0;
  m_lastBrakeMs = 0.0;
  m_lastDashboardMs = 0.0;
  m_state = -1;
  m_pendingState = -1;
  m_pendingCount = 0;
  m_publish(0, 0.0);
  setTimer(m_watchdog, 50);
  write("[POLICY] Dependency envelope speed 0..50 km/h; input age <=100 ms; version=2.");

}

static void m_tick(void) {

  m_checkCoverage(timeNow() / 100.0);
  setTimer(m_watchdog, 50);

}

static void m_brake(void) {

  if (hostRx.dir != rx) return;
  if (hostRx.dlc != 8 || hostRx.rtr)
    m_observeBrake(hostRx.time / 100.0, hostRx.dlc, hostRx.rtr, 0, 0);
  else
    m_observeBrake(hostRx.time / 100.0, hostRx.dlc, hostRx.rtr,
      hostRx.data[1] + 256 * hostRx.data[2], hostRx.data[4]);

}

static void m_dashboard(void) {

  if (hostRx.dir != rx) return;
  if (hostRx.dlc != 8 || hostRx.rtr)
    m_observeDashboard(hostRx.time / 100.0, hostRx.dlc, hostRx.rtr, 0, 0, 0, 0, 0);
  else
    m_observeDashboard(hostRx.time / 100.0, hostRx.dlc, hostRx.rtr,
      hostRx.data[1] + 256 * hostRx.data[2], hostRx.data[3], hostRx.data[4],
      hostRx.data[5] + 256 * hostRx.data[6], hostRx.data[7]);

}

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
