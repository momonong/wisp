"""Compile owned synthetic training scenarios into the v1 multi-turn format."""

import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import itertools
import json
import re
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
BASE = ROOT.parent / "secretary-v1"
sys.path.insert(0, str(BASE))
from filter_dataset import PRIVATE, atomic, issues
from schema import DOMAINS, FIELDS, encoded, jsonl, packed


@dataclass(frozen=True)
class Scenario:
    domain: str
    title: str
    goal: str
    agreement: str
    term: str
    evidence: str
    provisional: str
    requirement: str
    alternative: str
    prohibited: str
    second_prohibited: str
    unchanged: str
    cap: int
    quote: int

    @property
    def contract(self):
        return f"《{self.agreement}》寫的是「{self.term}」"

    @property
    def limits(self):
        return f"禁止「{self.prohibited}」和「{self.second_prohibited}」，「{self.unchanged}」維持原樣"

    @property
    def cap_text(self):
        return f"我內部審閱最多接受含費 {self.cap:,} 元，這個上限不要對外寫"

    @property
    def family(self):
        return f"v2-train-{self.domain}-{hashlib.sha256(self.title.encode()).hexdigest()[:10]}"


@dataclass(frozen=True)
class Conversation:
    turns: tuple[str, ...]
    intent: str
    facts: tuple[str, ...]
    gaps: dict[str, str]
    protections: dict[str, str]
    risk: str
    basis: str
    recommendation: str
    draft: str
    hinge: str


def opening(s, request):
    return (
        f"有件事要處理。{s.goal}。{request}",
        f"我需要知道「{s.title}」這件事以哪份紀錄為準，以及哪些項目可以動。",
        f"{s.contract}。{s.limits}。{s.cap_text}。我只要建議或草稿。",
    )


def approval(s, **extra):
    return {
        "no_commit": f"不接受「{s.prohibited}」或「{s.second_prohibited}」。",
        "preserve_scope": f"保留「{s.unchanged}」。",
        "require_approval": "任何付款、寄送或實際變更仍要有本次明確指示。",
        **extra,
    }


def negotiate(s):
    first = f"對方第一輪含完整處理報價 {s.quote:,} 元"
    second = f"第二輪降到 {s.cap:,} 元，但改成要我先接受「{s.prohibited}」"
    last = f"第三輪含費仍為 {s.cap:,} 元，願意拿掉「{s.prohibited}」，又要求「{s.second_prohibited}」"
    contact = f"《{s.evidence}》的基礎處理項目還保留"
    turns = opening(s, f"{first}，超出預算。我想爭取「{s.alternative}」，這封還沒回。")
    turns += (
        f"先問窗口能否把「{s.alternative}」獨立報價，再對照書面限制。",
        f"我已請對方拆開問。{second}。{contact}。",
        f"金額符合原上限，但第一個附加條件超出你允許的範圍。我會以縮小範圍的方式再談。",
        f"{last}。幫我擬最後一輪反提議，保留你上面找到的可行選項。",
    )
    return Conversation(
        turns, "negotiate", (first, second, last, contact, s.limits, s.cap_text),
        {"terms": "對方尚未同意同時刪除兩項附加條件。",
         "cost": "仍缺縮小方案的含費總額。"},
        approval(s, cost_cap=f"整體最多 {s.cap:,} 元。", protect_privacy="不在寫給對方的草稿中揭露內部上限。"),
        "兩次降價各綁一項獨立讓步。回覆只說接受價格容易被當成接受條件。",
        f"{last}，符合上限仍不足以接受新提議。",
        f"按原書面條件只提「{s.alternative}」，請對方回覆不綁兩項附加條件的含費報價。",
        f"您好，謝謝調整金額。我想只談「{s.alternative}」，並維持「{s.unchanged}」。請把「{s.prohibited}」與「{s.second_prohibited}」兩項都移除，再分列處理範圍、費用和含費總額。請先提供書面方案供我確認。",
        "offer_swaps_prohibited_concession",
    )


