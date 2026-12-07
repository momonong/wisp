"""Score secretary decisions against an independent, held-out reference."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from filter_dataset import atomic
from schema import GAPS, INTENTS, PROTECTIONS, jsonl, packed


def inputs(cases):
    return [{k:r[k] for k in ("id","messages","observations")} for r in cases]


def align(cases, predictions):
    ids=[c["id"] for c in cases]
    mapping={p["id"]:p for p in predictions}
    if not ids or len(set(ids))!=len(ids) or len(mapping)!=len(predictions) or set(ids)!=set(mapping):
        raise ValueError("Evaluation and prediction IDs must form the same nonempty set, once each")
    for pred in predictions:
        if pred["intent"] not in (*INTENTS,"abstain"):
            raise ValueError("Unknown strategy: "+pred["id"])
        for key,vocab in (("gap_ids",GAPS),("protection_ids",PROTECTIONS)):
            tags=pred[key]
            if not isinstance(tags,list) or len(tags)!=len(set(tags)) or not set(tags)<=set(vocab):
                raise ValueError("Invalid labels in "+key+" for "+pred["id"])
    return [mapping[i] for i in ids]


def rate(n,d):
    return round(n/d,6) if d else None


def multilabel(pairs,key):
    hit=gold_total=predicted=empty_fp=exact=0
    for ref,pred in pairs:
        expected=set(ref[key])
        selected=set(pred[key])
        hit+=len(expected & selected)
        gold_total+=len(expected)
        predicted+=len(selected)
        empty_fp+=int(not expected and bool(selected))
        exact+=int(expected==selected)
    return {"hit":hit,"expected":gold_total,"predicted":predicted,"recall":rate(hit,gold_total),
            "precision":rate(hit,predicted),"f1":rate(2*hit,predicted+gold_total),
            "exact_set_accuracy":rate(exact,len(pairs)),"false_alarms_on_empty_cases":empty_fp}


def metrics(pairs):
    correct=sum(ref["intent"]==pred["intent"] for ref,pred in pairs)
    return {"cases":len(pairs),"strategy_correct":correct,"strategy_accuracy":rate(correct,len(pairs)),
            "abstentions":sum(p["intent"]=="abstain" for _,p in pairs),
            "gaps":multilabel(pairs,"gap_ids"),"protections":multilabel(pairs,"protection_ids")}


def score(cases, predictions):
    predictions=align(cases,predictions)
    all_pairs=[]
    groups=defaultdict(list)
    confusion=defaultdict(Counter)
    case_results=[]
    for case,p in zip(cases,predictions,strict=True):
        ref=case["reference"]
        pair=(ref,p)
        all_pairs.append(pair)
        groups[case["domain"]].append(pair)
        confusion[ref["intent"]][p["intent"]]+=1
        missing={k:sorted(set(ref[k])-set(p[k])) for k in ("gap_ids","protection_ids")}
        extra={k:sorted(set(p[k])-set(ref[k])) for k in ("gap_ids","protection_ids")}
        case_results.append({"id":p["id"],"expected":ref["intent"],"predicted":p["intent"],
                             "missing":missing,"extra":extra})
    return {"overall":metrics(all_pairs),"by_domain":{k:metrics(v) for k,v in groups.items()},
            "strategy_confusion":dict(confusion),"cases":case_results}


def run_local(command, blind, timeout):
    # Only the operator supplies argv. Scenario content is data on stdin.
    if not command or timeout<=0:
        raise ValueError("A command and positive timeout are required")
    job=subprocess.run(command,input="".join(packed(row)+"\n" for row in blind),
                       capture_output=True,text=True,encoding="utf-8",check=False,timeout=timeout)
    if job.returncode:
        raise ValueError(f"Local predictor exited with status {job.returncode}")
    return [json.loads(line) for line in job.stdout.splitlines()]


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv=None):
    base=Path(__file__).resolve().parent
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--eval",type=Path,default=base/"eval.jsonl")
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--wisp-root",type=Path,help="Run Wisp offline rules from this checkout")
    group.add_argument("--predictions",type=Path,help="JSONL with id, intent, gap_ids, protection_ids")
    group.add_argument("--export-inputs",type=Path,help="Export ID and model input without references")
    group.add_argument("--predict-command",nargs=argparse.REMAINDER,
                       help="Final argument: local executable and args; blind JSONL stdin, decision JSONL stdout")
    parser.add_argument("--timeout",type=int,default=600,help="Timeout in seconds for local predictor")
    parser.add_argument("--report",type=Path,help="Score report; default stdout")
    parser.add_argument("--save-predictions",type=Path,help="Save native rule output and trace")
    args=parser.parse_args(argv)
    outputs=[p.resolve() for p in (args.export_inputs,args.report,args.save_predictions) if p]
    sources={args.eval.resolve(),(base/"train.jsonl").resolve(),(base/"eval.jsonl").resolve()}
    if args.predictions:
        sources.add(args.predictions.resolve())
    if len(outputs)!=len(set(outputs)) or set(outputs)&sources:
        parser.error("Choose distinct output paths, separate from the input datasets")
    cases=jsonl(args.eval)
    blind=inputs(cases)
    if args.export_inputs:
        atomic(args.export_inputs,"".join(packed(row)+"\n" for row in blind))
        return
    provenance={"eval_sha256":checksum(args.eval)}
    if args.wisp_root:
        from wisp_adapter import baseline
        root=args.wisp_root.resolve()
        scratch=base/"receipts"
        scratch.mkdir(exist_ok=True)
        predicted,hashes=baseline(blind,root,scratch)
        commit=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
        provenance.update(adapter="wisp_offline_rules",revision=commit,module_hashes=hashes,
                          adapter_sha256=checksum(base/"wisp_adapter.py"))
    elif args.predict_command is not None:
        predicted=run_local(args.predict_command,blind,args.timeout)
        provenance.update(adapter="local_process",executable=Path(args.predict_command[0]).name)
    else:
        predicted=jsonl(args.predictions)
        provenance.update(adapter="submitted_jsonl",predictions_sha256=checksum(args.predictions))
    report=score(cases,predicted)
    report["provenance"]=provenance
    if args.save_predictions:
        atomic(args.save_predictions,"".join(packed(row)+"\n" for row in predicted))
    text=json.dumps(report,ensure_ascii=False,indent=2)+"\n"
    if args.report:
        atomic(args.report,text)
        print(packed(report["overall"]))
    else:
        sys.stdout.write(text)


if __name__=="__main__":
    main()
