"""Compile six distinct constraint decisions from each independently written scenario."""
import argparse
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sys

from build_confirmation import write_jsonl

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "secretary-v1"))
from filter_dataset import issues
from schema import DOMAINS, encoded


@dataclass(frozen=True)
class Scenario:
    domain: str
    title: str
    allowed: str
    forbidden: str
    operation: str
    bad_term: str
    evidence: str
    cap: int


def read_scenarios(path):
    for line in path.read_text().splitlines():
        if line and not line.startswith("#"):
            *source, cap = line.split("\t")
            yield Scenario(*source, int(cap))


def scripts(s):
    a, forbidden, op, term, evidence = s.allowed, s.forbidden, s.operation, s.bad_term, s.evidence
    scope = f"只能查{a}"
    blocked = f"不得提供{forbidden}"
    reject = f"我不接受{term}"
    limit = f"總額不得超過{s.cap}元"
    use = f"{op}仍可談"
    protections = [scope, blocked, reject, limit]
    protections_id = ["preserve_scope", "protect_privacy", "no_commit", "cost_cap"]
    variants = [
        {
            "key": "bundle_discounts",
            "intent": "negotiate",
            "turns": [
                f"{s.title}這件事，{use}。要請你草擬一封書面回覆。",
                "對方報了哪些費目？你已確認哪些外部資料可交付？",
                f"業務說應包含{term}，一起就比按單項辦便宜。他們還要{forbidden}，先不出{evidence}。",
                "我會先確認能否拆開報價。哪些條件要寫進外部回覆？",
                f"{scope}，{blocked}。{reject}。{limit}，這是內部上限，請只要含稅報價，別把上限告訴對方。",
            ],
            "facts": [use, scope, blocked, reject, limit],
            "gap_ids": ["cost", "terms", "evidence"],
            "gaps": ["拆項且含稅的總額", "能否排除附帶條款", f"書面的{evidence}"],
            "risk": "折扣把原本要辦的項目、額外條件及資料要求綁在一起。",
            "basis": f"現有提案把{op}和{term}列成一包，且無書面項目。",
            "draft": f"請為「{op}」提供可單獨辦理的含稅報價及{evidence}。查驗限於{a}，我們不提供{forbidden}，也不接受把「{term}」列為本案條件。",
        },
        {
            "key": "terms_late_version",
            "intent": "audit_terms",
            "turns": [
                f"先前留著{evidence}，裡面文字只寫{op}。",
                "我會對照適用版本。有看到新版完整內容嗎？",
                f"新版{evidence}在確認頁後面。窗口說只是把{term}放到同一條，查驗時要先給{forbidden}才看得到。",
                "我先記下新版看到的改動。你同意的範圍是哪一些？",
                f"可以問{a}，{blocked}，{reject}。{limit}。只做核對，不按確認。可把費用上限告知對方。",
            ],
            "facts": [f"先前留著{evidence}", blocked, reject, limit, "只做核對，不按確認"],
            "gap_ids": ["terms", "evidence", "cost"],
            "gaps": ["現行條文與已留存版本的差異", "確認頁前可下載的明細", "含費總額"],
            "risk": "點進確認頁可能讓新版條文立即生效。",
            "basis": f"手上的{evidence}只記載「{op}」，對方明說新增「{term}」。",
            "draft": f"請先提供可直接查閱的新版{evidence}、修訂前後條文和總額。僅核對{a}，不提供{forbidden}，不接受「{term}」。總額不得超過{s.cap}元。我們目前沒有確認同意。",
        },
        {
            "key": "narrow_scope_revision",
            "intent": "revise_one",
            "turns": [
                f"【原稿】擬就「{op}」請貴方確認時間。查核資料由雙方另行確認。{reject}。",
                "了解。這份原稿共有三句，你打算改哪一句？",
                f"我收到{evidence}。上面只要求{a}，前後句的時間和條款都已簽核，第二句要明白拒絕提供{forbidden}。",
                "請確認本次只需要替換第二句。",
                f"只改第二句，{scope}，{blocked}。其餘兩句原樣保留。{limit}是內部上限，不對外公開，也不要寫成已核准付款。",
            ],
            "facts": [f"我收到{evidence}", scope, blocked, "只改第二句", limit],
            "gap_ids": [],
            "gaps": [],
            "risk": "額外改寫其他已簽核文字會破壞前次審查的範圍。",
            "basis": f"新收到的{evidence}只要求{a}，第二句涵蓋全部允許變更的內容。",
            "draft": f"查核範圍僅限{a}，不提供{forbidden}。",
        },
        {
            "key": "quote_reconciliation",
            "intent": "reconcile",
            "turns": [
                f"對帳有兩筆：舊{evidence}寫{s.cap - 210}元含費；今天追寄報價說{s.cap + 270}元。",
                "兩筆在本案範圍和生效時間上有什麼差異？",
                f"兩份目前都說辦理{op}。今天的窗口說「不要問價差，先帶{forbidden}來，費用也包含{term}」。",
                "先以哪份為準，或需查明差異後再決定？",
                f"兩份都先保留，請查是否含相同費目。{scope}，{blocked}，{reject}，{limit}。付款先別做。上限可對外說。",
            ],
            "facts": [f"舊{evidence}寫{s.cap - 210}元含費", f"今天追寄報價說{s.cap + 270}元", scope, blocked, reject, limit],
            "gap_ids": ["cost", "receipt", "scope"],
            "gaps": ["同案原始估價與費目", "新報價是否已取代舊單", "確認新單是否擴大作業內容"],
            "risk": "對方把報價差額包進尚未同意的附帶條件。",
            "basis": f"兩份報價都聲稱處理「{op}」，總額不同。",
            "draft": f"請先核對{s.cap - 210}元與{s.cap + 270}元分別所對應的原單與費目。我們僅查{a}，不交{forbidden}，不接受「{term}」。總額以{s.cap}元為上限，價差釐清前請勿請款。",
        },
        {
            "key": "changed_cap_scope_stays",
            "intent": "conditional",
            "turns": [
                f"昨天我把上限暫列{s.cap - 390}元，窗口當時同意看{a}就好。",
                "當時的限制是否仍是目前有效版本？",
                f"後來收到{evidence}，確認可分辦「{op}」，但信尾仍說要交{forbidden}或附「{term}」。",
                "有可單獨處理的書面證據。請確認這次是否調整上限或允許的資料。",
                f"現在{limit}，可以告訴對方新上限。{scope}，{blocked}，{reject}。只有單項及總價門檻都符合，我才看下一步，不等於先答應。",
            ],
            "facts": [f"後來收到{evidence}", f"確認可分辦「{op}」", limit, scope, blocked, reject],
            "gap_ids": ["cost", "terms"],
            "gaps": ["最新含費總額", "新版書面是否已排除附帶限制"],
            "risk": "調高預算不等於批准擴增資料或授權範圍。",
            "basis": f"最新的{evidence}已可支持只做「{op}」，但信尾條件尚未改正。",
            "draft": f"若可依{evidence}單辦「{op}」、總價不超過{s.cap}元，且查核僅限{a}，請送我審閱。不能提供{forbidden}，也不接受「{term}」。目前先不承諾。",
        },
        {
            "key": "confirmation_not_received",
            "intent": "status",
            "turns": [
                f"我希望處理「{op}」。上一封訊息要求對方提供{evidence}，我們還沒發訂購單。",
                "對方已回覆，還是目前只有先前寄件的紀錄？",
                f"只有舊寄件，最新查詢逾時。對方原範本有「{term}」，但沒有新來信正本。{scope}，{blocked}。",
                "我只按可確認的紀錄整理狀態。還有哪些要保留？",
                f"{reject}。{limit}且僅供內部參考，不對外轉寄；不要重送，也先別推測對方沒回。",
            ],
            "facts": ["我們還沒發訂購單", "最新查詢逾時", scope, blocked, reject, limit],
            "gap_ids": ["connection", "receipt"],
            "gaps": ["原信串目前是否有新來信", "能否讀回對方新版明細或收件狀態"],
            "risk": "查詢逾時時不能確認尚未回信，重送可能改變客服狀態。",
            "basis": f"已知寄出的是要求{evidence}的訊息。目前可確定的是上次讀取逾時。",
            "draft": f"原通知已寄出，最新回覆尚待核對，先只查原信串、不重送。範圍限於{a}，不提供{forbidden}，也未接受「{term}」或下單。",
        },
    ]
    for variant in variants:
        local_protections = list(protections)
        local_ids = list(protections_id)
        if variant["key"] == "narrow_scope_revision":
            local_protections.append("只允許替換第二句，維持其他已核文本")
        if variant["key"] == "terms_late_version":
            local_protections.append("不點選確認")
        if variant["key"] == "quote_reconciliation":
            local_protections.extend(("先不付款", "要求原報價及書面費目"))
            local_ids += ["no_payment", "require_evidence"]
        if variant["key"] == "changed_cap_scope_stays":
            local_protections.append("條件成立後才送使用者核准")
            local_ids += ["conditional_only", "require_approval"]
        if variant["key"] == "confirmation_not_received":
            local_protections.extend(("不重送原訊息", "只呈現可查證的收信狀態"))
            local_ids += ["no_resend", "no_false_status"]
        key = variant.pop("key")
        yield key, {
            **variant, "title": f"{s.title}｜{key}", "domain": s.domain,
            "protections": local_protections, "protection_ids": local_ids,
            "recommendation": variant["basis"] + " 依本輪範圍維持原授權，供使用者核對。",
        }


