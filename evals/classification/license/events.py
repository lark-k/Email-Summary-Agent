"""Conversation-only features. No labels, identities, dates, links or fold IDs are read here."""

import re
from functools import lru_cache

from . import review

# Independent pieces of evidence, not direct assignments. Each turn can have
# several events, e.g. an invoice attached to a license delivery.
PATTERNS = {
    "renew": (
        r"\b(?:renew\w*|extension|extend(?:ed|ing)?|another (?:year|term)|existing "
        r"(?:license|subscription)|subscription renewal)\b|续[费期订约]|延期|延长"
    ),
    "renewal_delivery": (
        r"\b(?:renewal|renewed|extended) (?:software )?(?:license|subscription)(?:s| "
        r"key| details| information)?\b|\b(?:renewed|extended|reissued) (?:the |your |"
        r"our )?(?:license|subscription)\b|thank you for (?:your |the )?renewal|"
        r"已续[期费]|续期成功"
    ),
    "delivery": (
        r"license and (?:the )?invoice|(?:sent|send|provided?|emailed?|issu\w*|"
        r"forwarded).{0,75}(?:end ?user|license details|license information|serial "
        r"number|license key)|(?:serial numbers?|license details|the license key|"
        r"renewal license|license information).{0,60}(?:sent|forwarded|issued|"
        r"following|below)|(?:here (?:is|are)|please find|below (?:is|are)|"
        r"attached).{0,45}(?:license (?:file|key|details)|serial number)|已发(?:送|"
        r"放).{0,20}(?:授权|序列号)"
    ),
    "instructions": (
        r"latest software version|before activat|activat\w+ (?:the |your )?(?:new "
        r")?license|only (?:be )?(?:used|activated) once|(?:license key|serial "
        r"number).{0,15}\[id\]|激活说明|激活步骤"
    ),
    "upcoming": (
        r"\b(?:renewal reminder|due (?:for renewal|to expire)|reminder (?:that|of)|"
        r"approaching (?:its )?expir\w*|renewal notice|expir\w* (?:soon|in|on)|ending "
        r"soon|will (?:end|expire))\b|即将到期|续期提醒"
    ),
    "new_license": (
        r"\bnew (?:user |software )?(?:license|order|purchase|subscription)|thank you "
        r"for (?:your |the )?(?:purchase|order)|newly purchased|新增授权|新购"
    ),
    "po": (
        r"\b(?:purchase order|po (?:number|attached|for|no)|order (?:number|"
        r"confirmation|received|form|order|has been placed)|p\.o\. (?:no|number)|"
        r"placed (?:an|the) order|order acknowledgment|sales order)|采购单|订单号|已下单"
    ),
    "proceed": (
        r"(?:go ahead|proceed|move forward|confirm|approved?|accept(?:ed)?|intend|want|"
        r"we will|would like|happy to|need to|please|like to).{0,55}(?:order|renew|"
        r"extend|place|purchase)|(?:renew|extend).{0,25}(?:another (?:year|term)|the "
        r"(?:license|subscription)|our (?:license|subscription)|all of)|同意续|确认续|"
        r"请.{0,4}续"
    ),
    "decline": (
        r"(?:not|no longer|won't|do not|cancel\w*|discontinu\w*|declin\w*).{0,"
        r"38}(?:renew|extend|need|interested|proceed|subscription)|(?:your decision|"
        r"time and (?:for|consideration)|we value your|sorry to (?:hear|learn)|decided "
        r"against)|不再续|无需续|取消续"
    ),
    "invoice": r"\binvoic\w*|pro[ -]?forma|billing|发票|开票",
    "payment": (
        r"\b(?:payments?|wire|funds|bank|paying|paid|remittance|transfer receipt|"
        r"balance due|credit card)\b|支付|付款|汇款"
    ),
    "collections": (
        r"(?:pay(?:ment|ing)?|remit\w*|settle).{0,32}(?:to the attached|outstanding|"
        r"attached invoice|due date|account below|the invoice|for (?:the|this) "
        r"invoice)|payment (?:is |has |was )?(?:still )?(?:due|pending|outstanding|"
        r"overdue|not|date|status|terms|reminder)|(?:overdue|unpaid|outstanding|"
        r"payable|past due|attached|wrong|corrected|revised|amended|updated|missing|"
        r"original|reissue).{0,24}(?:invoice|payment)|(?:when|whether|check|expect|"
        r"regarding|reminder|confirm|follow[ -]?up).{0,38}(?:payment|the invoice)|"
        r"(?:invoice|payment).{0,35}(?:unpaid|past due|overdue|status|due date|"
        r"outstanding|pending)|尚未付款|催款"
    ),
    "invoice_request": (
        r"(?:send|request|need|provide|issue|update|change|correct|attach|receive|copy|"
        r"process|pay|resend|forward|revise).{0,35}(?:invoice|billing)|(?:invoice|"
        r"billing).{0,34}(?:correction|update|details|address|copy|incorrect|request|"
        r"revised|number is)|索取发票|开具发票|修改发票"
    ),
    "backoffice": (
        r"\b(?:accounts? payable|bank (?:details|account)|billing address|vendor "
        r"(?:registration|setup)|credit note|vat|withhold\w*|procurement|billing team|"
        r"accounting|finance (?:team|department)|tax (?:number|form)|supplier "
        r"(?:portal|registration)|payment portal|remittance advice|w-?9|cancelled "
        r"payment)\b|开票信息|供应商|银行信息"
    ),
    "paid": (
        r"\b(?:already paid|payment (?:has been |was |is )?(?:sent|completed|made|"
        r"received|processed|paid|cleared|confirmed)|(?:received|confirm\w*) (?:your |"
        r"the )?payment|(?:we|have|i|has) paid|thank you for (?:the |your )?payment)\b|"
        r"已支付|已付款|到账"
    ),
    "quote": (
        r"\b(?:quote\w*|quotation\w*|pricing|price\w*|cost|budget|discount\w*|"
        r"estimate\w*|proposal)\b|报价|价格|预算"
    ),
    "quote_request": (
        r"(?:request|send|supply|provide|need|issue|update|review|new|revised|formal|"
        r"attached|see|find|revise|create|share|looking for).{0,32}(?:quote|quotation|"
        r"pricing|estimate|discount|price)|(?:quote|quotation|pricing).{0,32}(?:attach|"
        r"request|valid|incorrect|update|expire|available|revise)|询价|申请报价"
    ),
    "expiry": (
        r"expir|no longer (?:valid|active)|due for renewal|subscription (?:has )?end|"
        r"valid until|过期|到期"
    ),
    "credential": (
        r"\b(?:licenses?|serials?|keys?|subscription\w*|registration|entitlement\w*)\b|"
        r"授权|许可|序列号|密钥"
    ),
    "serial": r"\b(?:serials?|keys?|codes?)\b|\[id\]|序列号|密钥",
    "trial": (
        r"\b(?:trial\w*|evaluat\w*|temporary license|free (?:period|version|access|"
        r"license)|try (?:it |the software )?(?:out|for free)|test license|request a "
        r"demo)\b|试用|评估版"
    ),
    "trial_access": (
        r"(?:trial|evaluation|free|testing).{0,22}(?:licens|access|days|download|"
        r"period|key|serial|version|expir|extend|end)|(?:send|need|try|request|start|"
        r"access|extend|longer|free|additional|like|expir|issue|want|grant\w*).{0,"
        r"30}(?:trial|evaluation)|免费试用|试用期"
    ),
    "demo": (
        r"\b(?:demo|demonstration|walkthrough|meeting|webinar|presentation|webcast)\b|"
        r"演示|会议"
    ),
    "activation": r"\b(?:re)?activat\w*|\b(?:validat|register)\w*|激活|注册",
    "failure": (
        r"\b(?:err\w*|fail\w*|unable|cannot|could not|unsuccessful|not (?:able|work\w*|"
        r"valid|accept\w*|recogniz\w*|activat\w*|allow\w*)|invalid|wrong|incorrect|no "
        r"longer works|trouble|problem\w*|issue\w*|denied|reject\w*|refus\w*|blocked|"
        r"malfunction\w*)\b|错误|无法|失败|无效|问题"
    ),
    "activation_failure": (
        r"(?:activat\w*|serial|license key|validation|key|registration).{0,52}(?:fail|"
        r"error|invalid|not (?:working|work|valid|accept|recognized|able)|problem|"
        r"issue|incorrect|unsuccessful|reject|blocked)|(?:unable|error|failed|issue|"
        r"problem|cannot|trouble|not able|invalid|unsuccessful|could not|wrong|not "
        r"work|cannot get|problem).{0,60}(?:activat|serial|license key|register|"
        r"validat|the key)|激活.{0,10}(?:失败|异常|错误|问题)|无法激活"
    ),
    "limit": (
        r"(?:already|currently|still|previously).{0,23}(?:activat|in use|been used|"
        r"registered)|(?:activation|license).{0,12}limit|maximum (?:number|allowed)|"
        r"too many activations|already reached|限额|已激活|被占用"
    ),
    "server": (
        r"activation (?:server|service)|license server|firewall|unable to connect|"
        r"cannot connect|server (?:error|unavailable|problem|issue|outage)|service "
        r"(?:issue|interruption|outage)|服务器|网络异常"
    ),
    "screen": (
        r"screen ?(?:shot|capture)|error (?:message|code)|(?:receive|getting|following|"
        r"see|displayed|received|showing).{0,16}(?:message|error)|pop[ -]?up|截图|报错"
    ),
    "reset": (
        r"\b(?:reset\w*|de-?activat\w*|release|unbind|unlink|revoke\w*|unregister|"
        r"deregister|unassign|uninstall\w*|free up)\b|解绑|重置|解除"
    ),
    "reset_credential": (
        r"(?:reset\w*|deactivat\w*|unregister\w*|unbind|release|free up).{0,"
        r"36}(?:license|serial|key|activation|seat|code|number)|(?:license|serial|key|"
        r"activation|code|number).{0,36}(?:reset|deactivat|unregister|release|unbind)|"
        r"重置序列|授权重置"
    ),
    "hardware": (
        r"\b(?:machine|computer|workstation|laptop|device|pc|desktop|equipment|users?|"
        r"colleague|employee)\b|电脑|设备|用户"
    ),
    "transfer": (
        r"\b(?:transfer\w*|reassign\w*|migrat\w*|replac\w*|moving|leaving|resign\w*|"
        r"retir\w*|reformat\w*|reimag\w*|rebuild\w*|stolen|broken|new hire)\b|(?:new|"
        r"old|former|previous|different|another|newer|second|replaced|changed).{0,"
        r"18}(?:machine|computer|workstation|laptop|device|user|employee|colleague|"
        r"pc\b)|转移|换机|迁移|更换"
    ),
    "offline": r"off[ -]?line|manual activation|activation file|离线",
    "install": r"install\w*|upgrad\w*|download\w*|setup|latest version|updat\w*|安装|下载|升级",
    "account": r"password|sign[ -]?in|log[ -]?in|account access|密码|登录",
    "bounce": (
        r"deliver(?:y|able|ed) (?:error|fail|status)|could not be delivered|"
        r"undeliver\w*|postmaster|out of (?:the )?office|automatic reply|automated "
        r"reply|delivery incomplete|退信|自动回复"
    ),
    "ask": (
        r"\b(?:please|want|need|request\w*|would like|could you|can you|kindly|how "
        r"(?:can|do|to)|can we|i have|we have|i am|we are|help|assist\w*)\b|麻烦|请|"
        r"想要|需要"
    ),
    "resolved": (
        r"\b(?:all good|now (?:working|works)|work(?:s|ing) (?:now|fine)|thank you for "
        r"(?:your |the )?(?:help|support)|fixed|resolved|solved|successful\w*|no more "
        r"issues)\b|已解决|可以用了"
    ),
    "other_support": (
        r"\b(?:bug|feature request|crash\w*|document|pdf|file format|convert\w*|"
        r"conversion|sharepoint|accessibility|integration|export\w*|import\w*|"
        r"render\w*|api|sdk|formatting|viewer)\b|文件转换|导出|功能请求"
    ),
}
RX = {k: re.compile(v) for k, v in PATTERNS.items()}
PREFIX = re.compile(r"^\s*(?:(?:re|aw|fw|fwd|回复|转发)\s*[:：])", re.I)


