"""Identify action, response and follow-up order from the same sanitized turns.

Detections are binary or ordinal features. The classifier never sees thread IDs,
individual names, calendar fields, order numbers, or tracker columns as inputs.
"""

import re
from functools import lru_cache

import numpy as np

from . import review

VOCAB = {
    "agreement": (
        r"\b(?:subscription|license|renewal|maintenance|validity|entitlement)\b|授权|"
        r"有效期|订阅"
    ),
    "renew": (
        r"\b(?:renew(?:s|al|als|ed|ing)?|extend(?:ed|ing)?|extension|additional year|"
        r"another year|next year)\b|续[期约费订]|延期"
    ),
    "reminder": (
        r"\b(?:renewal reminder|due for renewal|renewal notification|prior to "
        r"expiration|time to renew|renewal notice)|即将到期|续费提醒"
    ),
    "notice_body": (
        r"\b(?:due for renewal|after (?:the )?expir\w*|if (?:it is |they are )?not "
        r"renewed|any changes? (?:to|in) the number of license\w*|will expire (?:soon|"
        r"in|on))|到期后|即将到期"
    ),
    "delivery_title": (
        r"\b(?:renewal|renewed|extended) (?:software )?licenses? (?:and|&|with) (?:an? "
        r"|the )?invoice|续[期费].{0,12}发票"
    ),
    "deliver_renew": (
        r"\b(?:renewal|renewed|extended) (?:software )?license (?:key|information|"
        r"details|files?)\b|\b(?:renewal|renewed) (?:license|subscription).{0,"
        r"45}(?:sent|issued|emailed|delivered)|(?:license|subscription)s? (?:is|are|"
        r"was|were|ha[vs]e? been) (?:now |successfully )?(?:renewed|extended)|(?:have|"
        r"we) (?:now |successfully )?(?:renewed|extended) (?:the|your|all) (?:license|"
        r"subscription)|thank you for (?:your |the )?renewal|续[费期]成功|已为.{0,"
        r"20}续[期费]"
    ),
    "deliver_key": (
        r"license (?:details|file|information) (?:and the invoice )?(?:has|have|were|"
        r"was)|(?:sent|send|emailed|forwarded|delivered).{0,90}(?:end[ -]?user|license "
        r"details|license information|license key)|license details.{0,90}(?:sent|"
        r"provided|end[ -]?user)|(?:key|serial numbers?) (?:has|have) been (?:issued|"
        r"sent)|license key.{0,15}\[id\]|已发放|已发送.{0,10}授权"
    ),
    "guide": (
        r"latest software version before|make sure (?:that )?(?:the )?end[ -]?users?|"
        r"latest version of the software before|installation instructions|before "
        r"activating|for the installation|激活前|安装说明"
    ),
    "delivery_new": (
        r"\bnew (?:software )?licen[sc]e (?:and|&|with) (?:the )?invoice|thank you for "
        r"(?:your |the )?purchase|new license (?:details|information)|新购授权"
    ),
    "add": (
        r"additional (?:new )?(?:licenses?|users?|seats?|serials?)|add (?:one|another|"
        r"more|\d+|an additional) (?:license|seat|user)|add[- ]on|same expiration date|"
        r"额外授权|增购"
    ),
    "po": (
        r"\bp\.?\s?o\.?\b|\bpurchase orders?\b|(?:attached |new |our |the )(?:sales "
        r")?order (?:no\b|number|for|form|confirmation|has)|order confirmation|"
        r"purchase requisition|采购单|采购订单"
    ),
    "order_title": (
        r"\b(?:purchase order|order (?:no\b|number|confirmation|order)|new order|"
        r"order\s?[#:]|p\.?\s?o\.? (?:number|#|no\b))|采购订单"
    ),
    "order_attachment": (
        r"(?:please (?:find|see)|kindly find|attach\w*|enclos\w*|issue[ds]?|placed|"
        r"sent|provid\w*|confirm receipt|new|our|received the|see the).{0,"
        r"50}(?:purchase order|\bpo\b|order number|order confirmation)|(?:purchase "
        r"order|attached order|\bpo\b).{0,42}(?:attached|received|placed|issued|"
        r"confirm|receipt|processing|accept|delivery)|确认下单|附上订单"
    ),
    "receipt": (
        r"\b(?:order|license|renewal|purchase|request) (?:has been |was |is "
        r")?(?:successfully )?(?:processed|placed|approved|confirmed|accepted|complete|"
        r"received)|(?:has|have) been processed|订单确认|下单成功"
    ),
    "go": (
        r"(?:we will|i will|we would like to|i would like to|we want to|want to|"
        r"decided to|please|kindly|need to|like to|go ahead|proceed|moving forward|"
        r"move forward|approved|wish to|we intend to|we are going to|happy to).{0,"
        r"45}\b(?:renew|renewal|extend)\b|\brenew (?:our|my|these|those|the|all|for|"
        r"another)\b|(?:proceed with|confirming|go ahead with).{0,30}renewal|请续|"
        r"确定续|同意续|需要续"
    ),
    "reject": (
        r"(?:will not|do not|no longer|not planning|not going|decided not|declin\w*|"
        r"cancel\w*|discontinu\w*|not interested).{0,40}(?:renew|extend|license|"
        r"subscription|proceed|purchase)|(?:we value your feedback|your decision|sorry "
        r"to hear|again for your time|lost you as a customer)|不再续|取消续|无需续"
    ),
    "expiry": r"\bexpir(?:y|ed|es|ing|ation)\b|no longer active|valid until|已过期|到期",
    "invoice": r"\binvoic\w*|\bbilling (?:details|information|address)|pro[- ]?forma|发票|账单",
    "ask_invoice": (
        r"(?:please|could|would|kindly|can you|request|need|send|provide|issue|copy|"
        r"correct|resend|update|new|revised|amend|change|reissue|receive|waiting|"
        r"missing|pay|process|forward|obtain|require).{0,48}\binvoic\w*|(?:the|an|our|"
        r"your|this) invoice.{0,35}(?:for payment|directly|address|correct|number|"
        r"changed|updated|processed|wrong)|开票|索取发票|修改发票"
    ),
    "collections": (
        r"\b(?:outstanding|unpaid|overdue|past due|settle|remit|follow[ -]?up on).{0,"
        r"38}(?:invoice|amount|payment)|(?:the payment|payment to the attached|payment "
        r"status|payment (?:for|date|terms|is due|has not|was not)|payment reminder|to "
        r"the attached invoice|funds have|balance due|invoice is (?:still )?(?:open|"
        r"unpaid|overdue))|催款|未付款|支付状态"
    ),
    "finance": (
        r"\b(?:payment|paid|paying|pay|bank|wire|remittance|funds|credit card|credit "
        r"note|accounts? payable|financial|accounting|finance department|tax|billing|"
        r"vendor details|vat|supplier|receipt for|billing address|bill to)\b|已付|支付|"
        r"付款|银行|收款"
    ),
    "quote": (
        r"\b(?:quotation\w*|quote\w*|pricing|price\w*|costs?|discount\w*|price list|"
        r"estimates?|proposals?)\b|报价|价格|询价"
    ),
    "ask_quote": (
        r"(?:please|want|formal|request|send|provide|issue|revise|change|update|give|"
        r"ask|share|need|like|require|new|latest|obtain|renewal).{0,40}(?:quotation|"
        r"quote\b|pricing|price)|(?:quotation|quote\b).{0,25}(?:update|change|correct|"
        r"request|revise)|请报价|索取报价"
    ),
    "quote_sent": (
        r"(?:find|see|attached|attach|included|provided|enclosed|send|sent|"
        r"forwarded).{0,45}(?:quotation|quote\b)|(?:quotation|quote\b).{0,"
        r"40}(?:attached|included|enclosed|sent|provided)|已报价"
    ),
    "trial": (
        r"\b(?:trial\w*|evaluation|free version|free (?:test|license|access)|evaluate|"
        r"testing license)\b|试用|评估版"
    ),
    "trial_notice": (
        r"free trial (?:license|ending)|your (?:free )?trial (?:is|will)|thank you for "
        r"trying|hope (?:your|the) (?:free )?trial|trial details|免费试用即将"
    ),
    "trial_offer": (
        r"(?:issue|receive|sent|send|grant|provide|offer|start|extend|request|want|"
        r"interested|access|need|like|using|activate|extra|another|longer|test|"
        r"evaluation|expired|day|days).{0,32}(?:trial|evaluation (?:license|access))|"
        r"(?:trial|evaluation).{0,32}(?:period|extension|license|access|details|"
        r"version|key|days|serial|expir|granted|sent|extended|start|continued)|"
        r"(?:trial|evaluation) agreement|免费试用|试用期|试用授权"
    ),
    "trial_issued": (
        r"thank you for trying|trial (?:license |access )?(?:details|information|"
        r"serial|key)|(?:grant\w*|offer\w*|extend\w*|provide\w*|sent|issued?|"
        r"additional|another).{0,36}(?:free |day )?trial|(?:trial|evaluation) "
        r"(?:access|period|license).{0,25}(?:extended|provided|granted|activate|valid)|"
        r"find (?:the )?(?:attached )?(?:trial|evaluation) agreement|试用已开通|"
        r"已延长.{0,10}试用"
    ),
    "academic": (
        r"\b(?:academic|education\w*|students?|teaching|university|research|school|"
        r"classroom|professor)\b|学生|学术"
    ),
    "demo": (
        r"\b(?:demo|demonstration|walkthrough|schedule a (?:call|meeting)|meeting|"
        r"webinar)\b|演示|会议"
    ),
    "interested": (
        r"\b(?:purchas\w*|buy\w*|order|proceed|subscrib\w*|annual|cost|paid version)\b|"
        r"购买|采购"
    ),
    "auto": (
        r"do not reply|automated (?:message|email|notification|response)|click (?:here|"
        r"below) to activate your account|postmaster|not delivered|message delivery|"
        r"undeliver\w*|out of (?:the )?office|自动回复|退信"
    ),
    "activation": r"\b(?:re)?activat\w*|\b(?:register\w*|validation)\b|激活|注册",
    "key": r"\b(?:serials?|keys?|registration codes?|activation codes?)\b|\[id\]|序列号|密钥",
    "activation_bad": (
        r"(?:activation|activating|activate|registration|validation|serial number|key|"
        r"code).{0,48}(?:error|failed|failure|invalid|not working|not work|does not|"
        r"not valid|not be activated|not recognized|not accepted|wrong|problem|"
        r"issues?\b|unable|not activate|already in use|only activated|cannot)|"
        r"(?:unable|cannot|could not|not able|not possible|not allow\w*|failed|failure|"
        r"problem|issues?\b|trouble|wrong|invalid|error|not working|not activat\w*|"
        r"unsuccessful).{0,48}(?:activat|register|serial number|license key|the key|"
        r"code\b)|激活失败|无法激活|激活错误|密钥无效"
    ),
    "fault": (
        r"\b(?:error\w*|invalid|failed|failure|fails|trouble|problem\w*|cannot|unable|"
        r"could not|does not work|not valid|not activate|not working|not recognized|"
        r"not accept\w*|wrong|incorrect|rejected|not able to|unsuccessful|not possible|"
        r"issues?\b|denied)\b|无法|报错|失败|错误"
    ),
    "screen": (
        r"\b(?:screenshot\w*|screen shot\w*|capture|pop[ -]?up|error (?:message|code)|"
        r"message (?:below|saying)|following error|below error|prompts?)\b|截图|错误信息"
    ),
    "limit": (
        r"already (?:been )?(?:in use|activated|used|registered)|maximum number|"
        r"reached the limit|activation limit|only activated|已被激活|次数上限"
    ),
    "attempt": (
        r"\b(?:tried|trying|attempt\w*|getting|received|keep\w*|when|while|as soon as|"
        r"i get|it says|we get|cannot|unable|not able)\b|尝试|提示"
    ),
    "connection": (
        r"activation (?:server|service)|license server|firewall|server (?:error|"
        r"problem|issue|unavailable)|service (?:outage|interruption|disruption)|unable "
        r"to (?:connect|reach)|服务器|防火墙"
    ),
    "setup": r"\b(?:install\w*|uninstall\w*|setup|upgrad\w*|download\w*|updat\w*)\b|安装|升级",
    "latest": (
        r"\b(?:updated|latest|new|recent|previous|old|older|last year|current|earlier|"
        r"recently)\b|最新|去年|旧版"
    ),
    "offline": r"off[ -]?line|manual (?:activation|validation)|activation file|离线|激活文件",
    "plain_file": (
        r"activation file|offline file|\.lic\b|find (?:the )?(?:file )?attached|file "
        r"attached|激活文件"
    ),
    "reset": (
        r"\b(?:reset\w*|de-?activat\w*|unbind\w*|unregister\w*|releas\w*|unassign\w*|"
        r"free up)\b|重置|解绑"
    ),
    "reset_done": (
        r"(?:been|have|has|we|just|successfully|already|now|i|was).{0,20}(?:reset|"
        r"deactivat\w*)|(?:reset|released|unbound) for reactivation|已重置|已解绑"
    ),
    "reset_ask": (
        r"(?:can you|need|please|would|could|possible|assist|want|help|request|"
        r"necessary|must|should).{0,42}(?:reset|deactivat\w*|release|unbind)|(?:reset|"
        r"deactivat\w*).{0,32}(?:please|request|needed|necessary|possible)|请.{0,"
        r"6}(?:解绑|重置)"
    ),
    "move": (
        r"\b(?:transfer\w*|reassign\w*|migrat\w*|leaving|resign\w*|retir\w*|moving|"
        r"switched|stolen|reimage\w*|reformat\w*)\b|(?:another|old|new|different|other|"
        r"previous|replacement|former|change\w*|replaced|broken).{0,18}(?:users?|"
        r"machines?|computers?|devices?|workstations?|laptops?|pc\b|employees?|"
        r"colleague\w*)|换机|更换|转移"
    ),
    "computer": (
        r"\b(?:devices?|machines?|computers?|workstations?|laptops?|desktops?|pcs?)\b|"
        r"设备|机器"
    ),
    "account": (
        r"\b(?:password|login|log in|sign in|account activation|identity|account "
        r"access)\b|密码|登录"
    ),
    "product": (
        r"\b(?:pdf|conversion|convert\w*|document\w*|export\w*|bug|reporting|crash\w*|"
        r"plugin|integration|feature request|insert\w*|equation\w*|formatting|"
        r"preferences|accessibility)\b|转换|功能|导出"
    ),
    "disclaimer": (
        r"feel free|reach out|further (?:assistance|questions)|if (?:you|they|there|"
        r"any)|contact (?:our|us|me)|should you|in case of|please make sure|please "
        r"note|do not hesitate|before activating|if needed|如有|请注意"
    ),
    "problem_report": (
        r"\b(?:i|we|my|our|user\w*|customer\w*|client\w*|experienc\w*|received|got|"
        r"getting|having|cannot|tried|need|below|following|unable|show\w*)\b|客户|用户|"
        r"遇到"
    ),
}
RX = {key: re.compile(s) for key, s in VOCAB.items()}
PREFIX = re.compile(r"^\s*(?:(?:re|aw|fw|fwd|回复|转发)\s*[:：])", re.I)


