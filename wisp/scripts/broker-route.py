"""Run one synthetic Wisp route in an explicitly selected shadow profile."""

import argparse
import base64
import importlib.util
import json
from pathlib import Path
import struct
import sys
import uuid
import zlib


def load_core():
    core = Path(__file__).resolve().parents[1] / 'extensions' / 'core'
    spec = importlib.util.spec_from_file_location('wisp_broker_smoke', core / '__init__.py',
                                                  submodule_search_locations=[str(core)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)


def synthetic_png():
    def chunk(tag, body):
        return struct.pack('>I',len(body)) + tag + body + struct.pack('>I',zlib.crc32(tag+body))
    header = struct.pack('>2I5B',2,2,8,2,0,0,0)
    rows = b'\0\xff\x40\x20\xff\x40\x20' * 2
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR',header) + chunk(b'IDAT',zlib.compress(rows)) + chunk(b'IEND',b'')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile',required=True,type=Path)
    parser.add_argument('--session',default='synthetic-wisp-broker-smoke')
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument('--route',choices=['case_classify','case_state','text_generation','vision','function_calling'])
    operation.add_argument('--reconcile')
    args = parser.parse_args()
    load_core()
    from wisp_broker_smoke.broker_payload import case_task, model_output, task_for
    from wisp_broker_smoke.broker_routing import Config, Router, ROUTE_ROOT
    from wisp_broker_smoke.store import Store

    try:
        if not args.profile.is_absolute():
            raise ValueError('absolute profile is required')
        config = Config.read(args.profile)
        router = Router(Store(args.profile / ROUTE_ROOT), config.scope, config.call,budget=config.max_attempts)
        if args.reconcile:
            receipt = router.reconcile(args.session,args.reconcile)
        else:
            if args.route == 'case_classify':
                task = task_for({},light_message='請把「測試線材接頭鬆脫」分類成報修、採購或其他。')
            elif args.route == 'case_state':
                task = case_task({'lifecycle_state':'WAITING_EXTERNAL','next_action':'WAIT_FOR_REPLY'})
            elif args.route == 'vision':
                image = base64.b64encode(synthetic_png()).decode('ascii')
                task = task_for({'input':[{'role':'user','content':[
                    {'type':'input_text','text':'用簡短一詞描述合成圖片的主要顏色。'},
                    {'type':'input_image','image_url':'data:image/png;base64,'+image},
                ]}], 'max_output_tokens':64})
            elif args.route == 'function_calling':
                task = task_for({'input':[{'role':'user','content':'使用 lookup_fixture 工具查詢案號 demo。'}],
                                 'tools':[{'type':'function','name':'lookup_fixture',
                                           'description':'Read a synthetic fixture by case ID.',
                                           'parameters':{'type':'object','properties':{'case_id':{'type':'string'}},
                                                         'required':['case_id'],'additionalProperties':False}}],
                                 'tool_choice':'required','max_output_tokens':128})
            else:
                notes = '\n'.join(f'{number}. 合成紀錄。測試項目為設備狀態與處理順序。' for number in range(1,61))
                task = task_for({'input':[{'role':'user','content':'用兩句話整理以下合成資料。\n'+notes}],
                                 'max_output_tokens':128})
            receipt = router.local(args.session,uuid.uuid4().hex,'synthetic-probe',task)
            result = receipt.pop('result',None)
            if result is not None:
                try:
                    text,calls = model_output(result,task)
                    receipt['observed_response'] = {'valid':True,'text_present':bool(text.strip()),'tool_calls':len(calls)}
                except ValueError:
                    receipt['observed_response'] = {'valid':False}
    except (ValueError,OSError,RuntimeError):
        print(json.dumps({'status':'not_dispatched','code':'wisp_broker_probe_failed'}))
        return 2
    print(json.dumps(receipt,ensure_ascii=False))
    return 0 if receipt['status'] == 'completed' and receipt.get('observed_response',{}).get('valid') is not False else 1


if __name__ == '__main__':
    raise SystemExit(main())
