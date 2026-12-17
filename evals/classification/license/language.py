import re
import unicodedata

import numpy as np

WORDS = {
    "credential": (
        r"licen[cs][ei]|licen[cs]ing|serial|product key|activation (?:key|code)|"
        r"entitlement|序列号|授权|许可"
    ),
    "activate": r"\bactivat|\bregist|validat|激活|注册",
    "fail": (
        r"unable|cannot|can.t\b|could not|won.t|doesn.t|not (?:work|accept|recogni|"
        r"valid|activat)|invalid|already (?:in use|used|activat)|exceed|maximum|too "
        r"many|error|fail|limit reached|无法|失败|无效|报错|错误|上限"
    ),
    "fix": r"troubleshoot|resolv|fix(?:ed)?|diagnos|problem|issue|help|assist|解决|故障",
    "release": (
        r"\breset|de-?activat|\breleas|unbind|unassign|unlink|deregister|unregister|"
        r"free up|unlock|重置|释放|解绑|注销"
    ),
    "move": (
        r"\btransfer|migrat|replac|reinstall|re-install|reformat|another (?:pc|machine|"
        r"computer|user)|new (?:pc|laptop|machine|computer)|old (?:pc|computer|device)|"
        r"crash|更换|换机|迁移|重装|新电脑|旧电脑|转移"
    ),
    "device": r"device|workstation|computer|laptop|desktop|machine|\bseat|binding|设备|电脑|席位",
    "evaluation": (
        r"\btrial|\bevaluat|free (?:version|access|period|key)|try (?:out|your|the "
        r"software)|试用|评估版"
    ),
    "commercial": r"\bpurchas|\border|\bpaid\b|payment|\bbuy\b|sales order|采购|付款|购买|订购",
    "extend": r"\brenew|\bextend|\bextension|续约|续费|续期|续订|延期|延长",
    "term": r"subscriptions?|\bannual|\bterm\b|maintenance|years?|expir|订阅|期限|年度|到期|维护期",
    "invoice": r"\binvoice|pro.?forma|billing|发票|开票|账单",
    "quote": r"\bquot(?:e|ation)|\bpricing|\bprice|estimated? cost|budget|报价|价格|预算",
    "attachment": r"attach|enclos|附件|附上",
    "require": (
        r"would (?:like|appreciate)|need|please|request|how (?:can|do)|could (?:you|"
        r"we)|can you|kindly|想要|希望|请|申请|能否"
    ),
    "delivered": (
        r"deliver|\bissu(?:e|ed|ing)|\bgrant|processed|provision|\benabl|provid|"
        r"\binclud|\bbelow|\bhere is|\bhere are|attached|发放|已发|开通|如下"
    ),
    "finished_payment": (
        r"(?:payment|funds?) (?:has been |was |is )?(?:receiv|complet|process|sent|"
        r"made|confirm)|(?:receiv|confirm).{0,28}(?:payment|remittance)|(?:already|"
        r"have|has|we) paid|thank.{0,24}(?:your |the )?(?:purchase|order|payment)|"
        r"(?:已|完成|确认|收到).{0,5}(?:付款|支付|到账)"
    ),
    "business_order": (
        r"purchase order|order confirmation|order number|order (?:has been|was) "
        r"(?:placed|processed)|upon receipt|order form|采购单|订单号"
    ),
    "account": r"\baccount|password|sign.?in|login|帐号|账号|密码|登录",
    "instruction": (
        r"instructions?|follow (?:these|the) steps|installation guide|how to activate|"
        r"activation steps|to activate|激活步骤|使用说明|安装指南"
    ),
    "key_field": r"serial (?:number|no\.?|key)|licen[cs]e key|product key|序列号|许可密钥",
    "other_support": (
        r"\bbug|feature request|\bcrash|\bpdf\b|formatting|conversion|convert|export|"
        r"import|chart|diagram|插件|转换|导出|功能"
    ),
    "broadcast": (
        r"\bwebinar|newsletter|unsubscribe|speaker|\bconference|join us|\bpromotion|"
        r"研讨会|退订"
    ),
    "sales_query": (
        r"how much|(?:could|can) you quote|(?:request|send|provide|need).{0,"
        r"20}(?:quot(?:ation|e)|invoice)|请.{0,5}(?:报价|开票)"
    ),
    "free_for": (
        r"free of charge|free trial|trial period|\d+[ -]day|evaluation period|评估期|"
        r"试用期"
    ),
}