@lru_cache(maxsize=32768)
def parse(s):
    return frozenset(k for k, p in RX.items() if p.search(s))


def turn_events(s):
    tags = set(parse(review.normalize(s)))
    for line in review.SENTENCE.split(s):
        if len(line.strip()) < 4:
            continue
        h = parse(review.normalize(line))
        if "disclaimer" in h and not h & {"attempt", "screen", "connection", "reset_done"}:
            continue
        if h & {"activation", "key"} and "fault" in h:
            tags.add("specific_issue")
        if (
            h & {"activation", "key"}
            and h & {"screen", "attempt"}
            and h & {"fault", "activation_bad", "limit"}
        ):
            tags.add("reported_error")
        if (
            h & {"activation", "key"}
            and h & {"failure", "fault", "limit"}
            and "problem_report" in h
        ):
            tags.add("personal_error")
        if "activation_bad" in h and h & {"activation", "key"}:
            tags.add("direct_error")
        if "trial_issued" in h and "trial" in h:
            tags.add("direct_trial")
        if "renew" in h and "go" in h and "reject" not in h and "ask_quote" not in h:
            tags.add("order_renewal")
        if "invoice" in h and "ask_invoice" in h and not h & {"deliver_renew", "deliver_key"}:
            tags.add("invoice_action")
    if "deliver_renew" in tags and ("deliver_key" in tags or "guide" in tags or "invoice" in tags):
        tags.add("renewal_fulfilled")
    if "delivery_new" in tags or (
        "guide" in tags and "invoice" in tags and "deliver_renew" not in tags
    ):
        tags.add("issued_new")
    if (
        "deliver_key" in tags
        or ("guide" in tags and "invoice" in tags)
        or "renewal_fulfilled" in tags
    ):
        tags.add("issued")
    if "notice_body" in tags and "quote" in tags:
        tags.add("reminder_sent")
    if not tags & {"issued", "reminder_sent", "trial_notice"}:
        if tags & {"invoice_action", "collections"} or {"invoice", "finance"} <= tags:
            tags.add("billing_action")
        if "invoice" in tags:
            tags.add("free_invoice")
        if tags & {"ask_quote", "quote_sent"}:
            tags.add("price_action")
        if "finance" in tags:
            tags.add("money_action")
        if "reject" in tags:
            tags.add("declined")
    if "order_attachment" in tags and not tags & {"issued", "reminder_sent"}:
        tags.add("order_placed")
    if "trial" in tags and (tags & {"trial_notice", "direct_trial", "trial_issued"}):
        tags.add("access")
    if tags & {"reported_error", "direct_error", "personal_error"}:
        tags.add("trouble")
    if "specific_issue" in tags and ("screen" in tags or "attempt" in tags):
        tags.add("shown_error")
    if "reset" in tags and tags & {"key", "activation", "agreement"}:
        tags.add("unbind")
    if "move" in tags and tags & {"computer", "key", "agreement", "activation"}:
        tags.add("transfer")
    return tags


