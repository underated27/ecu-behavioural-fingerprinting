#!/usr/bin/env python3
"""Compare diagnosis policies on the existing recorded localization sequence.

No synthetic faults are added. The short recording is used once, limited to the
first 80 measurement seconds. The longer file's identical prefix is not another
trial. Schedules are evaluation annotations, never inputs to a diagnosis method.
"""
from __future__ import annotations
import collections
import csv
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'CANoe_Localization_v2/03_Tools'))
from evaluate_localization import Localizer, blf_frames

METHODS = ('Independent checks + owner mapping', 'Upstream-first heuristic', 'Dependency-aware observer')
STATE_NAMES = {0:'WAITING',1:'NORMAL',2:'BRAKE_SELECTED',3:'DASHBOARD_SELECTED',
               4:'BOTH_OWNERS_SELECTED',5:'INPUT_UNRESOLVED',6:'COVERAGE_UNRESOLVED',7:'SCHEMA_UNRESOLVED'}


class IndependentChecks(Localizer):
    """Conservative quality gates, independent speed envelopes, owner lookup.

InputValid, age and local stream freshness are checked. Source-counter matching
and parent-child equality are deliberately absent in this ablation. With priority
enabled, selecting both owners is replaced by selecting the upstream owner.
"""
    def __init__(self, priority=False):
        super().__init__()
        self.priority = priority

    def propose(self, state, ms):
        # Same two-observation positive confirmation and three-observation normal
        # recovery as the dependency observer. For this baseline state 4 denotes
        # a positive two-owner selection, so it also needs two observations.
        if state >= 5:
            self.pending,self.pending_count=-1,0
        else:
            if state != self.pending:
                self.pending,self.pending_count=state,0
            self.pending_count+=1
            if self.pending_count < (3 if state == 1 else 2):return
        if state != self.state:
            self.state=state
            self.transitions.append({'time_s':ms/1000,'state':state,'label':STATE_NAMES[state]})

    def dashboard(self, ms, dlc, remote, data):
        self.last_dashboard=ms
        if dlc!=8 or remote or len(data)!=8 or data[7]!=2 or data[4] not in (0,1):
            self.propose(7,ms);return
        age=data[5]+256*data[6]
        if not data[4] or age>100 or self.last_brake is None or ms-self.last_brake>150:
            self.propose(5,ms);return
        parent=self.history[-1][2]
        display=data[1]+256*data[2]
        brake_bad=not 0<=parent<=50
        dashboard_bad=not 0<=display<=50
        state=4 if brake_bad and dashboard_bad else 2 if brake_bad else 3 if dashboard_bad else 1
        if self.priority and state==4:state=2
        self.propose(state,ms)


def decision(method,state):
    if state==1:return ('NORMAL',())
    if state==2:return ('ATTRIBUTION',('Brake',))
    if state==3:return ('ATTRIBUTION',('Dashboard',))
    if state==4 and method==METHODS[0]:return ('ATTRIBUTION',('Brake','Dashboard'))
    if state==0:return ('WAITING',())
    return ('UNRESOLVED',())


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def csv_write(path,rows):
    fields=list(dict.fromkeys(k for r in rows for k in r))
    with path.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)


def unit_checks():
    # Tests check behavior that changes interpretation, including fair treatment
    # of invalid-input sentinels. They do not add cases to recorded-study metrics.
    def brake(speed,counter):return bytes([0,speed&255,speed>>8,0,counter,0,0,0])
    def child(speed,counter,valid=1):return bytes([0,speed&255,speed>>8,counter,valid,5,0,2])
    cases=[(200,200,1,(4,2,2)),(20,200,1,(3,3,3)),(200,150,1,(4,2,4)),
           (20,65535,0,(5,5,5)),(20,20,1,(1,1,1)),(20,25,1,(1,1,3))]
    for parent,display,valid,expected in cases:
        models=[IndependentChecks(),IndependentChecks(True),Localizer()]
        for i in range(3):
            for m in models:
                m.feed(100+i*100,0x120,8,False,brake(parent,i))
                m.feed(105+i*100,0x200,8,False,child(display,i,valid))
        assert tuple(m.state for m in models)==expected,(parent,display,[m.state for m in models])
    return len(cases)