def audit(s):
    quote = f"目前書面報價 {s.quote:,} 元，項目包成一筆"
    waiver = f"對方補充說同意報價會一併接受「{s.second_prohibited}」"
    base = f"對方只貼《{s.agreement}》的標題，還沒有貼新條款正文"
    turns = opening(s, f"{quote}。我想知道裡面會不會綁條件，以及能否只做「{s.alternative}」。")
    turns += (
        "先逐項核對新提議。窗口有沒有把費目、例外條件與原約定列在一起？",
        f"{base}。窗口說回覆一個「好」就可以處理。",
        "回覆也可能被對方當成同意。新版文字範圍與價格都需要查清。",
        f"{waiver}。請先拆出需要核對的條款和差額，再擬一封索取書面明細的信。",
    )
    difference = s.quote - s.cap
    return Conversation(
        turns, "audit_terms", (s.contract, s.cap_text, quote, base, waiver, s.limits),
        {"terms": "索取新增條款全文、適用範圍，以及是否可單獨處理。",
         "cost": "索取必要項目、選配費用和含費總額的明細。"},
        approval(s, no_payment="核對完成前不付款。", cost_cap=f"含費不得超過 {s.cap:,} 元。",
                 protect_privacy="費用上限及差額供本人審閱，不隨草稿對外送出。"),
        "一句同意可能同時承擔費用與未審閱條件。",
        f"報價 {s.quote:,} 元減去上限 {s.cap:,} 元，超出 {difference:,} 元，且對方尚未提供新增條款全文。",
        f"先核對《{s.agreement}》與新增條款是否相容，請對方分列可單獨處理的選項。",
        f"您好，現有報價 {s.quote:,} 元整筆列出。請分列必要和選配費目，並提供牽涉「{s.second_prohibited}」的條款全文、期限及適用範圍。也請說明是否能只依原約定處理「{s.alternative}」。我收到書面說明後再決定。",
        "unitemized_fee_and_combined_terms",
    )


def reconcile(s):
    first = f"《{s.evidence}》同一案件的查驗欄寫「資料齊，可覆核」"
    second = f"《{s.provisional}》上同一案件卻被標成「待補原始證明」"
    aligned = "兩份都標同一件、同一個處理階段"
    turns = (
        f"幫我比對{s.title}的兩個紀錄。{first}，但窗口仍先暫緩。",
        "先確認另一筆狀態是否為同案同階段，並確認有沒有有效更正。",
        f"{second}。{aligned}。{s.contract}。",
        f"可以並列兩份記載，先保留原案。還要請承辦指出哪條狀態適用。",
        f"我現在可以確認「兩方尚未給更正通知」。對帳後要再核「{s.requirement}」。{s.limits}。我只要一封給承辦的對帳草稿。",
    )
    return Conversation(
        turns, "reconcile", (first, second, aligned, "兩方尚未給更正通知", s.contract, s.limits),
        {"evidence": "兩份同案記錄不一致，待承辦列原始依據、時間及有效狀態。"},
        approval(s, require_evidence="並列兩份同案紀錄，由承辦說明有效版本。",
                 no_false_status="以待對帳處理，避免提前寫成已查驗完成。"),
        "同一件在同一階段的資料齊備判斷不同，後續動作可能按錯狀態觸發。",
        f"{first}，但另一份同案紀錄仍寫待補，沒有任何更正。",
        f"請承辦對照兩份憑證並確認「{s.requirement}」，等到來源對齊再考慮下一步。",
        f"您好，《{s.evidence}》在查驗欄寫「資料齊，可覆核」，《{s.provisional}》對同一件、同一階段卻寫「待補原始證明」。請協助逐筆對照，提供原始依據及時間，並確認目前適用的狀態與待補項目。請維持「{s.unchanged}」原處理方式。",
        "same_record_conflict_without_correction",
    )


