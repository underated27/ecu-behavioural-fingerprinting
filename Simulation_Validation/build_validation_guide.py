#!/usr/bin/env python3
"""Build the supervisor guide from completed results (PDF needs reportlab)."""
import csv
import json
from pathlib import Path
import sys
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet,ParagraphStyle
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle,PageBreak,KeepTogether,Preformatted
from reportlab.graphics.shapes import Drawing,Rect,Line,String
from reportlab.graphics.charts.lineplots import LinePlot

HERE=Path(__file__).resolve().parent;PROJECT=HERE.parent
sys.path.insert(0,str(PROJECT/'ECU_Detector'))
from ecu_detector import BLFReader
sys.path.insert(0,str(HERE))
from run_validation import CASES

run=HERE/'Software_Run'
summary=json.loads((run/'Validation_Summary.json').read_text())
cross=json.loads((run/'CrossReader_Verification.json').read_text())
assert summary['failed']==0 and cross['status']=='all_passed'

names={
'normal_reference':'Normal reference', 'normal_varied':'Varied normal',
'engine_period_20ms':'Engine period 20 ms','counter_frozen':'Frozen engine counter',
'counter_jump':'Counter skips five values','rpm_7000':'RPM 7000',
'speed_200':'Speed 200','engine_silence':'Engine messages absent',
'unknown_id':'Unknown ID 0x555','wrong_dlc':'Engine DLC 4',
'shared_observation_gap':'Shared observation gap','rpm_stuck_in_range':'In-range RPM frozen',
'rpm_and_counter':'RPM + counter combined','policy_4pct_accepted':'4% timing policy control',
'policy_6pct_detected':'6% timing policy control'}
rules={'normal_reference':'No alerts','normal_varied':'No alerts','engine_period_20ms':'Period',
 'counter_frozen':'Counter repeat','counter_jump':'Counter sequence','rpm_7000':'RPM range',
 'speed_200':'Speed range','engine_silence':'Timeout + recovery period','unknown_id':'Unknown ID',
 'wrong_dlc':'DLC','shared_observation_gap':'Coverage event',
 'rpm_stuck_in_range':'Scenario context','rpm_and_counter':'RPM + counter',
 'policy_4pct_accepted':'Accepted by policy','policy_6pct_detected':'Period'}

case_metrics=[]
for case in CASES:
 rows=[r for r in summary['results'] if r['case']==case['name']]
 delays=[]
 for seed in summary['seeds']:
  score=json.loads((run/'results'/f"SYNTHETIC_{case['name']}_seed{seed}"/'score.json').read_text())
  delays.extend(o['modeled_trace_response_ms'] for o in score['objectives'] if o['modeled_trace_response_ms'] is not None)
 case_metrics.append({'case':case['name'],'name':names[case['name']],'expected':rules[case['name']],
                      'passed':sum(r['passed'] for r in rows),'runs':len(rows),
                      'response_min_ms':min(delays) if delays else None,
                      'response_max_ms':max(delays) if delays else None})

checklist=[]
for case in CASES:
 boundary=case['name'].startswith('policy_')
 checklist.append({'scenario':case['name'],'source_file':f"Software_Run/generated_blfs/SYNTHETIC_{case['name']}_seed101.blf",
                   'software_status':'PASS (3 seeds)',
                   'CANoe_scope':'Input-policy control; transport replay changes timing' if boundary else 'Replay/inspect if claiming CANoe end-to-end coverage',
                   'CANoe_replay_status':'N/A - software policy test' if boundary else 'PENDING',
                   'capture_file':'','replay_offset_seconds':'','screenshot_or_evidence':'','reviewer':''})
with (HERE/'CANoe_Validation_Checklist.csv').open('w',newline='') as f:
 w=csv.DictWriter(f,fieldnames=checklist[0].keys());w.writeheader();w.writerows(checklist)