def main():
    OUT.mkdir(exist_ok=True)
    units=unit_checks()
    source=ROOT/'Evidence/03_CAN_Logs/Localization_v2/Localization.blf'
    prior=json.loads((ROOT/'Results/Localization_Run_Review/Review_Summary.json').read_text())
    assert prior['short_capture_is_exact_frame_timestamp_prefix_of_long_capture']
    assert sha(source)==prior['recordings'][0]['source_sha256']
    models={METHODS[0]:IndependentChecks(),METHODS[1]:IndependentChecks(True),METHODS[2]:Localizer()}
    # Annotations are consulted only after both observers have received a frame.
    plan=list(csv.DictReader((ROOT/'CANoe_Localization_v2/Expected_Run_Plan.csv').open()))
    root_labels={10:('Brake',),30:('Dashboard',),50:('Brake','Dashboard'),65:None}
    next_watchdog=50_000
    snapshots=[];frames=0
    for us,cid,dlc,remote,data,direction in blf_frames(source):
        if us>=80_000_000:break
        assert direction=='Tx'
        while next_watchdog<us:
            for m in models.values():m.coverage(next_watchdog/1000)
            next_watchdog+=50_000
        for m in models.values():m.feed(us/1000,cid,dlc,remote,data)
        frames+=1
        if cid!=0x200:continue
        t=us/1e6
        phase=next(p for p in plan if float(p['start_s'])<=t<float(p['end_s']))
        start,end=float(phase['start_s']),float(phase['end_s'])
        # A common 500-ms transition guard avoids scoring warmup/confirmation
        # delays as wrong steady-state diagnoses. It is fixed before scoring.
        stable=t>=start+0.5
        for method,m in models.items():
            outcome,owners=decision(method,m.state)
            snapshots.append({'time_s':t,'phase_start_s':start,'phase_end_s':end,
                'injection':phase['injection'],'method':method,'state':m.state,
                'outcome':outcome,'selected_owners':'+'.join(owners),
                'stable_scoring_window':stable})
    assert frames==8298,frames
    scored=[r for r in snapshots if r['stable_scoring_window']]
    cases=[];metrics=[]
    for method in METHODS:
        for start,truth in root_labels.items():
            rows=[r for r in scored if r['method']==method and r['phase_start_s']==start]
            outputs=set((r['outcome'],r['selected_owners']) for r in rows)
            assert len(outputs)==1,(method,start,outputs)
            outcome,selected=next(iter(outputs))
            chosen=tuple(selected.split('+')) if selected else ()
            exact=(outcome=='ATTRIBUTION' and chosen==truth) if truth is not None else None
            cases.append({'method':method,'phase_start_s':start,
                'condition':next(p['injection'] for p in plan if int(p['start_s'])==start),
                'declared_origin_set':'+'.join(truth) if truth is not None else 'not scored: missing-input cause unresolved',
                'stable_outcome':outcome,'selected_owners':selected,
                'exact_declared_set_match':exact,'dashboard_snapshots':len(rows),
                'incorrect_downstream_Dashboard_selection':start==10 and 'Dashboard' in chosen})
        own=[r for r in cases if r['method']==method]
        single=[r for r in own if r['phase_start_s'] in (10,30)]
        complete=[r for r in own if r['phase_start_s'] in (10,30,50)]
        normal=[r for r in scored if r['method']==method and r['injection']=='none']
        returned=[r for r in complete if r['stable_outcome']=='ATTRIBUTION']
        metrics.append({'method':method,'single_origin_exact_matches':sum(r['exact_declared_set_match'] for r in single),
            'single_origin_cases':len(single),'downstream_overattribution_cases':sum(r['incorrect_downstream_Dashboard_selection'] for r in own),
            'upstream_propagation_cases':1,'complete_data_cases_with_attribution':len(returned),
            'complete_data_cases':len(complete),'exact_matches_on_complete_data_cases':sum(r['exact_declared_set_match'] for r in complete),
            'correct_when_attribution_returned':sum(r['exact_declared_set_match'] for r in returned),
            'all_scripted_conditions_with_attribution':sum(r['stable_outcome']=='ATTRIBUTION' for r in own),
            'all_scripted_conditions':len(own),'normal_scored_dashboard_snapshots':len(normal),
            'normal_snapshots_with_attribution':sum(r['outcome']=='ATTRIBUTION' for r in normal),
            'normal_snapshots_unresolved':sum(r['outcome']=='UNRESOLVED' for r in normal),
            'scope':'Descriptive counts from one shared scripted test; no general accuracy/FPR estimate or independent-trial confidence interval'})
    assert [m['single_origin_exact_matches'] for m in metrics]==[1,2,2]
    assert [m['downstream_overattribution_cases'] for m in metrics]==[1,0,0]
    assert [m['complete_data_cases_with_attribution'] for m in metrics]==[3,3,2]
    assert all(m['normal_snapshots_with_attribution']==0 for m in metrics)
    # Confirm the imported dependency implementation reproduces the reviewed
    # sequence, rather than silently substituting an altered classifier.
    old=prior['recordings'][0]['all_transitions']
    new=models[METHODS[2]].transitions
    assert old==new,(old,new)
    csv_write(OUT/'per_case_comparison.csv',cases)
    csv_write(OUT/'comparison_metrics.csv',metrics)
    csv_write(OUT/'dashboard_decisions_80s.csv',snapshots)
    for method,m in models.items():
        stem=('independent_checks','upstream_first','dependency_aware')[METHODS.index(method)]
        csv_write(OUT/(stem+'_transitions.csv'),m.transitions)
    report={'source':str(source.relative_to(ROOT)),'source_sha256':sha(source),
        'study_window_s':[0,80],'frames_in_study_window':frames,
        'evaluation_transition_guard_s':0.5,'synthetic_faults_added':False,
        'long_capture_not_counted_as_another_trial':True,'unit_check_cases_not_in_recorded_metrics':units,
        'unmodified_dependency_evaluator_sha256':sha(ROOT/'CANoe_Localization_v2/03_Tools/evaluate_localization.py'),
        'declared_injection_plan_sha256':sha(ROOT/'CANoe_Localization_v2/Expected_Run_Plan.csv'),
        'metrics':metrics,'cases':cases,
        'limitations':['Owner-mapping baselines are engineering heuristics, not reproduced published algorithms.',
            'A flagged downstream data value is genuinely abnormal data; calling its owner an origin is the attribution error.',
            'Known injection labels are declared by the supplied test plan, not inferred physical sender identities.',
            'One fixed sequence does not establish generalization or statistical superiority.',
            'Dependency-aware abstention is not counted as exact localization.',
            'Upstream-first already matches the two single-origin cases; this is reported explicitly.']}
    (OUT/'Comparison_Summary.json').write_text(json.dumps(report,indent=2)+'\n')
    write_report(report)
    print(json.dumps({'frames':frames,'metrics':metrics},indent=2))