PAIRS = [
    ("activate", "fail"),
    ("credential", "fail"),
    ("key_field", "fail"),
    ("activate", "instruction"),
    ("release", "credential"),
    ("release", "device"),
    ("release", "require"),
    ("release", "delivered"),
    ("move", "credential"),
    ("move", "device"),
    ("move", "fail"),
    ("move", "activate"),
    ("evaluation", "key_field"),
    ("evaluation", "require"),
    ("evaluation", "delivered"),
    ("evaluation", "extend"),
    ("evaluation", "term"),
    ("evaluation", "instruction"),
    ("extend", "credential"),
    ("extend", "require"),
    ("extend", "term"),
    ("extend", "invoice"),
    ("commercial", "credential"),
    ("commercial", "require"),
    ("commercial", "delivered"),
    ("finished_payment", "credential"),
    ("finished_payment", "key_field"),
    ("term", "key_field"),
    ("invoice", "attachment"),
    ("quote", "attachment"),
    ("delivered", "key_field"),
    ("commercial", "invoice"),
    ("quote", "sales_query"),
    ("fail", "other_support"),
    ("commercial", "key_field"),
    ("account", "release"),
    ("term", "quote"),
]


PAIR_COL = [(list(WORDS).index(a), list(WORDS).index(b)) for a, b in PAIRS]
_PHRASES = {
    "offline": r"\boffline\b|离线",
    "screen": r"screen ?shot|screen ?capture|error message|截图|报错信息",
    "serial": r"serial|product key|licen[sc]e key|序列号",
    "invalid": r"invalid|not (?:a )?valid|unrecogni|reject|无效",
    "worked": r"\bworked|working now|resolved|fixed|issue.+solved|正常了|已解决",
    "downtime": r"\bserver\b|firewall|proxy|internet|network|connect|outage|服务器|网络",
    "newer": r"latest|version|upgrade|update|更新|升级|版本",
    "limit": (
        r"already (?:in use|activated)|maximum|activation limit|activated once|exceed|"
        r"超出|上限"
    ),
    "install": r"install|download|安装|下载",
    "current": r"current|existing|currently|previous|existing|现有|当前",
    "extend_done": r"\brenewed|extended|renewing|renewal (?:of|for)|已续|已延",
    "payment": r"billing|payment|paid|remitt|bank|付款|支付|打款",
    "purchase": r"purchase|\bbuy|purchasing|采购|购买",
    "approval": (
        r"purchase order|approved|approval|go ahead|proceed|confirmed|please renew|"
        r"请续|继续续|批准"
    ),
    "quote_send": r"find attached|see attached|enclosed|attached (?:the|is)|hereby|请查收",
    "request": (
        r"we would like|could you|may i|can we|please (?:provide|send)|would like to|"
        r"kindly|please help|请求"
    ),
    "problem": (
        r"not work|unable to|cannot|can.t |error|not able|fail|issue with|problem with|"
        r"无法|不行|不能"
    ),
    "reset_done": r"\breset\b|re-?set (?:the|your)|deactivat|重置|解除绑定",
    "help": r"troubleshoot|error code|assist|investigat|resolve|help us|帮忙|协助|解决",
    "trial_done": r"free trial|trial licen|trial key|trial period|试用",
    "new": r"additional|new (?:licen|key|serial)|新增|新购|新授权",
    "inactive": r"expired|no longer active|deactivate|terminated|到期|失效",
    "activate_problem": (
        r"(?:activat|serial|license).{0,45}(?:fail|error|invalid|issue|problem)|"
        r"(?:cannot|unable|error|issue|fail|invalid).{0,45}(?:activat|serial|license)|"
        r"激活.{0,8}(?:失败|问题)"
    ),
}
PATS = [re.compile(v, re.I) for v in (*WORDS.values(), *_PHRASES.values())]


def vector(text):
    t = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    f = np.array([int(bool(p.search(t))) for p in PATS], np.float32)
    comb = [f[k] * f[right] for k, right in PAIR_COL]
    return np.r_[f, comb, min(1, np.log1p(len(t)) / 8)].astype("f")


def indicators(rows):
    a = []
    b = []
    c = []
    last = []
    cache = {}

    def feat(txt):
        if txt not in cache:
            cache[txt] = vector(txt)
        return cache[txt]

    for row in rows:
        a.append(feat(row["subject"]))
        b.append(feat(row["opening"]))
        c.append(feat("\n".join(row["replies"])))
        last.append(feat(row["replies"][-1] if row["replies"] else ""))
    return dict(title=np.array(a), opening=np.array(b), replies=np.array(c), last=np.array(last))
