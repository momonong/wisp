"""Export final-answer-only conversational SFT pairs for a prompt/completion trainer."""
import argparse
from pathlib import Path
from filter_dataset import atomic
from schema import FIELDS, jsonl, packed
import json


def pairs(rows):
    for row in rows:
        chat=row["messages"]
        if (not row["id"].startswith("T-") or "reference" in row or not chat
                or chat[-1]["role"]!="assistant" or chat[-2]["role"]!="user"
                or set(json.loads(chat[-1]["content"]))!=set(FIELDS)):
            raise ValueError("Expected a training example with a final structured answer")
        yield {"prompt":chat[:-1],"completion":[chat[-1]]}


def export(rows, style):
    roles = {"system":"system","user":"human","assistant":"gpt"}
    for item in pairs(rows):
        messages = item["prompt"] + item["completion"]
        if style == "sharegpt":
            yield {"conversations":[{"from":roles[m["role"]],"value":m["content"]} for m in messages]}
        elif style == "alpaca":
            yield {"instruction":messages[0]["content"],
                   "input":packed(messages[1:-1]), "output":messages[-1]["content"]}
        else:
            yield item


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    base=Path(__file__).resolve().parent
    parser.add_argument("--train",type=Path,default=base/"train.jsonl")
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--format",choices=("pairs","sharegpt","alpaca"),default="pairs")
    args=parser.parse_args()
    if args.out.resolve() in {args.train.resolve(),(base/"train.jsonl").resolve(),(base/"eval.jsonl").resolve()}:
        parser.error("Choose a separate export path")
    rows=list(export(jsonl(args.train),args.format))
    atomic(args.out,"".join(packed(row)+"\n" for row in rows))
    print(f"{len(rows)} training records ({args.format})")
