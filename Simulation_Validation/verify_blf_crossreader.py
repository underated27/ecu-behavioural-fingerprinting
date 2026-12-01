#!/usr/bin/env python3
"""Optional independent BLF read-back check using installed python-can."""
import argparse
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
sys.dont_write_bytecode=True
sys.path.insert(0,str(HERE.parent/'ECU_Detector'))
from ecu_detector import BLFReader


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--suite',type=Path,default=HERE/'Software_Run')
    p.add_argument('--python-can-path',type=Path,help='Optional existing Python package directory')
    args=p.parse_args()
    if args.python_can_path:sys.path.insert(0,str(args.python_can_path))
    import can
    rows=[]
    manifest=json.loads((args.suite/'Synthetic_Dataset_Manifest.json').read_text())
    for entry in manifest['files']:
        path=args.suite/entry['file'];reference=list(BLFReader(path));reader=can.BLFReader(path)
        count=0;max_error=0.0
        for i,msg in enumerate(reader):
            own=reference[i]
            assert (msg.channel+1,msg.arbitration_id,msg.is_extended_id,not msg.is_rx,msg.dlc,bytes(msg.data),msg.is_remote_frame)==(own.channel,own.can_id,own.extended,own.tx,own.dlc,own.data,own.remote),(entry['file'],i)
            error=abs((msg.timestamp-reader.start_timestamp)-own.ns/1e9)
            assert error<=0.0000006,(entry['file'],i,error)
            max_error=max(max_error,error);count+=1
        assert count==len(reference)==entry['frames']
        rows.append({'file':entry['file'],'frames':count,'payload_id_format_direction_channel_dlc':'all_exact',
                     'max_absolute_timestamp_float_error_ns':max_error*1e9})
    report={'status':'all_passed','reference_reader':'python-can','version':can.__version__,
            'files':len(rows),'frames':sum(r['frames'] for r in rows),
            'timestamp_tolerance_ns':600,'CANoe_open_or_replay_test_performed':False,'results':rows}
    (args.suite/'CrossReader_Verification.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({k:v for k,v in report.items() if k!='results'},indent=2))


if __name__=='__main__':main()