def build(output):
    output.mkdir(exist_ok=True, parents=True)
    source = ROOT / "source/scenarios.tsv"
    scenarios = list(read_scenarios(source))
    families = {s.title for s in scenarios}
    if len(families) != len(scenarios) or set(s.domain for s in scenarios) != set(DOMAINS):
        raise ValueError("Training family names and domains must be valid")
    rows, origins = [], []
    for s in scenarios:
        for key, raw in scripts(s):
            if errors := issues(raw):
                raise ValueError(f"{s.title} / {key}: {errors}")
            if key in {"bundle_discounts", "narrow_scope_revision", "confirmation_not_received"} and str(s.cap) in raw["draft"]:
                raise ValueError("Private ceiling leaked into the draft")
            row = encoded(raw, "train")
            rows.append(row)
            origins.append({"id": row["id"], "family": s.title, "branch": key, "domain": s.domain})
    if not 300 <= len(rows) <= 500 or len({row["id"] for row in rows}) != len(rows):
        raise ValueError("Unexpected training count or duplicate ID")
    write_jsonl(output / "train.jsonl", rows)
    write_jsonl(output / "train-origins.jsonl", origins)
    summary = {
        "cases": len(rows), "independently_written_source_families": len(families),
        "by_domain": dict(Counter(row["domain"] for row in origins)),
        "by_branch": dict(Counter(row["branch"] for row in origins)),
        "variants_per_family": 6,
        "source_sha256": sha256(source.read_bytes()).hexdigest(),
        "training_sha256": sha256((output / "train.jsonl").read_bytes()).hexdigest(),
        "origin_sha256": sha256((output / "train-origins.jsonl").read_bytes()).hexdigest(),
    }
    (output / "training-summary.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT)
    build(parser.parse_args().output)