def write_report(report):
    normal=report['metrics'][0]['normal_scored_dashboard_snapshots']
    lines=['# Offline localization method comparison', '', '26 October 2026', '',
        '**Main finding:** dependency-aware localization avoids blaming Dashboard for faithfully forwarded abnormal Brake data. However, a simple upstream-first heuristic also gets the two single-origin cases right. The present recording therefore demonstrates a benefit over naive owner mapping, not general superiority over simple alternatives.', '',
        '## Study and fairness', '',
        'Used the first 80 measurement seconds of the existing Localization.blf once: **8,298 recorded frames**. Localizationfast.blf has an identical prefix and is not another trial. No frames were modified and no synthetic fault was added to the recorded comparison.', '',
        'All methods use the same scenario speed envelope (0..50 km/h), version-2 schema checks, invalid-input/age checks and missing-stream watchdog. Positive attributions need two Dashboard observations; recovery to NORMAL needs three. Unresolved conditions are immediate. A fixed 0.5-second guard after each scheduled boundary is applied equally when scoring steady-state output; transition times are retained separately.', '',
        'The dependency observer is imported unchanged from the validated package. Its complete state-transition list exactly reproduces the prior recording review. The declared injection plan is used only for scoring after decisions have been made.', '',
        '## Methods', '',
        '1. **Independent checks + owner mapping:** check the latest Brake speed and Dashboard speed separately against their normal envelopes; interpret flagged stream owners as candidate origins. Both may be selected. This is intentionally the direct anomaly-to-owner strategy, not a claim that independent range checks themselves perform causal localization.',
        '2. **Upstream-first heuristic:** use the same independent checks, but when both are abnormal always select Brake as the known upstream node. It knows the graph direction but performs no source-counter/time matching or forwarding-consistency test.',
        '3. **Dependency-aware observer:** match the recent Brake input by source counter and age, check exact forwarding, then select Brake, Dashboard, or an unresolved outcome. Its state 4 is abstention, not a positive two-ECU diagnosis.', '',
        'These are engineering baselines and a component comparison. They are not reproduced state-of-the-art literature methods.', '',
        '## Recorded case outcomes', '',
        '| Scripted condition | Independent + owner mapping | Upstream-first | Dependency-aware |',
        '|---|---|---|---|',
        '| Brake 200, Dashboard faithfully 200 | Brake + Dashboard | Brake | Brake |',
        '| Brake normal, Dashboard 200 | Dashboard | Dashboard | Dashboard |',
        '| Brake 200, Dashboard 150 | Brake + Dashboard | Brake | Unresolved conflict |',
        '| Brake input unavailable | Unresolved input | Unresolved input | Unresolved input |', '',
        'In the first row Dashboard transmits bad data but correctly performs its forwarding function. Selecting Dashboard as an additional fault origin is downstream over-attribution; detecting its bad data is not itself a false alarm.', '',
        'In the third row both programs are deliberately manipulated in the declared test plan. Independent owner selection happens to match that injected two-node set. The dependency observer conservatively refuses a definite origin set because the observed contradiction does not establish its unique physical cause. This abstention must not be scored as successful identification of both faults.', '',
        '## Counts, with denominators', '',
        '| Measure | Independent + owner mapping | Upstream-first | Dependency-aware |',
        '|---|---:|---:|---:|',
        '| Exact owner set on two single-origin cases | 1/2 | 2/2 | 2/2 |',
        '| Extra Dashboard selection in one propagation case | 1/1 | 0/1 | 0/1 |',
        '| Cases returning an origin set, among three complete-data fault cases | 3/3 | 3/3 | 2/3 |',
        '| Exact declared injected set, among those three cases | 2/3 | 2/3 | 2/3, plus one abstention |',
        '| Exact set when an origin set is returned | 2/3 | 2/3 | 2/2 |',
        '| Origin-set outputs across all four scripted conditions | 3/4 | 3/4 | 2/4 |',
        f'| Origin attributions on scored normal Dashboard snapshots | 0/{normal} | 0/{normal} | 0/{normal} |', '',
        'These are descriptive counts on one scripted sequence. The normal snapshots are temporally correlated and exclude fixed transition guards. They do not establish independent false-positive performance. The two single-origin cases are not a sample large enough for a general localization-accuracy claim.', '',
        '## What the comparison actually supports', '',
        '- Dependency reasoning prevents naive blame of a correctly forwarding downstream ECU in the recorded propagation case.',
        '- More conservative attribution reduces the number of situations with a definite origin set. That is a coverage trade-off, not automatically better overall accuracy.',
        '- The simple upstream-first rule is equally correct on both recorded single-origin cases. The existing data does not show that source-counter/age matching is necessary to solve those two particular cases.',
        '- The dependency observer explicitly handles contradictory input/output and missing evidence without forcing a single origin.',
        '- The current recorded conflict case is not an example where the dependency method positively localizes both faults better than independent checks.', '',
        '## Suitable paper wording', '',
        '“On the recorded upstream-propagation case, independent anomaly-to-owner mapping selected both Brake and Dashboard, whereas dependency-aware reasoning selected the Brake data path and treated Dashboard as affected downstream. An upstream-first heuristic achieved the same single-origin decisions on this sequence. Dependency-aware reasoning additionally withheld a definite origin set under conflicting evidence, reducing attribution coverage. These results are functional observations from one scripted test, rather than a general accuracy estimate.”', '',
        '## Most informative next experiment, if extending the evidence', '',
        'Record a Dashboard-only corruption that stays **inside 0..50 km/h**, for example changing a valid input speed of 20 to an output of 25. Independent ranges and upstream-first would see both values inside their envelopes; forwarding consistency can still identify a downstream mismatch. This behavior passed a separate software unit check but **has not been demonstrated by the current real recording**, and is excluded from all recorded-study counts above.', '',
        'Other useful tests are legitimate variable forwarding delays, stale-but-plausible references and independently varied repetitions. These test whether input matching adds value beyond a simple priority rule. They improve validation; they do not by themselves establish novelty over existing dependency/model-based diagnosis research.', '',
        '## Reproducibility', '',
        'Comparison_Summary.json contains hashes, definitions and results. per_case_comparison.csv contains one row per method/case. dashboard_decisions_80s.csv retains every Dashboard decision, including excluded transition observations. The three transition files retain temporal behavior. compare_methods.py includes six separate logic checks; those checks are excluded from recorded metrics. The original recordings and deployed CAPL programs were not changed.', '']
    (OUT/'Comparison.md').write_text('\n'.join(lines))


if __name__=='__main__':main()
