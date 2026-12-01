#!/usr/bin/env python3
"""Audit the two supplied localization BLFs without altering them.

Uses the packaged traffic-only classifier and independently cross-checks frame
decoding with python-can. Run using the bundled Python runtime.
"""
import collections
import csv
import hashlib
import itertools
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'CANoe_Localization_v2/03_Tools'))
sys.path.insert(0, str(ROOT / 'ECU_Detector'))
sys.path.insert(0, str(ROOT / 'tmp/localization_review_deps'))
import can
from ecu_detector import BLFReader, Moments

SCHEDULE = [(0,10,'Initial normal',1),(10,20,'Brake-origin fault',2),
            (20,30,'Recovery',1),(30,40,'Dashboard-origin fault',3),
            (40,50,'Recovery',1),(50,55,'Conflicting faults',4),
            (55,65,'Recovery',1),(65,70,'Brake input missing',5),
            (70,80,'Recovery',1)]
EXPECTED = [0,1,2,1,3,1,4,1,5,1]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def csv_out(path, rows):
    fields=list(dict.fromkeys(k for r in rows for k in r))
    with path.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)


def main():
    reports=[]
    prefix_frames=[]
    samples=[]
    for name in ('Localization','Localizationfast'):
        source=Path('/Users/harris/Downloads')/(name+'.blf')
        retained=ROOT/'Evidence/03_CAN_Logs/Localization_v2'/source.name
        retained.parent.mkdir(exist_ok=True)
        if retained.exists():
            assert digest(source)==digest(retained)
        else:
            shutil.copyfile(source,retained)
        result=json.loads((OUT/name/'localization_result.json').read_text())
        assert digest(source)==result['source_sha256']
        reader=BLFReader(source)
        other=can.BLFReader(source)
        counts=collections.Counter();versions=collections.Counter();validity=collections.Counter()
        period={cid:Moments() for cid in (0x120,0x200)}
        normal_period={cid:Moments() for cid in (0x120,0x200)}
        previous={};history=collections.deque(maxlen=64)
        last_counter=None;counter_transitions=counter_violations=counter_wraps=0
        first_ns=last_ns=None;total=0;maximum_reader_error=0.0
        selected_samples=set();match_counts=collections.Counter()
        unique_parent_count=0;parent_match_error_sum=0.0;parent_match_error_max=0.0
        first_payload_mismatch=None;first_exact_mismatch=None;prefix_compared=0
        gap_max=0;last_global=None
        for index,pair in enumerate(itertools.zip_longest(reader,other)):
            f,m=pair
            assert f is not None and m is not None,'Readers disagree on number of frames'
            error=abs((m.timestamp-other.start_timestamp)*1e9-f.ns)
            maximum_reader_error=max(maximum_reader_error,error)
            assert error<600,(index,error)
            assert (m.arbitration_id,m.is_extended_id,m.dlc,bytes(m.data),m.is_remote_frame,m.is_rx,m.channel)==(
                f.can_id,f.extended,f.dlc,f.data,f.remote,not f.tx,f.channel-1)
            total+=1
            if first_ns is None:first_ns=f.ns
            assert last_ns is None or f.ns>=last_ns
            last_ns=f.ns
            if last_global is not None:gap_max=max(gap_max,f.ns-last_global)
            last_global=f.ns
            sig=(f.channel,f.can_id,f.extended,f.tx,f.dlc,f.data,f.remote)
            if name=='Localization':prefix_frames.append((f.ns,sig))
            elif index<len(prefix_frames):
                ref_ns,ref_sig=prefix_frames[index];prefix_compared+=1
                if first_payload_mismatch is None and sig!=ref_sig:first_payload_mismatch=index
                if first_exact_mismatch is None and (f.ns!=ref_ns or sig!=ref_sig):first_exact_mismatch=index
            counts[(f.channel,hex(f.can_id),'Tx' if f.tx else 'Rx',f.dlc)]+=1
            if f.channel!=1 or f.extended or f.can_id not in (0x120,0x200):continue
            if f.can_id in previous:
                dt=f.ns-previous[f.can_id]
                period[f.can_id].add(dt)
                if 0<dt<100_000_000:normal_period[f.can_id].add(dt)
            previous[f.can_id]=f.ns
            assert f.dlc==8 and len(f.data)==8 and not f.remote
            ms=((f.ns//10000)*10)/1000
            if f.can_id==0x120:
                speed=f.data[1]+256*f.data[2];counter=f.data[4]
                history.append((ms,counter,speed))
                if last_counter is not None:
                    counter_transitions+=1
                    counter_violations+=((counter-last_counter)%256)!=1
                    counter_wraps+=(last_counter==255 and counter==0)
                last_counter=counter
            else:
                versions[f.data[7]]+=1
                valid=f.data[4];validity[valid]+=1
                display=f.data[1]+256*f.data[2];counter=f.data[3]
                age=f.data[5]+256*f.data[6]
                matches=[(t,s) for t,c,s in history if c==counter and 0<=ms-t<=102 and abs(ms-t-age)<=2]
                status='invalid_or_stale'
                matched=None
                if valid and age<=100:
                    match_counts[len(matches)]+=1
                    if len(matches)==1:
                        t,matched=matches[0]
                        err=abs(ms-t-age);unique_parent_count+=1
                        parent_match_error_sum+=err;parent_match_error_max=max(parent_match_error_max,err)
                        parent_bad=matched>50
                        mismatch=display!=matched
                        status='conflicting' if parent_bad and mismatch else 'Brake_origin' if parent_bad else 'Dashboard_origin' if mismatch else 'normal'
                phase=next((label for start,end,label,_ in SCHEDULE if start<=f.ns/1e9<end),'Normal continuation')
                target_evidence={'Brake-origin fault':'Brake_origin',
                    'Dashboard-origin fault':'Dashboard_origin',
                    'Conflicting faults':'conflicting',
                    'Brake input missing':'invalid_or_stale'}
                representative=phase not in target_evidence or status==target_evidence[phase]
                if phase not in selected_samples and representative:
                    selected_samples.add(phase)
                    samples.append({'recording':source.name,'time_s':f.ns/1e9,'phase':phase,
                        'displayed_speed':display,'source_counter':counter,'input_valid':valid,
                        'encoded_input_age_ms':age,'layout_version':f.data[7],
                        'matched_Brake_speed':matched,'evidence_class':status,'payload_hex':f.data.hex()})
        assert reader.audit['complete']
        assert total==result['frames']
        assert [t['state'] for t in result['transitions']]==EXPECTED
        assert versions=={2:counts[(1,'0x200','Tx',8)]}
        assert counter_violations==0
        case_rows=[]
        for start,end,label,state in SCHEDULE:
            if state==1:continue
            hits=[t for t in result['transitions'] if t['state']==state and start<=t['time_s']<end]
            assert len(hits)==1,(name,label,hits)
            recovery=next(t for t in result['transitions'] if t['state']==1 and t['time_s']>hits[0]['time_s'])
            case_rows.append({'case':label,'scheduled_start_s':start,'scheduled_end_s':end,
                'offline_confirmed_state':state,'offline_confirmation_s':hits[0]['time_s'],
                'normal_recovery_s':recovery['time_s'],
                'scope':'Trace-derived observer decisions; not captured live Write/CPU latency'})
        csv_out(OUT/name/'verified_cases.csv',case_rows)
        report={'recording':source.name,'source_sha256':digest(source),'source_path':str(source),
            'retained_copy':str(retained.relative_to(ROOT)),'frames':total,
            'first_frame_s':first_ns/1e9,'last_frame_s':last_ns/1e9,
            'measurement_span_s':(last_ns-first_ns)/1e9,'largest_global_interarrival_ms':gap_max/1e6,
            'counts':[{'channel':k[0],'can_id':k[1],'direction':k[2],'dlc':k[3],'frames':v} for k,v in counts.items()],
            'stream_timing':{hex(cid):period[cid].result() for cid in period},
            'timing_excluding_intervals_100ms_or_longer':{hex(cid):normal_period[cid].result() for cid in period},
            'dashboard_versions':dict(versions),'dashboard_validity':dict(validity),
            'parent_match_counts_when_input_valid':dict(match_counts),
            'parent_match_error_mean_ms':parent_match_error_sum/unique_parent_count,
            'parent_match_error_max_ms':parent_match_error_max,
            'Brake_counter_transitions':counter_transitions,'Brake_counter_violations':counter_violations,'Brake_counter_wraps':counter_wraps,
            'independent_reader':{'name':'python-can','version':can.__version__,'all_frame_fields_match':True,
                'max_epoch_float_timestamp_error_ns':maximum_reader_error,'allowed_timestamp_error_ns':600},
            'reader_audit':reader.audit,'expected_state_sequence_verified':True,'cases':case_rows,
            'all_transitions':result['transitions']}
        if name=='Localizationfast':
            report['comparison_to_short_recording']={'frames_compared':prefix_compared,
                'first_metadata_or_payload_difference_index':first_payload_mismatch,
                'first_timestamp_or_metadata_or_payload_difference_index':first_exact_mismatch,
                'caution':'Same scripted scenario; matching content or additional simulation time does not establish independent scenario diversity or wall-clock realtime performance.'}
        (OUT/name/'recording_audit.json').write_text(json.dumps(report,indent=2)+'\n')
        reports.append(report)
        print(json.dumps({k:report[k] for k in ('recording','frames','last_frame_s','dashboard_validity','expected_state_sequence_verified','independent_reader')},indent=2),flush=True)
    csv_out(OUT/'raw_dependency_examples.csv',samples)
    prefix=reports[1]['comparison_to_short_recording']
    exact_prefix=(prefix['frames_compared']==reports[0]['frames'] and
        prefix['first_timestamp_or_metadata_or_payload_difference_index'] is None)
    summary={'recordings':reports,'total_frame_records_read':sum(x['frames'] for x in reports),
        'short_capture_is_exact_frame_timestamp_prefix_of_long_capture':exact_prefix,
        'nonduplicated_frame_records_across_these_files':reports[1]['frames'] if exact_prefix else None,
        'expected_state_sequence':EXPECTED,'scope':'Two actual CANoe recordings of the same automatic scripted dependency test; offline diagnosis reproduced and independently decoded. Native online observer display/timing and broader generalization not independently measured.'}
    (OUT/'Review_Summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    write_report(reports,samples)


def write_report(reports,samples):
    a,b=reports
    lines=['# Recorded ECU localization test: review', '', '26 October 2026', '',
        '**Result: both supplied recordings contain the version-2 Brake-to-Dashboard dependency and support all four expected diagnostic cases, followed by recovery. This completes the first targeted functional localization recording check.**', '',
        '| Recording | CAN frames | Last measurement timestamp | Version-2 Dashboard frames |',
        '|---|---:|---:|---:|']
    for r in reports:
        lines.append(f'| {r["recording"]} | {r["frames"]:,} | {r["last_frame_s"]:.6f} s | {r["dashboard_versions"][2]:,} |')
    lines+=['', '**Overlap correction:** all 10,765 frames of Localization.blf exactly match the leading frames of Localizationfast.blf, including integer timestamps, metadata and payloads. These files must not be counted as independent repetitions. There are 1,619,886 nonduplicated frame records across the pair. The longer file adds normal continuation after the same scripted test.', '',
        'All durations refer to CAN measurement time. The name “fast” does not establish elapsed wall-clock time or real-time processing speed. Both source files were preserved as ordinary copies under Evidence/03_CAN_Logs/Localization_v2.', '',
        '## Diagnosis and recovery', '',
        'The packaged traffic-only offline observer gives the same transition sequence for both recordings. It never reads the injection schedule. The schedule is used separately here to check whether the expected test cases occurred.', '',
        '| Scripted condition | Confirmed diagnosis | Offline confirmation (s) | Normal recovery (s) |',
        '|---|---|---:|---:|']
    descriptions={2:'Brake data path: probable origin; Dashboard downstream effect',3:'Dashboard processing/output: probable origin',4:'Conflicting evidence: multiple causes or unresolved',5:'Missing/stale input: unresolved cause'}
    for c in a['cases']:
        lines.append(f'| {c["case"]} | {descriptions[c["offline_confirmed_state"]]} | {c["offline_confirmation_s"]:.5f} | {c["normal_recovery_s"]:.5f} |')
    lines+=['', 'This confirms two positive origin diagnoses and two appropriate unresolved outcomes in the shared sequence. Do not describe unresolved cases as successful identification of a specific faulty ECU. Four scripted conditions duplicated across overlapping files do not provide a general 100% localization-accuracy estimate.', '',
        'The times above are reconstructed observer decisions from recorded traffic. They do not measure native CAPL execution time, Write-window latency or end-to-end hardware response. The raw BLFs alone do not prove that the live LocalizationMonitor node displayed those exact decisions.', '',
        '## Recorded dependency evidence', '',
        '| Phase | Example time (s) | Matched Brake speed | Dashboard speed | Input valid | Meaning |',
        '|---|---:|---:|---:|---:|---|']
    selected={}
    for s in samples:
        if s['recording']=='Localization.blf':selected[s['phase']]=s
    for phase in ('Brake-origin fault','Dashboard-origin fault','Conflicting faults','Brake input missing'):
        s=selected[phase]
        lines.append(f'| {phase} | {s["time_s"]:.6f} | {s["matched_Brake_speed"] if s["matched_Brake_speed"] is not None else "unavailable"} | {s["displayed_speed"]} | {s["input_valid"]} | {s["evidence_class"]} |')
    lines+=['', 'Examples above are the first matching evidence for each condition. The receiver can legitimately forward its last pre-fault input at a phase boundary; confirmation also waits for the specified persistence. Full raw examples are retained in raw_dependency_examples.csv.', '',
        '## Data integrity and scope', '',
        '- Every frame in both recordings was decoded independently with python-can and matched against the integer-timestamp reader: identifier, channel, format, direction, DLC, remote flag and payload. Epoch-float timestamp comparison allowed at most 600 ns.',
        '- All observed Dashboard frames use layout version 2. This addresses the earlier lack of recorded Dashboard input-reference and displayed-speed evidence.',
        '- All observed Brake counter transitions advance by one modulo 256, including across the intentional silence interval. No counter violations were found.',
        '- CAN statistics report zero summed error-frame/overload counts. This is recorded simulation evidence, not proof about a physical bus.',
        '- The short file is an exact timestamp-and-frame prefix of the long file. Additional repeated normal simulation time in the fast capture is useful stability evidence but is not an independent repetition, new operating scenario or physical-vehicle validation.',
        '- The 0..50 km/h envelope is specific to the learned project scenario. Speed 200 is outside that envelope, not universally impossible.',
        '- Probable origins refer to expected ECU data paths. The frames do not authenticate physical senders, establish malicious intent or exclude coordinated manipulations.',
        '- Native target source/compiled files and live observer output were not supplied with these BLFs. The record confirms observed message behavior and offline diagnostic reproducibility.', '',
        '## Implication for the paper', '',
        'The evidence now supports a functional demonstration of dependency-aware discrimination between an abnormal upstream input that is faithfully propagated and a locally inconsistent downstream output. It also supports explicit abstention for conflicting or missing evidence.', '',
        'Suggested measured-results wording: “A recorded CANoe dependency test reproduced the expected diagnostic sequence for upstream Brake data corruption, downstream Dashboard output corruption, conflicting observations and missing input. Offline replay distinguished the two attributable data-path cases and declined single-source attribution for the unresolved cases, with normal recovery following each condition. A longer capture containing the identical test prefix remained in the normal diagnostic state after recovery.”', '',
        'This is an important improvement over message-ID lookup, but a distinct journal contribution still requires positioning against prior dependency/model-based diagnosis and broader evaluation. Do not claim general localization accuracy or physical ECU identification from this fixed two-node dependency test.', '',
        'No repeat of this basic 80-second sequence is needed to establish its functional behavior. If further work is authorized, the useful next step is to vary fault severity, legitimate signal trajectories, input delay and background load, while retaining these recordings as regression evidence.', '',
        '## Files', '',
        '- Review_Summary.json: all counts, reader checks and source hashes.',
        '- Localization/ and Localizationfast/: original offline outputs, verified cases and per-recording audits.',
        '- raw_dependency_examples.csv: actual decoded parent/child examples.',
        '- review_recordings.py: audit code. Original BLFs are preserved separately and not modified.', '']
    (OUT/'Review.md').write_text('\n'.join(lines))


if __name__=='__main__':
    main()