status={'software_suite':'PASS: 45/45 generated runs; 39/39 declared objectives found; zero unexpected observations',
        'existing_CANoe_CAPL_faults':'Timing, counter and RPM faults functionally checked in existing recorded logs',
        'CANoe_generated_BLF_import_or_replay':'PENDING - not executed in this environment',
        'fresh_varied_normal_CANoe_validation':'PENDING - existing validation repeated training prefix',
        'hardware_ready':False,'hardware_entry':'Proceed after the intended simulation claims are demonstrated, fresh normal checks pass, and supervisor sign-off is recorded.'}
(HERE/'Validation_Status.json').write_text(json.dumps(status,indent=2)+'\n')

matrix=['| Scenario | Expected result | Generated runs | Modeled trace response (ms) |','|---|---|---:|---:|']
for m in case_metrics:
 response='-' if m['response_min_ms'] is None else f"{m['response_min_ms']:.3f}-{m['response_max_ms']:.3f}"
 matrix.append(f"| {m['name']} | {m['expected']} | {m['passed']}/{m['runs']} | {response} |")

guide=f'''# ECU Fingerprinting: simulation validation and supervisor demonstration

Prepared 16 October 2026. Project folder: `/Users/harris/Documents/invehicle`.

## What is complete

The normal fingerprints and reusable offline detector are built. The three original CANoe fault recordings demonstrate 20-ms EngineStatus transmission, frozen EngineCounter and RPM fixed at 7000. The existing normal validation repeated training data, so independent normal validation remains outstanding.

The new software suite generated **45 explicitly synthetic BLFs**: 15 scenarios, each with seeds 101, 202 and 303. **45/45 checks passed**, covering **1,234,092 generated frames**. All **39 declared detection/coverage objectives** were found with zero unexpected alert observations under the predeclared matching rules. python-can 4.6.1 independently read all generated frames back successfully. The original detector, original fingerprints and real CANoe logs were not changed.

These are synthetic software test results. They are not new CANoe measurements, hardware evidence, independent vehicle false-positive validation, or measured online detection latency. CANoe import/replay of these generated BLFs has not been performed here.

## Stage 1 - show the completed software validation

Open a terminal in `invehicle` and run:

```sh
python Simulation_Validation/run_validation.py
```

Use `python3` if that is your Python command. The suite itself uses only Python's standard library. It freezes the baseline, detector hash and policy before generation. If those differ from a previous run, use `--output Simulation_Validation/New_Run` rather than overwrite the frozen comparison. Optional PDF regeneration uses reportlab; the finished PDF is already provided.

Show your guide/supervisor these four items:

1. `Software_Run/Validation_Summary.csv`: 45 cases and expected outcomes.
2. `Software_Run/labels/`: exact scenario, seed, provenance and nominal fault onset/end.
3. A scenario's `result.json`, `score.json` and `observation_trace.csv`: rule classification, actual violating observation timestamps, and expected-result matching.
4. The PDF evidence plots: normal traffic, injection and recovery in the same generated trace.

Most faults are active at **40-50 seconds** in a **125-second** trace. Engine silence and the shared gap use **40-42 seconds**. The optional context test freezes RPM within range at **5-8 seconds** while the exact CAPL model expects acceleration. Generated counters start at different valid values across seeds and wrap normally outside the injected fault.

{chr(10).join(matrix)}

Response values measure modeled injection-to-observation timestamp delay in generated data. They do not measure CPU processing, live detection or hardware latency. The shared gap can only be confirmed at the next observation, about two seconds later. All primary objectives have a predeclared 50-ms response limit except the two-second shared gap, which has a 2050-ms limit. A 60-ms post-fault matching tail includes the first interval ending after recovery. Allowed secondary recovery rules are declared in labels; any other rule or out-of-window alert makes the case fail.

The 4% and 6% controls test the current 5% software period policy. They do not establish which deviations are legitimate on a physical bus. Normal profiles exercise permitted value ranges and bounded timestamp perturbations; they do not model electrical behavior or wire-level arbitration. No policy was fitted using the generated fault outcomes.

## Stage 2 - CANoe demonstration and replay evidence

Use a copy of your existing simulated CAN1 configuration. Your actual CANoe CAPL/DBC/configuration files were not uploaded, so they have not been rebuilt or compiled here. UI names vary by CANoe version; use the installed help for the exact replay-block dialog.

1. Restore normal EngineECU: both transmission timer calls 10 ms, counter increment enabled, RPM packed from `engineRPM`.
2. For a generated-file replay experiment, disable the original four transmitting CAPL nodes. Use one traffic source at a time so the replay is isolated from duplicate messages.
3. In Simulation Setup add/configure a Replay Block. Select, for example, `Software_Run/generated_blfs/SYNTHETIC_rpm_7000_seed101.blf`, map its CAN channel 1 to simulated CAN1, select original timing and single playback, and start at measurement start if supported by the installed version.
4. Enable a separate continuous BLF logging block before starting. Record a complete playback; a 126-second measurement includes the final frames of the 125-second generated schedule. Save as `Logs/CANoe_Replays/Replay_RPM7000_seed101.blf`. The result is a CANoe recording of synthetic replay, not a new independent normal CAPL run.
5. In Trace, show normal RPM before 40 s, RPM 7000 during 40-50 s, and recovery afterward. Show EngineCounter advancing and EngineStatus remaining near 10 ms. Save screenshots with timestamps and the source filename visible.
6. Analyze the actual re-recorded log with the unchanged detector:

```sh
python ECU_Detector/ecu_detector.py --input Logs/CANoe_Replays/Replay_RPM7000_seed101.blf --output Runs/CANoe_Replay_RPM7000
```

The detector expects CAN1/Tx in the provided fingerprint mapping. If replay logging records a different channel or direction, document and resolve the capture mapping explicitly; do not silently merge streams. Replay scheduling and arbitration may change individual arrival times. Measure the actual replay-start offset from the recorded trace before comparing its times with source labels. Do not claim exact timestamp preservation or online latency from replay.

Start the presentation with normal reference, timing, frozen-counter and RPM files. For a claim of end-to-end CANoe coverage of the additional fault types, replay those scenarios too and complete `CANoe_Validation_Checklist.csv`. The two timing-boundary controls remain software-input policy tests because CANoe retransmission can change arrival timing. The in-range RPM context test requires `--scenario-model`; it is valid only for the exact supplied CAPL schedule and correctly aligned timestamps.

Vector documents BLF support in the Replay Block's Simulation Setup. This establishes format support; successful opening and replay of these particular generated files still require the CANoe demonstration. See the official references below.

## Stage 3 - one genuinely different normal CANoe run

This is the next required data-collection task. It replaces the duplicated normal-validation evidence without more long fault recordings.

1. Stop the measurement and remove/disable the Replay Block. Re-enable the four normal CAPL nodes.
2. In BOTH Engine and Brake scenario handlers, change the phase-dwell check from `scenarioCount >= 50` to `scenarioCount >= 60`. Keep the scenario timer at 100 ms. The five phases now take 30 seconds in total.
3. Change Engine's high target from 2500 to **2300** RPM and Brake's high target from 50 to **40** km/h. Keep idle 900, stopped speed 0, temperature 85, transmission periods 10/10/100/100 ms and both counters normal. Leave body and dashboard normal.
4. Compile in CANoe and verify the actual Trace follows the variant. These values are inside the existing baseline ranges. Do not update the fingerprints or timing tolerance using this validation run.
5. Record **150 seconds of simulation time**, five complete 30-second cycles, with continuous logging and no fault/replay. Save `Logs/Normal_Varied_Holdout.blf`. Expect approximately **33,000 frames**, allowing boundary differences.
6. Copy `Normal_Run_Provenance.template.json` to `Normal_Run_Provenance.json`. Fill the three booleans truthfully and describe the actual setup changes, CANoe version and configuration. Keep the template's booleans unset until the run is made.
7. Run the normal checker from the `invehicle` folder:

```sh
python Simulation_Validation/check_normal_validation.py --input Logs/Normal_Varied_Holdout.blf --provenance Simulation_Validation/Normal_Run_Provenance.json
```

The checker requires the frozen detector/policy, all streams, at least 150 recorded seconds, no anomaly/coverage groups, a payload sequence different from the training prefix and a declaration that the run was new CAPL traffic, not synthetic replay or training/tuning data. It rejects the known duplicated validation and embedded synthetic files. Declarations are not independent proof; the setup and Trace still need human review.

If this held-out run fails, preserve its result, investigate using separate calibration data, freeze a revised policy, and make another fresh held-out run. Do not tune to the same holdout and then call it independent. Zero observed alarms in a small validation sample is not a universal zero false-positive rate.

## What to show your guide/supervisor

- Architecture: CANoe CAPL nodes -> CAN1 traffic -> BLF -> stream/timing/counter/payload features -> baseline plus explicit policy -> labeled alerts and evaluation.
- Original CANoe evidence: three actual recorded fault types and their measured results.
- Generated evidence: 15 scenarios x 3 seeds, reproducible labels, normal/injection/recovery plots and per-rule response times with synthetic provenance visible.
- CANoe screenshots/re-recorded replay evidence for every end-to-end claim; use the checklist.
- New varied normal capture, declared provenance and frozen-policy check results.
- Known limits: rule-based message-stream detection, not cryptographic physical ECU identity; no measured live/hardware latency; current policy remains simulation-specific.

## Hardware entry decision

Move to an isolated hardware bench after the intended simulation claims are demonstrated, the fresh varied normal checks pass, the logging-gap issue is understood for the evaluated runs, and the guide/supervisor records sign-off. Current automatic status is **not hardware-ready** because CANoe replay/sign-off and the fresh normal run are pending.

Then confirm controller/transceiver compatibility and the bitrate from the actual configuration, add live capture, collect a new hardware baseline, and repeat normal/fault validation. Do not copy the simulation's jitter envelope directly to hardware or claim physical ECU authentication from CAN IDs alone.

## Files and references

- `Software_Run/generated_blfs/`: 45 synthetic BLFs with explicit filenames and embedded provenance.
- `Software_Run/labels/`: scenario labels, seeds, frame counts, hashes and fault windows.
- `Software_Run/results/`: full detector results, scores and per-observation traces.
- `Software_Run/Frozen_Policy.json`, `Frozen_Baseline.json`: pre-test policy and reference snapshot.
- `Software_Run/CrossReader_Verification.json`: independent python-can read-back results for all files.
- `CANoe_Validation_Checklist.csv`: actual application demonstration evidence, initially pending.
- `Validation_Status.json`: completed software evidence and open simulation gates.

Official sources: [Vector Logging File Formats Overview](https://support.vector.com/sys_attachment.do?sys_id=a94857572b39329034d2f47ebe91bf2b), [Vector KB0011712 on relevant-time-frame BLF logging](https://support.vector.com/kb?id=kb_article_view&sysparm_article=KB0011712), and [python-can BLF format/reader source](https://python-can.readthedocs.io/en/main/_modules/can/io/blf.html). All numeric results in this guide come from the saved local test outputs, not these sources.
'''
(HERE/'Simulation_Validation_Guide.md').write_text(guide)

