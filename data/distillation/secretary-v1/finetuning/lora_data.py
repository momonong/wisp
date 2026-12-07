"""Tokenize full secretary dialogues and mask all but the final assistant answer."""
import json
import torch

DECISION_FIELDS = ("intent", "gap_ids", "protection_ids")
BLIND_INSTRUCTION = (
    "\n本次只評估決策標籤。請只輸出一個 JSON 物件，依序填入 intent、gap_ids、protection_ids。"
    "請依實際需要選取代碼，沒有就填空陣列。不要加入其他欄位或說明。"
)


def prefix_ids(tok, messages):
    result = tok.apply_chat_template(messages, tokenize=True, add_generation_prompt=True,
                                     enable_thinking=False, return_dict=False)
    return list(result)


def training_example(tok, row):
    messages = row["messages"]
    payload = json.loads(messages[-1]["content"])
    if messages[-1]["role"] != "assistant":
        raise ValueError("Expected final assistant completion")
    prompt = prefix_ids(tok, messages[:-1])
    ordered = {field:payload[field] for field in DECISION_FIELDS}
    ordered.update(payload)
    completion = tok.encode(json.dumps(ordered,ensure_ascii=False,separators=(",",":")),
                            add_special_tokens=False) + [tok.eos_token_id]
    return prompt + completion, [-100]*len(prompt) + completion


def pad(rows, tokenizer, device):
    longest = max(len(x[0]) for x in rows)
    ids, labels, masks = [], [], []
    for x,y in rows:
        n = longest-len(x)
        ids.append(x+[tokenizer.pad_token_id]*n)
        labels.append(y+[-100]*n)
        masks.append([1]*len(x)+[0]*n)
    return tuple(torch.tensor(values,device=device) for values in (ids,labels,masks))


def blind_messages(row):
    messages=[dict(m) for m in row["messages"]]
    if messages[0]["role"]!="system" or messages[-1]["role"]!="user":
        raise ValueError("Invalid blind chat")
    messages[0]["content"] += BLIND_INSTRUCTION
    return messages
