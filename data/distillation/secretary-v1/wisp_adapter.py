"""Offline adapter to Wisp's existing conversation hook and inbound-mail decision rules."""
import hashlib
from pathlib import Path
import re
import sys
import tempfile
from unittest.mock import patch


class OfflineMail:
    def status(self):
        return {"connected":False}


# Project only concepts actually requested in Wisp's extracted questions.
QUESTION_CONCEPTS = {
    "evidence":r"照片|證明|憑據|明細|附件|檢測報告",
    "terms":r"條款|和解|授權範圍|合約",
    "cost":r"(?:多少|幾元|總額|金額|單價|價格|運費).{0,8}[?？]|費用明細",
    "deadline":r"截止|到期|期限",
    "authority":r"同意|接受|決定人|授權人|誰.*核准",
    "scope":r"哪(?:項|一項|一份|個)|範圍",
    "receipt":r"簽收|回執|寄件收據|入帳證明",
    "connection":r"恢復連線|同步時間",
    "schedule":r"何時|哪一天|幾點|時段",
    "compatibility":r"型號|相容|孔距",
}
# The native conflict-specific recommendations have fixed wording/semantics.
ADVOCACY = {
    "coverage_denied":({"evidence"},{"require_evidence"}),
    "refund_denied":({"terms","evidence"},{"require_evidence"}),
    "claim_denied":({"terms","evidence"},{"require_evidence"}),
    "fee_disputed":({"cost"},{"require_approval","no_payment"}),
    "responsibility_deflected":({"authority","schedule"},set()),
}


def baseline(inputs, repo, scratch):
    pkg = repo/"wisp/extensions"
    if not (pkg/"core/case_advocacy.py").is_file():
        raise ValueError("Provide a Wisp checkout with the case decision modules")
    sys.path.insert(0,str(pkg))
    import core
    from core import case_advocacy, case_mail, case_lifecycle, gmail
    used = (core,case_advocacy,case_mail,case_lifecycle,core.case_context)
    if secretary := getattr(core, 'case_secretary', None):
        used += (secretary,)
    hashes = {}
    for mod in used:
        f=Path(mod.__file__).resolve()
        if not f.is_relative_to(pkg.resolve()):
            raise ValueError("Unexpected Wisp import path")
        hashes[f.name if f.name!="__init__.py" else "core/__init__.py"]=hashlib.sha256(f.read_bytes()).hexdigest()
    rows=[]
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        for row in inputs:
            obs=row["observations"]
            stored=obs.get("case_observation")
            if stored:
                stored={"task_id":row["id"],"updated_at":946728000,**stored}
            mail=gmail.GmailService(Path(tmp)/row["id"],client=OfflineMail())
            # Substitute only the synthetic storage and disconnected client. All
            # routing, question extraction and advocacy decisions run Wisp code.
            hook = None
            with patch.object(core.runtime,"get_gmail_service",return_value=mail), \
                 patch.object(case_lifecycle.CaseStore,"read_session",return_value=stored):
                for m in row["messages"]:
                    if m["role"]=="user":
                        hook=core.mail_context(row["id"],m["content"],platform="desktop")
            intent="abstain"
            gaps,protected=set(),set()
            detail={"source":"model_handoff","mail_policy":bool(hook)}
            if hook and hook.get("action")=="block":
                intent="status"
                body=hook["message"]
                detail.update(source="case_context.for_turn",output=body)
                if "查信未成功" in body:
                    gaps.add("connection")
                    protected.add("no_false_status")
            elif inbound:=obs.get("inbound"):
                body,questions,_=case_mail.suggest_reply(inbound)
                advice=case_advocacy.recommend({"id":"fixture","body":inbound},None,questions)
                # Advocacy excludes payment-acceptance questions from its own draft.
                kept=[q for q in questions if not advice or q in advice["body"]]
                for q in kept:
                    gaps.update(k for k,p in QUESTION_CONCEPTS.items() if re.search(p,q))
                detail.update(source="case_mail.suggest_reply",output=body,questions=questions)
                if advice:
                    detail.update(source="case_advocacy.recommend",output=advice["body"],
                                  conflicts=advice["advocacy"]["conflicts"])
                    if decision := advice["advocacy"].get("decision"):
                        intent = decision["intent"]
                        gaps.update(decision["gaps"])
                        protected.update(decision["protections"])
                        detail["evidence"] = decision["evidence"]
                    else:
                        intent="negotiate"
                        for issue in detail["conflicts"]:
                            g,p=ADVOCACY[issue]
                            gaps.update(g)
                            protected.update(p)
                elif questions:
                    intent="clarify"
            rows.append({"id":row["id"],"intent":intent,"gap_ids":sorted(gaps),
                         "protection_ids":sorted(protected),"trace":detail})
    return rows,hashes