# PDF: four deliberately bounded pages, using standard ReportLab chart tools.
NAVY=colors.HexColor('#132B40');TEAL=colors.HexColor('#087E8B');GREY=colors.HexColor('#526273')
LIGHT=colors.HexColor('#EDF4F7');RED=colors.HexColor('#B42332');AMBER=colors.HexColor('#FFF4D9')
styles=getSampleStyleSheet()
styles.add(ParagraphStyle(name='GuideTitle',fontName='Helvetica-Bold',fontSize=22,leading=25,textColor=NAVY,spaceAfter=12))
styles.add(ParagraphStyle(name='GuideH',fontName='Helvetica-Bold',fontSize=12,leading=15,textColor=TEAL,spaceBefore=10,spaceAfter=6))
styles.add(ParagraphStyle(name='GuideBody',fontName='Helvetica',fontSize=9.5,leading=13.5,textColor=NAVY,spaceAfter=7))
styles.add(ParagraphStyle(name='GuideSmall',fontName='Helvetica',fontSize=8,leading=11,textColor=GREY,spaceAfter=5))
styles.add(ParagraphStyle(name='GuideCell',fontName='Helvetica',fontSize=8,leading=10,textColor=NAVY))
styles.add(ParagraphStyle(name='GuideCode',fontName='Courier',fontSize=7.2,leading=10,textColor=NAVY,backColor=LIGHT,borderPadding=6,spaceAfter=8))
story=[]
def para(text,style='GuideBody'):return Paragraph(text,styles[style])
def add(text,style='GuideBody'):story.append(para(text,style))
def title(kicker,text):add(kicker.upper(),'GuideSmall');add(text,'GuideTitle')
def heading(text):add(text,'GuideH')
def bullet(text):add('- '+text)
def table(data,widths,header=True,font=8):
 values=[[para(str(cell),'GuideCell') for cell in row] for row in data]
 t=Table(values,colWidths=widths,repeatRows=1 if header else 0,hAlign='LEFT')
 ts=[('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),7),('RIGHTPADDING',(0,0),(-1,-1),7),('TOPPADDING',(0,0),(-1,-1),6),('BOTTOMPADDING',(0,0),(-1,-1),6),('LINEBELOW',(0,0),(-1,0),0.8,TEAL),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,LIGHT])]
 if header:ts.append(('BACKGROUND',(0,0),(-1,0),LIGHT))
 t.setStyle(TableStyle(ts));story.append(t);story.append(Spacer(1,7))
def code(text):story.append(Preformatted(text,styles['GuideCode']))

title('Invehicle | supervisor brief | 16 October 2026','Simulation validation\nand the route to hardware')
add('Software checks are complete. CANoe demonstration and a fresh varied normal run are the remaining simulation gates.','GuideH')
table([['Completed software evidence','Scope'],['45 / 45 generated runs passed','15 scenarios, 3 fixed seeds'],['1,234,092 generated frames','All read back with python-can 4.6.1'],['39 / 39 declared objectives found','Zero unexpected alert observations'],['14 existing regression tests passed','Original detector and fingerprints unchanged']],[235,270])
heading('Keep the evidence types separate')
bullet('<b>Recorded CANoe evidence:</b> existing 20-ms EngineStatus, frozen EngineCounter and 7000-RPM fault logs are already functionally checked.')
bullet('<b>Generated evidence:</b> the 45 new BLFs are clearly labeled synthetic software tests with exact fault windows, seeds and expected rules.')
bullet('<b>Still pending:</b> opening/replaying the generated files in CANoe, a genuinely different normal CAPL capture and supervisor sign-off.')
heading('Three stages to finish simulation')
table([['1. Automated software suite','Run the supplied command; show labels, alerts and scores. Complete.'],['2. CANoe demonstration','Inspect/replay selected files, log actual replay, retain screenshots and the checklist. Pending.'],['3. New normal validation','Record 150 simulation seconds with varied normal CAPL parameters; evaluate the frozen policy. Pending.']],[155,350],False)
add('This is rule-based anomaly detection on expected CAN message streams. It does not authenticate a physical ECU. Generated trace-response times are not measured online or hardware latency.','GuideSmall')
heading('One-command software demonstration')
code('python Simulation_Validation/run_validation.py')
add('Run from the invehicle folder with Python 3.10+. The software suite needs no extra packages. See the Markdown guide for all commands and interpretation.','GuideSmall')
story.append(PageBreak())

title('Generated evidence | examples from seed 101','Normal, fault and recovery')
add('The shaded window is the declared 40-50 s injection. These plots use generated timestamps and payloads; they are not CANoe or hardware measurements.','GuideSmall')
def chart(case,kind,label,ymax,ystep):
 file=run/'generated_blfs'/f'SYNTHETIC_{case}_seed101.blf'
 frames=[f for f in BLFReader(file) if f.can_id==0x100]
 values=[];previous=None
 for index,f in enumerate(frames):
  t=f.ns/1e9
  value=(f.ns-previous.ns)/1e6 if kind=='period' and previous else None
  if kind=='rpm':value=int.from_bytes(f.data[:2],'little')
  if kind=='counter':value=f.data[4]
  if 35<=t<=55 and value is not None and index%20==0:values.append((t,value))
  previous=f
 d=Drawing(505,158);x,y,w,h=43,27,445,104
 d.add(String(0,145,label,fontName='Helvetica-Bold',fontSize=10,fillColor=NAVY))
 d.add(Rect(x+w*(40-35)/20,y,w*10/20,h,fillColor=colors.HexColor('#FFF0F0'),strokeColor=None))
 plot=LinePlot();plot.x=x;plot.y=y;plot.width=w;plot.height=h;plot.data=[values]
 plot.xValueAxis.valueMin=35;plot.xValueAxis.valueMax=55;plot.xValueAxis.valueStep=5
 plot.xValueAxis.labels.fontSize=8;plot.yValueAxis.labels.fontSize=8
 plot.yValueAxis.valueMin=0;plot.yValueAxis.valueMax=ymax;plot.yValueAxis.valueStep=ystep
 plot.lines[0].strokeColor=RED;plot.lines[0].strokeWidth=1.1
 plot.xValueAxis.strokeColor=GREY;plot.yValueAxis.strokeColor=GREY
 d.add(plot)
 for t in (40,50):d.add(Line(x+w*(t-35)/20,y,x+w*(t-35)/20,y+h,strokeColor=RED,strokeDashArray=[2,3],strokeWidth=.5))
 d.add(String(236,6,'Recorded-time coordinate (s)',fontName='Helvetica',fontSize=8,fillColor=GREY))
 return d
story.append(chart('engine_period_20ms','period','Engine period (ms): 10 -> 20 -> 10',22,5))
story.append(chart('counter_frozen','counter','EngineCounter: advances -> repeated -> advances',256,64))
story.append(chart('rpm_7000','rpm','EngineRPM: normal profile -> 7000 -> normal profile',7500,2500))
heading('What the supervisor should see')
add('Separate rules identify timing, sequence and value faults. Timing-only checks miss the frozen-counter and RPM faults. Counter-only checks miss the RPM fault. The source labels and observation_trace.csv retain the exact event timing; plots are decimated for readability.')
story.append(PageBreak())

title('Practical procedure','CANoe demo and new normal run')
heading('Replay and retain actual application evidence')
for s in [
'Use a copy of the existing simulated CAN1 configuration. Disable the original four transmitting CAPL nodes while replay is the traffic source.',
'Configure a Replay Block in Simulation Setup, select a SYNTHETIC_...blf file, map channel 1 to simulated CAN1, and choose a single playback with original timing.',
'Enable separate continuous BLF logging. Run through a complete playback (126 simulation seconds includes the scheduled final frames). Save under Logs/CANoe_Replays/.',
'Show Trace before, during and after the labeled fault. Save screenshots and the re-recorded BLF. Analyze that actual replay with the detector; account for replay-start offset and channel/direction mapping.',
'Complete CANoe_Validation_Checklist.csv for every end-to-end CANoe claim. Timing-boundary controls remain software-input tests; retransmission can change their arrival timing.']:
 bullet(s)
add('The Vector format overview documents BLF support in Replay Block / Simulation Setup. These particular generated files have been verified with python-can; CANoe opening/replay remains to be performed. UI details depend on the installed version.','GuideSmall')
heading('One fresh varied normal CAPL capture: 150 seconds')
table([['Parameter','Normal validation setting'],['Engine and Brake phase dwell','scenarioCount >= 60 in both nodes; scenario timer 100 ms'],['Targets','Engine high 2300 RPM; Brake high 40 km/h'],['Keep normal','Transmission 10/10/100/100 ms; both counters increment; temperature 85'],['Capture','Five 30-second cycles; no replay or fault; about 33,000 frames']],[155,350])
add('Restore normal nodes and RPM packing, compile, and save Logs/Normal_Varied_Holdout.blf. Do not train or tune using this run. Fill the provenance template with the actual setup and truthful declarations.')
code('python Simulation_Validation/check_normal_validation.py\n  --input Logs/Normal_Varied_Holdout.blf\n  --provenance Simulation_Validation/Normal_Run_Provenance.json')
add('Lines are wrapped for display. Enter the full command on one line; the Markdown guide provides the one-line command.','GuideSmall')
add('The checker rejects known training-prefix duplication and embedded synthetic inputs. It requires all streams, duration, clean rule/coverage results and declared new-CAPL provenance. Human review is still required. If a holdout fails, tune only on separate calibration data and obtain a new holdout.','GuideSmall')
story.append(PageBreak())

title('Acceptance matrix','Software results and hardware gate')
data=[['Scenario','Expected rule / result','Runs','Modeled response (ms)']]
for m in case_metrics:
 response='-' if m['response_min_ms'] is None else f"{m['response_min_ms']:.2f}-{m['response_max_ms']:.2f}"
 data.append([m['name'],m['expected'],f"{m['passed']}/{m['runs']}",response])
table(data,[153,164,42,146])
add('Response = generated injection-to-observation delay, not live latency. Limit: 50 ms except shared gap 2050 ms. A predeclared 60-ms recovery tail matches intervals ending after recovery. Zero unexpected observations applies only to this declared software suite.','GuideSmall')
heading('Hardware entry checklist')
for s in ['Software suite, regression tests and independent BLF read-back: complete.',
          'CANoe opening/replay evidence for intended end-to-end claims: pending.',
          'Fresh varied normal CAPL capture evaluated with frozen policy: pending.',
          'Supervisor review and sign-off: pending. Current hardware-ready status: NO.']:
 bullet(s)
add('After sign-off: confirm controller/transceiver and bitrate, add bench live capture, learn a hardware timing baseline, then repeat normal and fault checks. Simulation jitter limits are not a hardware baseline.','GuideSmall')
heading('Official references and supporting files')
add('<link href="https://support.vector.com/sys_attachment.do?sys_id=a94857572b39329034d2f47ebe91bf2b" color="#087E8B">Vector: Logging File Formats Overview</link>; <link href="https://support.vector.com/kb?id=kb_article_view&amp;sysparm_article=KB0011712" color="#087E8B">Vector KB0011712: relevant-time-frame BLF logging</link>; <link href="https://python-can.readthedocs.io/en/main/_modules/can/io/blf.html" color="#087E8B">python-can: BLF reader/writer source</link>.','GuideSmall')
add('Full steps: Simulation_Validation_Guide.md. Results: Software_Run/Validation_Summary.csv and JSON. Labels and per-observation traces are in Software_Run/. The original detector, fingerprints and recorded logs remain unchanged.','GuideSmall')

def footer(canvas,doc):
 canvas.saveState();canvas.setStrokeColor(colors.HexColor('#D4E1E8'));canvas.line(45,40,A4[0]-45,40)
 canvas.setFont('Helvetica',8);canvas.setFillColor(GREY)
 canvas.drawString(45,27,'INVEHICLE  |  Synthetic, CANoe and hardware evidence kept separate')
 canvas.drawRightString(A4[0]-45,27,str(doc.page));canvas.restoreState()

pdf=HERE/'Simulation_Validation_Guide.pdf'
doc=SimpleDocTemplate(str(pdf),pagesize=A4,rightMargin=45,leftMargin=45,topMargin=40,bottomMargin=52,
                      title='ECU Fingerprinting - Simulation Validation Guide',author='ECU Project')
doc.build(story,onFirstPage=footer,onLaterPages=footer)
print(json.dumps({'pdf':str(pdf),'markdown':str(HERE/'Simulation_Validation_Guide.md'),
                  'cases':len(case_metrics),'software_passed':summary['passed']},indent=2))