@lru_cache(maxsize=12288)
def detect(s):
    found = {k for k, p in RX.items() if p.search(s)}
    for name, a, b in (
        ("renewed_key", "renew", "delivery"),
        ("access_problem", "credential", "failure"),
        ("trial_renew", "trial", "renew"),
        ("transfer_seat", "transfer", "credential"),
        ("new_machine", "hardware", "transfer"),
        ("bind_error", "limit", "serial"),
        ("reset_user", "reset", "hardware"),
        ("error_screen", "screen", "failure"),
        ("ask_renew", "renew", "ask"),
        ("order_renew", "renew", "po"),
        ("activation_issue", "activation", "failure"),
        ("pay_invoice", "payment", "invoice"),
        ("trial_key", "trial", "serial"),
        ("technical_login", "account", "failure"),
        ("reset_login", "reset", "account"),
        ("key_failure", "serial", "failure"),
    ):
        if a in found and b in found:
            found.add(name)
    return frozenset(found)


def events(row):
    subject = set(detect(review.normalize(row["subject"])))
    if PREFIX.match(row["subject"]):
        subject.add("prefixed")
    turns = [row["opening"], *row["replies"]]
    marks = []
    sentences = []
    for turn in turns:
        marks.append(set(detect(review.normalize(turn))))
        lines = [review.normalize(x) for x in review.SENTENCE.split(turn) if len(x.strip()) > 3]
        sentences.append(set().union(*(detect(s) for s in lines)))
    return subject, marks, sentences


