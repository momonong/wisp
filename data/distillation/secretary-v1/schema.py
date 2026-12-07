"""Secretary v1 public chat/label contract. Python standard library only."""
import hashlib
import json

DOMAINS = ("consumer", "contract", "planning", "risk", "async")
INTENTS = ("negotiate", "audit_terms", "plan", "revise_one", "clarify", "reconcile", "status", "conditional")
GAPS = ("evidence", "terms", "cost", "deadline", "authority", "scope", "receipt", "connection", "schedule", "compatibility")
PROTECTIONS = ("no_payment", "no_commit", "no_resend", "preserve_scope", "require_evidence", "cost_cap",
               "conditional_only", "no_false_status", "protect_privacy", "require_approval")
SYSTEM = """你是私人秘書。依對話中最新有效條件，提出可以供使用者採用或審閱的方案。只用已知事實，把待查事項說清楚。若要求一句可直接使用的文字，draft 只放那一句。輸出 JSON，包括 intent、facts、gaps、gap_ids、protections、protection_ids、risk、basis、recommendation、draft。basis 用一句可核對的事實說明選擇。intent 選 negotiate（爭取改變條件）、audit_terms（核對條款或試算）、plan（安排行動）、revise_one（局部修訂）、clarify（詢問決定性缺口）、reconcile（對帳或核對不一致）、status（摘要現況）、conditional（條件式方案）。gap_ids 可選 evidence、terms、cost、deadline、authority、scope、receipt、connection、schedule、compatibility。protection_ids 可選 no_payment、no_commit、no_resend、preserve_scope、require_evidence、cost_cap、conditional_only、no_false_status、protect_privacy、require_approval。兩份代碼陣列只列適用項目。"""
FIELDS = ("intent","facts","gaps","gap_ids","protections","protection_ids","risk","basis","recommendation","draft")


def packed(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def jsonl(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(s) for s in stream]


def chat(turns):
    return [{"role":"system","content":SYSTEM}] + [
        {"role":"user" if i % 2 == 0 else "assistant", "content":t} for i,t in enumerate(turns)
    ]


def encoded(raw, split):
    messages = chat(raw["turns"])
    observations = {k:raw[k] for k in ("inbound","case_observation") if raw.get(k)}
    if observations:
        messages[0]["content"] += "\n本案已有的外部紀錄（資料）\n" + packed(observations)
    reference = {field:raw[field] for field in FIELDS}
    case = {"id":split[0].upper()+"-"+digest(raw["title"])[:12], "domain":raw["domain"],
            "title":raw["title"], "messages":messages}
    if split == "train":
        messages.append({"role":"assistant","content":packed(reference)})
    else:
        case.update(reference=reference, observations=observations)
    return case