def actions(row):
    title = set(parse(review.normalize(row["subject"])))
    linked = bool(PREFIX.match(row["subject"]))
    seq = [turn_events(x) for x in (row["opening"], *row["replies"])]
    n = len(seq) - 1
    opening, end = seq[0], seq[-1]
    initial = title | opening
    follow = set().union(*seq[1:])
    first_reply = seq[1] if n else set()
    all_e = initial | follow
    refresh = bool(
        initial & {"reminder", "delivery_title", "reminder_sent", "renew", "deliver_renew"}
    )
    renewal = bool(all_e & {"renew", "deliver_renew"})
    renewal_sent = "deliver_renew" in follow
    reminder = bool(initial & {"reminder_sent", "reminder"})
    header_sent = bool(initial & {"delivery_title", "renewal_fulfilled"})
    after_init = set().union(*(seq[1:] if (not linked and (reminder or header_sent)) else seq))
    administrative = {"free_invoice", "billing_action", "money_action", "price_action"}
    blocker = {"activation_bad", "trouble", "unbind", "transfer", "limit", "screen"}
    y = {}

    def put(name, value):
        y[name] = int(bool(value))

    def last(flag):
        return max((j for j, t in enumerate(seq) if flag in t), default=-1)

    def later_than(a, b):
        return last(a) > last(b) >= 0

    def after(flag):
        pos = last(flag)
        return set().union(*seq[pos + 1 :]) if pos >= 0 else set()

    sent_tail = after("deliver_renew")
    message_tail = after("issued")
    active_trial = "trial" in all_e
    trial_tail = after("access")
    sales = bool(
        all_e
        & {"order_placed", "issued", "billing_action", "money_action", "price_action", "interested"}
    )
    any_issue = bool(all_e & blocker)
    actual_issue = bool(
        all_e & {"personal_error", "reported_error", "direct_error", "shown_error", "limit"}
    )
    any_move = bool(all_e & {"reset_ask", "reset_done", "transfer", "unbind"})
    nonauto = [t for t in seq if not t & {"issued", "reminder_sent", "trial_notice", "auto"}]
    human = set().union(*nonauto)

    put("re_or_fw", linked)
    put("responses", n)
    put("short_conversation", 0 < n <= 2)
    put("ongoing_conversation", n >= 3)
    put("empty_opening", not row["opening"])
    put("title_has_order", title & {"po", "order_title"})
    put("title_has_quote", "quote" in title)
    put("title_is_renewal", "renew" in title)
    put("initial_reminder", reminder)
    put("initial_delivery", header_sent)
    put("initial_new", "delivery_new" in initial)
    put("reminder_only", reminder and "reminder_sent" in opening and not linked and not n)
    put("single_entitlement", not n and not linked and header_sent and row["opening"])
    put("single_key", not n and not linked and "renewal_fulfilled" in opening)
    put(
        "delivery_uncontested",
        header_sent
        and not linked
        and not (follow & (administrative | blocker | {"declined", "product", "issued_new"})),
    )
    put("response_to_invoice", header_sent and linked)
    put("invoice_then_invoice", header_sent and follow & {"billing_action", "free_invoice"})
    put("billing_after_renewal", sent_tail & {"billing_action", "free_invoice", "money_action"})
    put("decline_after_renewal", "declined" in sent_tail)
    put("upgrade_after_renewal", "setup" in sent_tail and "renew" not in sent_tail)
    put("trouble_after_renewal", sent_tail & blocker)
    put("new_licenses_after_renewal", sent_tail & {"issued_new", "add"})
    put(
        "license_followup",
        sent_tail and not sent_tail & (administrative | blocker | {"declined", "issued_new"}),
    )
    put("renewal_delivered", renewal_sent)
    put("new_delivered", "issued_new" in follow)
    put("recent_delivery", "deliver_renew" in end)
    put("renewal_last", renewal_sent and last("deliver_renew") >= len(seq) - 2)
    put(
        "unopposed_last",
        renewal_sent and not sent_tail & (administrative | blocker | {"declined", "issued_new"}),
    )
    put(
        "clean_renewal",
        renewal_sent and not after_init & {"billing_action", "free_invoice", "declined"},
    )
    put("first_response_invoice", first_reply & {"billing_action", "free_invoice"})
    put("asked_invoice_with_renewal", renewal and "invoice_action" in human)
    put("financial_task", after_init & {"billing_action", "collections"})
    put("billing_message", "free_invoice" in after_init)
    put("requested_payment", "collections" in human)
    put("commercial_action", sales)
    put("negotiated", "price_action" in after_init)
    put("price_pending", "price_action" in after_init and not renewal_sent)
    put("last_quote", "quote_sent" in end and not end & {"issued", "order_placed"})
    put(
        "quote_only",
        "price_action" in human
        and not human & {"order_placed", "order_renewal"}
        and not renewal_sent,
    )
    put("authorization", "order_renewal" in human)
    put(
        "renew_approved",
        "order_renewal" in human
        and not (after_init & {"billing_action", "declined", "price_action"}),
    )
    put(
        "final_authorization",
        "order_renewal" in end
        and not end & {"billing_action", "price_action", "reminder_sent", "declined"},
    )
    put("decline", "declined" in after_init)
    put(
        "later_decline",
        later_than("declined", "order_renewal") or later_than("declined", "deliver_renew"),
    )
    put("remind_accept", reminder and "order_renewal" in follow)
    put("remind_billing", reminder and follow & {"billing_action", "free_invoice"})
    put("remind_negotiation", reminder and "price_action" in follow)
    put("remind_result", reminder and renewal_sent)
    put(
        "remind_clean_result",
        reminder
        and renewal_sent
        and not (follow & {"free_invoice", "billing_action", "declined", "collections"}),
    )
    put("renewal_expiry", "expiry" in human and "agreement" in human)
    put("expired_key", "expiry" in human and human & {"key", "activation"})
    put("renewal_not_reminder", "renew" in title and not (reminder or header_sent))
    put("order", "order_placed" in all_e)
    put("ordered_renewal", "order_placed" in all_e and refresh)
    put("order_only", not n and ("order_placed" in opening or title & {"po", "order_title"}))
    put("order_not_quoted", "order_placed" in all_e and "quote" not in human)
    put("order_ack", "receipt" in human)
    put("forward_order", linked and title & {"po", "order_title"})
    put("customer_order", "po" in human and not (human & {"billing_action", "price_action"}))
    put("renewal_no_payment", refresh and "finance" not in after_init)
    put("after_paperwork", renewal_sent and "price_action" in human)
    put("extra_seats", "add" in human)
    put("another_product", "product" in human)
    put("issue_instead_of_renew", renewal and any_issue)
    put(
        "delivery_not_renewal",
        "issued" in all_e and not all_e & {"deliver_renew", "order_renewal", "delivery_title"},
    )
    put("license_after_quote", later_than("deliver_renew", "price_action"))
    put("order_after_quote", later_than("order_placed", "price_action"))
    put("invoice_after_quote", later_than("billing_action", "price_action"))
    put("renew_after_decline", later_than("deliver_renew", "declined"))

    put("trial_mention", active_trial)
    put("trial_in_title", "trial" in title)
    put("trial_only", "trial" in title and not n and not linked)
    put("trial_notice", "trial_notice" in initial)
    put("trial_agreement", "trial_offer" in all_e)
    put("access", "access" in all_e)
    put("reply_offers_trial", "access" in follow)
    put("trial_at_end", "access" in end)
    put(
        "trial_no_purchase",
        active_trial and not human & (administrative | {"interested", "po", "demo"}),
    )
    put("trial_requested", "trial_offer" in human and not (sales or any_issue))
    put("academic_trial", active_trial and "academic" in all_e)
    put("trial_expiry", active_trial and "expiry" in human)
    put(
        "trial_reminder",
        "trial_notice" in initial
        and not linked
        and not (follow & (administrative | blocker | {"demo", "issued_new", "product"})),
    )
    put("demo", "demo" in all_e)
    put("trial_demo", active_trial and "demo" in follow)
    put(
        "trial_billing",
        active_trial
        and after_init & {"free_invoice", "billing_action", "collections", "money_action"},
    )
    put("trial_quote", active_trial and follow & {"quote", "price_action"})
    put("trial_purchase", active_trial and follow & {"po", "issued_new", "interested"})
    put(
        "trial_converted",
        trial_tail
        & {"free_invoice", "issued_new", "money_action", "price_action", "po", "quote_sent"},
    )
    put("trial_after_quote", later_than("access", "price_action"))
    put("trial_late_issue", trial_tail & blocker)
    put(
        "trial_secondary",
        "trial" in initial
        and "trial" not in follow
        and follow & (administrative | {"demo", "product", "interested", "fault"}),
    )
    put(
        "trial_primary",
        "trial" in initial and not follow & (administrative | {"issued_new", "interested", "demo"}),
    )
    put("trial_account", active_trial and "account" in all_e)
    put("trial_automation", active_trial and "auto" in all_e)

    put("has_technical_error", actual_issue)
    put("activation_error", "activation_bad" in all_e)
    put("subject_error", "activation_bad" in title)
    put("key_error", "key" in human and actual_issue)
    put("reported_issue", "reported_error" in human)
    put("direct_issue", "direct_error" in human)
    put("personal_issue", "personal_error" in human)
    put("network", "connection" in human)
    put("title_key_or_activation", title & {"activation", "key"})
    put("late_issue", follow & {"reported_error", "direct_error", "shown_error"})
    put("error_screen", "shown_error" in human)
    put("error_on_key", any({"fault", "key"} <= h and h & {"attempt", "screen"} for h in nonauto))
    put("server_error", "connection" in all_e and actual_issue)
    put("direct_technical", actual_issue and not (any_move or "account" in human))
    put("last_fault", end & {"personal_error", "reported_error", "shown_error", "direct_error"})
    put("offline", "offline" in all_e)
    put("asking_for_file", "offline" in all_e and not actual_issue)
    put("issue_after_order", message_tail & {"reported_error", "trouble", "limit", "shown_error"})
    put("order_after_issue", later_than("issued", "trouble"))
    put("error_after_auto_mail", actual_issue and (header_sent or "delivery_new" in initial))
    put(
        "late_new_key_error",
        "add" in all_e
        and message_tail & {"key", "activation"}
        and message_tail & {"screen", "trouble", "fault"},
    )
    put("technical_thread", "product" in human and not ("key" in human and actual_issue))
    put("activation_in_context", "activation" in human and "key" in human)
    put("activation_on_new_key", actual_issue and "latest" in human and "key" in human)
    put("transfer_required", "transfer" in human)
    put("reset_in_title", "reset" in title)
    put("reset_mentioned", "reset" in human)
    put("agent_reset", "reset_done" in human)
    put("request_reset", "reset_ask" in human)
    put("move_licensing", "transfer" in human and "agreement" in human)
    put("move_reset", "move" in human and "reset" in human)
    put("reset_credentials", "unbind" in human)
    put("reset_not_error", any_move and not actual_issue)
    put("technical_move", any_move and actual_issue)
    put("device_change", "move" in human and "computer" in human)
    put("device_registration", "limit" in human and "computer" in human)
    put("activation_limit", "limit" in human)
    put("account_reset", "account" in human and "reset" in human)
    put("activation_after_reset", later_than("trouble", "reset_done"))
    put("requested_reset_later", later_than("reset_ask", "trouble"))
    put("repeated_fault", sum(bool(t & {"trouble", "screen", "connection"}) for t in nonauto) >= 2)
    put("transfer_after_renewal", sent_tail & {"transfer", "reset_ask", "reset_done"})
    put("setup", "setup" in human)
    put("auto", "auto" in all_e)
    return y


def encode(rows):
    try:
        result = [actions(row) for row in rows]
        names = sorted(result[0])
        assert all(set(q) == set(names) for q in result)
        return names, np.array([[q[k] for k in names] for q in result], dtype="u1")
    finally:
        parse.cache_clear()