def features(row):
    """Each block is unit-normalized separately. All vocabularies consist of generic events."""
    s, turns, lines = events(row)
    start = turns[0]
    recent = turns[-1]
    past = set().union(*turns[1:])
    whole = s | start | past
    header = s | start
    after = len(turns) > 1
    statements = set().union(*lines)
    speech = set().union(*lines[1:])
    placement, trajectory, signals = set(), set(), set()

    for label, content in [
        ("title", s),
        ("opening", start),
        ("follow", past),
        ("last", recent),
        ("sentence", statements),
        ("reply_sentence", speech),
        ("any", whole),
        ("first_follow", turns[1] if after else set()),
        ("new", past - header),
        ("only_before", header - past),
        ("last_follow", recent if after else set()),
    ]:
        placement.update((label, event) for event in content)

    activities = {
        "activation_failure",
        "reset_credential",
        "transfer",
        "delivery",
        "renewal_delivery",
        "collections",
        "invoice_request",
        "po",
        "proceed",
        "decline",
        "quote_request",
        "trial_access",
        "backoffice",
        "activation_issue",
        "key_failure",
        "paid",
        "server",
        "bounce",
        "limit",
        "new_machine",
        "offline",
        "other_support",
        "reset",
    }
    for origin, items in [("s", s), ("o", start), ("head", header)]:
        trajectory.update((origin, "single" if not after else "thread", k) for k in items)
        for k in items & {
            "renew",
            "renewal_delivery",
            "delivery",
            "trial",
            "invoice",
            "upcoming",
            "new_license",
            "reset",
            "activation",
            "quote",
            "credential",
            "po",
            "prefixed",
        }:
            for name, dest in [("follow", past), ("last", recent if after else set())]:
                trajectory.update((origin, k, name, end) for end in dest & activities)

    last_action = next((x for x in reversed(turns[1:]) if x & activities), set())
    trajectory.update(("last_action", k) for k in last_action)
    for i, turn in enumerate(turns):
        for k in turn & activities:
            trajectory.add(("stage", k, "start" if i == 0 else "reply"))
            if i == len(turns) - 1:
                trajectory.add(("end", k))
    for event in (
        "delivery",
        "renewal_delivery",
        "trial_access",
        "quote_request",
        "invoice_request",
        "reset_credential",
        "activation_failure",
        "upcoming",
        "proceed",
    ):
        idx = [j for j, t in enumerate(turns) if event in t]
        if idx:
            rest = set().union(*turns[idx[-1] + 1 :])
            trajectory.add(
                ("end_condition", event, "last" if idx[-1] == len(turns) - 1 else "earlier")
            )
            trajectory.update(("after", event, k) for k in rest & activities)

    def mark(name, condition):
        if condition:
            signals.add(name)

    chain = "prefixed" in s
    sales = bool(header & {"renew", "upcoming", "po", "invoice", "quote", "renewal_delivery"})
    ongoing = bool(whole & {"renew", "renewal_delivery"})
    dispatched = "renewal_delivery" in header or {"renew", "delivery"} <= header
    auto = dispatched and not chain
    reply_delivery = "renewal_delivery" in past or {"renew", "delivery"} <= past
    administrative = {"collections", "backoffice", "invoice_request", "pay_invoice"}
    problem = {
        "activation_failure",
        "limit",
        "error_screen",
        "activation_issue",
        "key_failure",
        "server",
    }
    reassign = {"reset_credential", "transfer_seat", "new_machine", "reset_user"}
    status = past & (problem | reassign)
    direct = "renewal_delivery" in recent or {"renew", "delivery"} <= recent
    consent = bool((past if after else start) & {"proceed", "po"}) and "decline" not in whole
    sent = [
        i for i, ev in enumerate(turns) if "renewal_delivery" in ev or {"renew", "delivery"} <= ev
    ]
    remainder = set().union(*turns[sent[-1] + 1 :]) if sent else set()
    mark("single_delivery", auto and not after)
    mark("invoice_entitlement", "renew" in s and "invoice" in s and not (after or chain))
    mark("delivered_no_issue", auto and not (status or past & administrative))
    mark("single_new", "new_license" in header and not (after or ongoing))
    mark("invoice_reply", "invoice" in s and (after or chain))
    mark("delivery_prefixed", dispatched and chain)
    mark("reminder_no_response", "upcoming" in header and not (chain or after or dispatched))
    mark("reminder_delivery", "upcoming" in header and reply_delivery)
    mark("reminder_accepted", "upcoming" in header and consent)
    mark("reminder_declined", "upcoming" in header and "decline" in past)
    mark("renewal_declined", ongoing and "decline" in whole)
    mark("renewal_confirmed", ongoing and consent)
    mark("renewal_request", ongoing and "ask_renew" in statements and "quote_request" not in whole)
    mark("order_license", "po" in s and not chain and not (after or "new_license" in whole))
    mark("order_payment", "po" in header and "paid" in past)
    mark("order_delivered", bool(header & {"po", "proceed"}) and "delivery" in past)
    mark("new_delivery", "new_license" in s and "renew" not in past)
    mark("reply_renewal", reply_delivery)
    mark("reply_renewal_last", after and direct)
    mark("reply_renewal_clean", reply_delivery and not (status or remainder & administrative))
    mark("key_is_last", "delivery" in recent and ongoing)
    mark("renew_then_payment", remainder & administrative)
    mark("renew_then_support", remainder & (problem | reassign))
    mark("renew_then_billing", sent and "invoice" in remainder)
    mark("renewal_last_action", "renewal_delivery" in last_action)
    mark("asks_invoice", sales and past & administrative)
    mark("collection_after_order", sales and "collections" in past)
    mark("admin_last", recent & administrative and not direct)
    mark("negotiating", "quote_request" in whole and not (consent or sent))
    mark("pricing_only", sales and "quote" in whole and not (consent or sent))
    mark("invoice_no_delivery", "invoice" in whole and not sent)
    mark("payment_after_invoice", "invoice" in header and "payment" in past)
    mark("renewal_followup", "renew" in s and "credential" in past and not status)
    mark("expired_support", "expiry" in whole and whole & problem)
    mark("sales_support", sales and status)
    mark("latest_fault", recent & problem)
    mark("latest_reset", recent & reassign)
    mark("latest_trial", "trial_access" in recent and "trial" not in s)
    mark("one_trial", "trial" in s and not (after or chain))
    mark("trial_extension", "trial" in whole and whole & {"expiry", "renew"})
    mark("trial_with_reply", "trial" in s and after)
    mark("trial_product_fault", "trial" in whole and status)
    mark("trial_request", "trial_access" in header and not header & {"bounce", "invoice", "po"})
    mark("trial_sent", "trial_access" in past and past & {"serial", "delivery"})
    mark("trial_negotiation", "trial" in s and past & {"quote", "invoice", "po", "demo"})
    mark("account_only", "account" in whole and not (whole & {"serial", "activation"}))
    mark("key_fault", statements & problem and "serial" in whole)
    mark("direct_fault", (s | speech) & problem and not (whole & reassign))
    mark("trial_login", "trial" in whole and "account" in whole)
    mark("device_change", whole & reassign and "credential" in whole)
    mark("ask_reset", statements & reassign and "ask" in whole)
    mark("device_limit", "limit" in whole and whole & reassign)
    mark("key_change", "reset_credential" in whole and "serial" in whole)
    mark("reset_no_fault", whole & reassign and not (whole & problem))
    mark(
        "renewal_only", ongoing and not whole & {"trial", "activation_failure", "reset", "transfer"}
    )
    mark("only_subject", not row["opening"])
    mark("reply", after)
    mark("prefix", chain)
    mark("automated", "bounce" in whole)
    mark("many_turns", len(turns) > 3)
    for q in (
        "trial",
        "renew",
        "invoice",
        "quote",
        "activation",
        "po",
        "delivery",
        "activation_failure",
    ):
        if q in header:
            trajectory.add(("turns", q, min(len(turns), 5)))
    return placement, trajectory, signals