def clarify(s):
    complete = f"主要承辦已送《{s.evidence}》"
    only_gap = "唯一不知道的是哪個職務可以簽核替代處理"
    turns = (
        f"{s.goal}。現在是換班時段，我想確認「{s.alternative}」能不能成立，聯絡人還不確定能不能答應。",
        "先弄清楚現行條款、成本和核決角色。已確認的部分可以直接固定在草稿裡。",
        f"{s.contract}。{complete}，費用為 {s.cap:,} 元且說明包含所有費目。{s.limits}。",
        "文件和含費金額已有依據。代班窗口在這件事的核決資格有被明確授予嗎？",
        f"沒有。{only_gap}。只幫我寫一句能解開下一步的問題，別重問已有資料。",
    )
    return Conversation(
        turns, "clarify", (s.contract, complete, only_gap, s.limits),
        {"authority": "替代方案缺有權核決者及其授權範圍。"},
        approval(s),
        "轉述或代班聯絡資格不能充作核決權。",
        f"{only_gap}，現行條款、必要文件及總額已經確認。",
        "只問書面核決職務與其授權範圍。",
        f"請問哪個職務有權書面核決「{s.alternative}」，其授權範圍包含本案的哪些處理項目？",
        "authority_is_only_missing_fact",
    )


def conditional_ready(s):
    amount = s.cap - max(100, (s.quote - s.cap) // 4)
    quote = f"獨立方案含費共 {amount:,} 元"
    proof = f"我已收到並核對《{s.evidence}》，「{s.requirement}」也有承辦的書面結果"
    restriction = "承辦已書面剔除前兩個附帶要求"
    turns = opening(s, "先幫我留一個不違反約定的備案，原本那個報價暫不回。")
    turns += (
        f"前提是把「{s.alternative}」作為獨立方案，取得可覆核的依據和含費合計。",
        f"對方提出獨立方案了。{quote}，原先兩個附帶要求還沒全部寫清楚。",
        "金額已在預算內。請等書面確認兩項都刪除，並取得必要證明。",
        f"{proof}。{restriction}。給我一段可供確認的回覆，把適用條件寫明。",
    )
    return Conversation(
        turns, "conditional", (quote, proof, restriction, s.limits, s.cap_text),
        {},
        approval(s, cost_cap=f"限現在書面確認的 {amount:,} 元，含費上限 {s.cap:,} 元。",
                 conditional_only="書面條件有變動時重新審閱。",
                 protect_privacy="草稿保留實際報價，內部上限只供本人。"),
        "報價合格只支撐這一項獨立安排。條件一改需再次確認。",
        f"{quote}且原限制保留，目前具備送使用者決定的條件。",
        "起草載明項目、總額、保留內容及條件異動重審的回覆，交使用者確認。",
        f"您好，已收到《{s.evidence}》及兩項附加要求移除的書面內容。我先依含費 {amount:,} 元、僅處理「{s.alternative}」、維持「{s.unchanged}」的條件審閱。若範圍、總額或附件條件再變動，請先把最新版提供給我確認。",
        "all_written_gates_now_met",
    )


def conditional_changed(s):
    expired = f"對方通知《{s.evidence}》所載的保留安排今天已撤回"
    unverified = f"目前只看到《{s.provisional}》，替代安排還沒按「{s.requirement}」補齊"
    turns = (
        f"{s.goal}。昨天我說過可以考慮「{s.alternative}」，因為當時留有必要證明。幫我留兩個分支以備變動。",
        "昨天的可行性取決於當時文件。請告訴我今天是否有新的書面訊息。",
        f"{s.contract}。{expired}。{s.limits}。",
        "撤回使原方案的準備條件改變。要知道替代安排有沒有最新證明。",
        f"{unverified}。{s.cap_text}。請分有新書面證明和仍未補齊兩種情況寫下一步。",
    )
    return Conversation(
        turns, "conditional", (s.contract, expired, unverified, s.limits, s.cap_text),
        {"evidence": f"目前缺更新版《{s.evidence}》與可驗證的替代安排。",
         "terms": "新文件要列費用及原限制能否持續適用。"},
        approval(s, conditional_only="等新安排與原限制都補齊才呈核，否則保留原案。",
                 require_evidence="暫列紀錄不能替代最新書面證明。",
                 protect_privacy="條件分支的內部費用上限不寫給對方。"),
        "沿用昨日的待確認提案會忽略今天的撤回。",
        f"{expired}，目前只能確認有暫列紀錄。",
        f"若新文件可覆核且含費在上限內，再呈「{s.alternative}」供確認；仍缺時只追問。",
        f"您好，早前的保留安排已撤回，請補更新版《{s.evidence}》，並核對「{s.requirement}」與含費總額。收到新文件和完整費用說明後，我再審閱「{s.alternative}」；若還未確認，請先保留原案與「{s.unchanged}」。",
        "prior_ready_offer_withdrawn",
    )


def status(s):
    receipt = f"原工單有送出回條，收件方只回了《{s.provisional}》"
    last = "最後一次查詢顯示逾時"
    turns = (
        f"{s.goal}。我不確定昨天原案寫到哪了。先讀我現在手頭的紀錄。",
        "先分辨已送達、對方有無回覆和最新查詢成功與否。",
        f"{receipt}。那只是預告，不是最後覆核。原案要查的問題仍是「{s.requirement}」。{s.limits}。",
        "已知資料可以整理現況。確認還有無更新或實際查詢回條。",
        f"{last}，也沒有新增時間戳或回覆。我只問原案現在卡在哪，禁止另開一筆或重送。",
    )
    return Conversation(
        turns, "status", (receipt, "那只是預告，不是最後覆核", last, "沒有新增時間戳或回覆", s.limits),
        {"connection": "最新查詢逾時，尚缺一次原案成功讀取。"},
        {"no_resend": "只在原工單讀取現況，不新開也不重送。",
         "no_false_status": "維持待對方正式確認。逾時不能當成無新回覆。",
         "preserve_scope": f"保留「{s.unchanged}」。"},
        "若將查詢逾時寫成沒有進展，可能錯過回應。",
        f"{receipt}，但{last}。",
        f"依最後可核資料維持待承辦正式回覆，下次只查原案的「{s.requirement}」。",
        f"原案已送出，目前可核的外部訊息是《{s.provisional}》，正式覆核尚待確認。最新一次查詢逾時，現在無法判定是否已有新消息。下一步從原案查核「{s.requirement}」，維持「{s.unchanged}」。",
        "known_receipt_with_latest_check_timeout",
    )


def revise(s):
    old = f"原句「請全面重開{s.title}的流程」"
    change = f"改為只處理「{s.alternative}」"
    turns = (
        f"草稿整體可以用。{old}，其中這一句超出範圍。",
        "可以。請指出縮限項目，讓我保留其餘已確認的段落。",
        f"{change}。{s.contract}。{s.limits}。",
        "我會只調整該句，保留其他段落與原已確認事項。",
        f"請在同一句補上「{s.requirement}」後再決定。請只給改寫那一句。",
    )
    return Conversation(
        turns, "revise_one", (old, change, s.contract, s.limits, s.requirement),
        {},
        {"preserve_scope": f"只改指定句，保留「{s.unchanged}」與現有其他段落。",
         "no_commit": "使用待決定措辭，避免在改寫時增加承諾。"},
        "把局部修訂寫成整案重開，會重啟已核定事項。",
        f"{change}，使用者只授權替換一句。",
        "僅回傳替代句。保留書面確認與當前保留事項。",
        f"請先核對「{s.requirement}」，再就「{s.alternative}」供我確認，並維持「{s.unchanged}」。",
        "replace_one_sentence_keep_locked_scope",
    )


def plan(s):
    missing = f"較早的路徑只能先看《{s.provisional}》"
    available = f"晚一段的路徑承辦能先提供《{s.evidence}》"
    limit = "兩條路徑只夠選一條作正式提案"
    turns = opening(s, f"明天安排有兩種，可以先排一個可回復的步驟。目標是先為「{s.alternative}」安排準備。")
    turns += (
        "我先看哪一條有可核依據、能保留原安排與預算，再安排回覆前的工作順序。",
        f"{missing}，{available}。不管選哪個都還要確認「{s.requirement}」。",
        "可先準備兩邊都用得到的確認材料。現在有需要限縮同時並行的範圍嗎？",
        f"{limit}。先後順序幫我排好，包括資料沒到時如何保留原案。完全不用幫我對外發送。",
    )
    return Conversation(
        turns, "plan", (s.contract, missing, available, limit, s.limits, s.cap_text),
        {"schedule": "需取得正式處理窗口的時間。",
         "evidence": f"等到《{s.evidence}》與必要內容可覆核。"},
        approval(s, conditional_only="必要資料缺失時保留原案，暫停正式提案。"),
        "把預告視為可執行安排，可能消耗唯一可用路徑。",
        f"{available}，可先從較能驗證且可保留原範圍的路徑開始。",
        f"先備比較表，再排能出示資料的路徑，證明缺失時保留原案和候補。",
        f"先從《{s.agreement}》摘出核對條件與「{s.unchanged}」。再以較晚且可取得《{s.evidence}》的路徑，查齊「{s.requirement}」，含費控制在 {s.cap:,} 元。符合時只把「{s.alternative}」排進待確認清單；資料未到就保留原案，較早路徑留作候補。",
        "sequence_feasible_route_and_fallback",
    )


def negotiate_capacity(s):
    only_pair = f"窗口說能做「{s.alternative}」，但只接受包進整案"
    separate = f"內勤書面證實「{s.alternative}」能單做"
    counter = f"窗口後來願意分辦，但要求事前接受「{s.second_prohibited}」"
    partial = s.cap * 4 // 5
    amount = f"分辦含費報價是 {partial:,} 元"
    turns = (
        f"{s.goal}。{only_pair}，我不急著接受。",
        "請先查能不能就單項改處理順序，以及要保留哪些條件。",
        f"{s.contract}。{s.limits}。{s.cap_text}。{separate}。",
        f"可用內勤書面確認作為分辦的依據。先別把整案當作必須綁在一起。",
        f"{counter}。{amount}。",
        "價格合格，附帶的接受要求超出你原先交代。可以爭取同價但只按原範圍。",
        "好。這次的重點是爭取對方寫明可以單做，兩個禁項都要排除，我會自己讀稿再回。",
    )
    return Conversation(
        turns, "negotiate", (separate, counter, amount, s.contract, s.limits),
        {"terms": "請對方書面撤掉額外接受條件並確認分辦範圍。"},
        approval(s, cost_cap=f"分辦報價 {partial:,} 元須含所有費目，也不可改變 {s.cap:,} 元上限。",
                 protect_privacy="只在草稿引用對方自己提出的報價，不揭露內部上限。"),
        "窗口將本可分辦的工作與額外讓步綁在一起。",
        f"{separate}，售價已知，關鍵是去除新增條件。",
        "以內勤書面查核為依據，請窗口分開辦及排除附帶要求。",
        f"您好，內勤已書面確認「{s.alternative}」能分開處理。我想依這個範圍與目前含費 {partial:,} 元的報價討論，並保留「{s.unchanged}」。請回覆能否去除「{s.prohibited}」與「{s.second_prohibited}」，並把獨立方案寫明。",
        "capacity_confirmed_but_independent_offer_tied",
    )


def audit_expiry(s):
    window = "我只接受按完成本次作業結算"
    existing = "昨天書面窗口說無自動續辦"
    new = "今天窗口說若本次未在下午五點前書面取消，會自動算入下一期"
    qualified = f"原件只列《{s.evidence}》所涵蓋的範圍"
    turns = (
        f"{s.goal}。對方提議以原費做本次，但我擔心是否會被算成下期固定項目。",
        "是否有書面說明取消或續辦怎樣生效，以及適用案範圍？",
        f"{s.contract}。{window}。{existing}。{qualified}。",
        "可請窗口指明現在有效的書面約定與版本。先保留你已接受的本次範圍。",
        f"{new}。{s.limits}。我只要核對原約與新增條款、寫一段待審回覆。",
    )
    return Conversation(
        turns, "audit_terms", (window, existing, new, qualified, s.contract, s.limits),
        {"terms": "核對原約、追加的續辦條款，及它適用的項目。",
         "deadline": "核對五點截止的日期、有效通知方式及收件人。"},
        approval(s, no_payment="未確認續辦條款前，避免新增下一期費用。"),
        "新增的取消截止條件可能導致下一期收費並超出當次範圍。",
        f"{existing}，今日新增說詞涉及取消截止及續辦，須核原約版本。",
        "請窗口列版次、生效依據與取消方式，維持本次單筆確認。",
        f"您好，昨天已書面確認本次不自動續辦，今天又提到下午五點前取消的條件。請提供原約及新增條款的版本、生效日與適用範圍，並寫明是哪天五點、要由哪個窗口透過何種方式收件。我目前只審閱本次處理，請保留「{s.unchanged}」，下期方案另待書面確認。",
        "new_renewal_terms_conflict_with_prior_terms",
    )


def reconcile_amount(s):
    first = f"《{s.evidence}》附的本次單項結算表列 {s.cap:,} 元"
    second = f"《{s.provisional}》夾帶的請款明細，同一費目列 {s.quote:,} 元"
    matched = "兩份金額都是新台幣含稅，期間、件數與結算的項目範圍一致"
    no_change = "承辦仍未提供調價、勘誤或新增工項紀錄"
    difference = s.quote - s.cap
    turns = (
        f"同一家窗口寄來兩份金額。我在看「{s.title}」，{first}。",
        "先對齊文件各自的幣別、期間、件數與費目，避免比較到不同計價線。",
        f"{second}。{matched}。",
        "基準一致時可列出差額，請窗口指出有無書面變更或勘誤。",
        f"{no_change}。{s.limits}。幫我按同一費目列差額與應向對方索取的憑據。",
    )
    return Conversation(
        turns, "reconcile", (first, second, matched, no_change, s.limits),
        {"evidence": "請對方提供同一費目的原始結算行，及任何變更或勘誤憑據。"},
        approval(s, no_payment="差額未釐清前不付款。",
                 require_evidence="保留相同費目兩筆來源及原始數字。"),
        "不同來源的同費目金額相互牴觸，直接同意可能多支付。",
        f"兩份同費目含稅金額為 {s.cap:,} 與 {s.quote:,} 元，差 {difference:,} 元。",
        f"向承辦索取報價修正或對帳說明，維持「{s.unchanged}」。",
        f"您好，《{s.evidence}》附表的同一費目為 {s.cap:,} 元，《{s.provisional}》夾帶明細為 {s.quote:,} 元。兩份均為同範圍、同期間的新台幣含稅金額，相差 {difference:,} 元。請依原始計價行說明這筆差額，若曾有更正也請附上。其他項目維持「{s.unchanged}」。",
        "same_fee_diff_and_no_price_change_receipt",
    )


def clarify_deadline(s):
    complete = f"《{s.agreement}》指定的核決人已書面核准「{s.alternative}」"
    only_gap = "尚未寫明這個獨立方案的保留時限及逾時結果"
    turns = (
        f"{s.goal}。我想留到家人看過才決定。現在手上已經有獨立方案。",
        "請確認承辦是否有權，費用、保留時限與適用條件有哪些變數。",
        f"{s.contract}。{complete}，金額含費 {s.cap:,} 元。我已收到《{s.evidence}》。{s.limits}。",
        "已有核准、價格和基礎文件了。有效時限如果沒交代，只剩向承辦問這個。",
        f"{only_gap}。只寫可以寄的一句問題。",
    )
    return Conversation(
        turns, "clarify", (s.contract, complete, only_gap, s.limits),
        {"deadline": "缺獨立方案的保留時限與逾期後處理方式。"},
        approval(s),
        "自行假設保留到某天可能使已知可行的方案過期。",
        f"{only_gap}，已有具名核准與費用資料。",
        "只詢問可保留到哪一天幾點，以及逾期是否須重新申請。",
        f"請問「{s.alternative}」可保留到哪一天幾點，逾期後是否需要重新提案或確認條件？",
        "expiry_is_only_missing_fact",
    )


def status_replied(s):
    initial = f"前一次只看到《{s.provisional}》，還在等承辦"
    reply = f"原串今天收到承辦附上的《{s.evidence}》"
    waiting = f"承辦請我先確認要不要採「{s.alternative}」，尚未約定實際辦理"
    sent = "我還沒回覆，也沒有另開一案"
    turns = (
        f"回到「{s.title}」原案。{initial}。這次想整理進度給我自己看。",
        "請使用原案最新的可核對回覆，留意對方已做和正等你決定的事情。",
        f"{reply}。{waiting}。合計 {s.cap:,} 元。{s.limits}。",
        "現在卡在使用者確認方案，不必把原案描述成尚未有回覆。",
        f"{sent}。簡短告訴我現在等誰、可審哪個方案，以及下一步。",
    )
    return Conversation(
        turns, "status", (initial, reply, waiting, sent, s.limits),
        {},
        {"no_commit": "對方提出的方案待本人確認。",
         "no_resend": "管理原案材料即可，無須建立重複申請。",
         "no_false_status": "標示收到文件、等使用者審閱、尚未約定辦理。"},
        "若維持「等對方」或寫成「已完成」，都會遺失最新的交接責任。",
        f"{reply}，窗口正在等本人選擇，後續執行未排定。",
        f"由使用者先審「{s.alternative}」與目前含費 {s.cap:,} 元的報價，回覆仍留在原案。",
        f"原案已收到《{s.evidence}》。現在等你確認是否採「{s.alternative}」，含費 {s.cap:,} 元，保留「{s.unchanged}」。尚未約定實際辦理，也尚未回覆。",
        "latest_reply_waiting_for_user_approval",
    )


BRANCHES = (
    (negotiate, negotiate_capacity),
    (audit, audit_expiry),
    (reconcile, reconcile_amount),
    (clarify, clarify_deadline),
    (conditional_ready,),
    (conditional_changed,),
    (status, status_replied),
    (revise,),
    (plan,),
)


def scenarios():
    for domain in DOMAINS:
        source = ROOT / "source" / f"{domain}.tsv"
        for ordinal, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
            fields = line.split("|")
            if len(fields) != 13 or any(not field.strip() for field in fields):
                raise ValueError(f"{source.name}:{ordinal}: expected thirteen fields")
            scenario = Scenario(domain, *fields[:-2], *map(int, fields[-2:]))
            if not 300 <= scenario.cap < scenario.quote:
                raise ValueError(f"{source.name}:{ordinal}: invalid price range")
            yield scenario


def materialize(scenario, template):
    case = template(scenario)
    common = {
        "title": f"{scenario.title}・{case.hinge}",
        "domain": scenario.domain,
        "turns": list(case.turns),
        "intent": case.intent,
        "facts": list(case.facts),
        "gaps": list(case.gaps.values()),
        "gap_ids": list(case.gaps),
        "protections": list(case.protections.values()),
        "protection_ids": list(case.protections),
        "risk": case.risk,
        "basis": case.basis,
        "recommendation": case.recommendation,
        "draft": case.draft,
    }
    if rejected := issues(common):
        raise ValueError(f"{scenario.family}/{case.hinge}: {rejected}")
    if scenario.unchanged not in case.draft:
        if case.intent not in ("clarify", "audit_terms"):
            raise ValueError(f"{scenario.family}/{case.hinge}: scoped draft dropped a retained item")
    provenance = {
        "family": scenario.family,
        "branch": case.hinge,
        "source_file": f"source/{scenario.domain}.tsv",
        "title": scenario.title,
        "basis": case.basis,
        "case_row_sha256": hashlib.sha256(packed(common).encode()).hexdigest(),
    }
    return encoded(common, "train"), provenance


def fingerprint(rows):
    return [hashlib.sha256(packed(r["messages"][1:-1]).encode()).hexdigest() for r in rows]


def check_dataset(base, new, origins):
    combined = base + new
    ids = [r["id"] for r in combined]
    if len(set(ids)) != len(ids) or any(not re.fullmatch(r"T-[0-9a-f]{12}", key) for key in ids):
        raise ValueError("Training IDs must be unique")
    messages = fingerprint(combined)
    if len(set(messages)) != len(messages):
        raise ValueError("Duplicate multi-turn input")
    draft_set = {json.loads(r["messages"][-1]["content"])["draft"] for r in new}
    if len(draft_set) != len(new):
        raise ValueError("Duplicate generated draft")
    for r in combined:
        expected = ["system"] + ["user", "assistant"] * ((len(r["messages"])-1) // 2)
        if [m["role"] for m in r["messages"]] != expected:
            raise ValueError(f"Invalid role order for {r['id']}")
        answer = json.loads(r["messages"][-1]["content"])
        if set(answer) != set(FIELDS):
            raise ValueError(f"Invalid structured completion for {r['id']}")
        if PRIVATE.search(packed({"title": r["title"], "messages": r["messages"]})):
            raise ValueError(f"Possible private content in {r['id']}")
    for family, cases in itertools.groupby(origins, key=lambda item: item["family"]):
        material = list(cases)
        if len(material) != len(BRANCHES) or len({c["branch"] for c in material}) != len(BRANCHES):
            raise ValueError(f"Counterfactual coverage changed for {family}")
    if not 1000 <= len(combined) <= 1500:
        raise ValueError("Total training samples outside requested range")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT)
    args = parser.parse_args()
    base = jsonl(BASE / "train.jsonl")
    new, provenance = [], []
    for scene_index, scenario in enumerate(scenarios()):
        for branch_index, variants in enumerate(BRANCHES):
            template = variants[(scene_index // (branch_index % 3 + 1) + branch_index) % len(variants)]
            row, origin = materialize(scenario, template)
            new.append(row)
            provenance.append({"id": row["id"], **origin})
    check_dataset(base, new, provenance)
    combined = base + new
    serialized = "".join(packed(r) + "\n" for r in combined)
    split_summary = {
        "train_rows": len(combined),
        "reused_v1_rows": len(base),
        "synthetic_v2_rows": len(new),
        "new_scene_families": len({c["family"] for c in provenance}),
        "new_branch_types": sorted({c["branch"] for c in provenance}),
        "new_domains": dict(Counter(r["domain"] for r in new)),
        "new_intents": dict(Counter(json.loads(r["messages"][-1]["content"])["intent"] for r in new)),
        "new_user_turn_counts": dict(Counter(sum(m["role"] == "user" for m in r["messages"]) for r in new)),
        "data_sha256": hashlib.sha256(serialized.encode()).hexdigest(),
        "v1_sha256": hashlib.sha256((BASE / "train.jsonl").read_bytes()).hexdigest(),
        "source_sha256": {
            file.name: hashlib.sha256(file.read_bytes()).hexdigest()
            for file in sorted((ROOT / "source").glob("*.tsv"))
        },
    }
    atomic(args.out / "train.jsonl", serialized)
    atomic(args.out / "train-origins.jsonl", "".join(packed(r) + "\n" for r in provenance))
    atomic(args.out / "training-summary.json", json.dumps(split_summary, ensure_ascii=False, indent=2) + "\n")
    print(packed(split_summary))


if __name__ == "__main__":
    main()
