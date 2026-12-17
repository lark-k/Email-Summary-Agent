"""Single-customer-message event stream. Recipient metadata consists of booleans only."""

import re

from .text import messages, tidy
from .transaction import summarize

LEX = {
    "q": r"\bquot(?:e|es|ation|ations|ing|ed)\b|\bestimate\b|proposal\b|报价",
    "qreq": (
        r"(?:need|like|can|could|request|please|provide|send|get|looking|require|share|"
        r"appreciate|interested).{0,65}(?:quot(?:e|ation)|proposal|estimate)|(?:quote|"
        r"quotation) (?:request|for|on)|rfq\b"
    ),
    "qsend": (
        r"(?:enclos|attached|find|here is|here.s|updated|send|sending|below).{0,"
        r"60}(?:quotation|quote)\b|(?:quot\w*).{0,50}(?:attached|enclosed|valid until|"
        r"good for)"
    ),
    "price": (
        r"\bcosts?\b|\bpric(?:e|es|ing)\b|discount\b|annual fee|per (?:seat|license|"
        r"user|device|year)|how much|budget|费用"
    ),
    "qty": (
        r"\b(?:num|one|two|three|four|five|multiple|number of|several|more|additional|"
        r"single)\s+(?:\w+\s+){0,3}(?:users?|seats?|licen[cs]es?|devices?|copies|"
        r"machines?)\b"
    ),
    "demo": r"\b(?:demos?|demonstrat\w*|walk.?through|presentation|showcase)\b|演示",
    "dreq": (
        r"(?:arrange|schedule|set up|interested|attend|want|like|provide|offer|conduct|"
        r"give|request|book|organize|show|looking).{0,55}(?:demo\b|demonstrat|"
        r"walk.?through|presentation)"
    ),
    "dsend": (
        r"(?:scheduled|confirmed|completed|attending|joining|participating|yesterday.s|"
        r"today.s|thank.{0,55})(?:.{0,52})(?:demo\b|demonstrat\w*)|(?:demo\b|"
        r"demonstration).{0,40}(?:scheduled|recording|completed|confirmed|presentation|"
        r"session|meeting|link)"
    ),
    "dnegative": (
        r"(?:no longer|not|declin|cancel|don.t need|without).{0,36}(?:demo\b|meeting|"
        r"call)|(?:demo\b|meeting).{0,36}(?:cancel|postpone|not required)"
    ),
    "meeting": (
        r"\bmeeting|\bzoom|teams (?:call|link|invite)|calendar|invite\b|invitation|"
        r"schedule|screen.?share|time slot|availability|available (?:at|on|for|time)|"
        r"\bcall\b|session\b|convenient time"
    ),
    "schedule": (
        r"\b(?:monday|tuesday|wednesday|thursday|friday|est|edt|pst|pdt|eastern|"
        r"central time|ist|gmt|cet|utc)\b|\bnum ?(?:am|pm)\b|proposed time|invitation|"
        r"meeting (?:invite|link)|time ?zone"
    ),
    "confirmed": (
        r"(?:send|shared|sent|forward|receive|accept).{0,45}(?:invite|invitation|"
        r"meeting link)|(?:works for|looking forward to (?:our|the) (?:call|meeting|"
        r"demo)|thank you for (?:joining|meeting|attending|your time))"
    ),
    "if": r"invoic\w*|pro.?forma|tax receipt|billing|发票",
    "ipay": (
        r"\bpaid\b|\bpayment|wire transfer|credit card|bank|receipt|tax id|remit|past "
        r"due|overdue"
    ),
    "isend": (
        r"(?:find|attache|enclo|here is|issue|sending|forward).{0,50}invoice|"
        r"invoice.{0,50}(?:enclo|attach|due|paid)|payment received|past due"
    ),
    "order": (
        r"\bp(?:urchase)?\.?\s*o(?:rder)?\b|purchase order|procure|order form|placed "
        r"(?:an|the) order|order number"
    ),
    "buy": r"\bpurchas\w*|\border\b|buy\b|acqui\w*|considering|evaluating|interested in",
    "renew": r"renew|exten(?:d|sion)|another year|next term|next year|current term|expire|续期",
    "refuse": (
        r"(?:no longer|not|declin|stop|cancel|discontinu|don.t).{0,50}(?:renew|extend|"
        r"need|continue|use |using|licen)|no need|no plan|not interested"
    ),
    "remind": r"renewal reminder|cease to|renewal agreement|past due",
    "new": r"\bnew\b|additio\w* (?:seat|user|licen)|first time|for the first|initial purchase",
    "trial": r"trial|evaluat\w* licen|temporary (?:key|access)|试用",
    "policy": (
        r"agreement|licensing|contract|sign(?:ed|ing)? (?:the|our)|compliance|security|"
        r"terms|vendor|questionnaire|end.user|data protection|policy"
    ),
    "pre": (
        r"inquir|interested|learning|pricing|information|learn more|details|"
        r"functionality|features?|requirements?|capabilit|compatib|differen|whether|"
        r"would like to know|understand"
    ),
    "ask": r"\?|kindly|can you|could|please|request|wonder|would like|how|why|what|where",
    "function": (
        r"reading|viewing|publish|submit|submission|format|validation|database|compare|"
        r"reviewing|opening|view |supported|configuration"
    ),
    "tech": (
        r"error|issue|trouble|unable|cannot|can.t|problem|does not|doesn.t|not work|"
        r"bug\b|failed|failur|crash|stuck|missing|denied"
    ),
    "action": (
        r"reproduc|screen.?shot|log file|debug|investigat|fix\b|resolv|troubleshoot|"
        r"patch|workaround|remote session|teamviewer|steps to"
    ),
    "delivery": (
        r"thank.{0,40}(?:choosing|purchas|order|payment|renewing)|new key|licen[cs]e "
        r"(?:file|key)|activation code|activation key|software download|administrator "
        r"privileges|administrative privileges"
    ),
    "install": r"installed|installation|install\b|download|upgrade|version|set.up|update",
    "desktop": r"desktop|windows|laptop|computer|macos\b|workstation",
    "ent": r"enterprise|phoenix|citrix|server|admin|administ|apps support|on.prem|network|portal",
    "account": r"log.?in|sign.?in|password|account|credential|access|user name",
    "product": r"rosetta|ectd|phoenix|viewer",
    "key": r"licen[cs]|subscription|product key|seats?",
    "promo": (
        r"unsubscribe|newsletter|webinar|join us|mailing list|looking to connect|adver|"
        r"marketing|sponsor|register now|opt out|view in (?:browser|web)"
    ),
    "auto": (
        r"do not reply|no.reply|out of office|auto.?reply|automatic reply|undeliver|"
        r"delivery status|no longer (?:employed|with)"
    ),
    "attach": r"attach|enclosed|please find",
    "form": r"first name|email address|company name|your name|phone number|contact form|last name",
    "follow": r"follow.?up|thank|confirm|appreciate",
}


REG = {k: re.compile(v) for k, v in LEX.items()}


def tags(t):
    return {k for k, r in REG.items() if r.search(t)}


CONCEPTS = {
    "rate": (
        r"\b(?:usd|eur|gbp|cad)\b|[$€£]\s*(?:num|\d)|(?:annual|license|yearly|per "
        r"user) (?:\w+ ){0,2}(?:cost|fee|rate|price)|per (?:user|device|seat|year|"
        r"license)|price list|discount"
    ),
    "term": (
        r"one.year|multi.year|\b(?:num|one|two|three|a)\s+(?:year|month)s?|per year|"
        r"annual subscription|valid (?:until|for)"
    ),
    "moneyask": (
        r"(?:(?:can|could|kindly|please|like to|need|know|what|send|share|get|learn|"
        r"looking for|advise|provide|tell|interested|wondering|want|request).{0,"
        r"80}\b(?:pricing|prices?|fees?|costs?|budget|discount))|how much|how "
        r"(?:expensive|costly)|pricing (?:options|details)"
    ),
    "bid": r"\b(?:rfq|quot(?:e|ation)s?)\b",
    "askbid": (
        r"(?:request|need|looking for|send|provide|share|can|could|please|appreciate|"
        r"receive|possible|obtain|get|like|give|require|want|submit|interested|"
        r"kindly).{0,83}\b(?:quote|quotation|proposal|estimate)s?\b|\b(?:rfq|quotation "
        r"request|quote request|quotation for|quote for)\b"
    ),
    "offerbid": (
        r"(?:(?:attached|attach|enclosed|enclosing|here is|please see|please find|as "
        r"follows|provide you with|prepared|sending).{0,74}(?:quot(?:e|ation)|"
        r"proposal)|(?:quote|quotation|proposal).{0,45}(?:attached|enclosed|valid "
        r"until|valid for|find attached))"
    ),
    "conditional": (
        r"(?:if|should|in case|please let us know|let us know if).{0,74}(?:quotation|"
        r"quote|demo\b|demonstration)|(?:can|happy to|glad to|will) (?:also )?(?:offer|"
        r"arrange|provide|send|prepare).{0,28}(?:quote|quotation|demo|demonstration)"
    ),
    "volume": (
        r"\b(?:num|one|two|three|multiple|several|additional|single)\s+(?:\w+[ -]+){0,"
        r"4}(?:users?|seats?|licen[cs]es?|devices?|copies|machines?)\b|"
        r"licen[sc]es?\s+for\s+(?:num|one|two|three)|\b(?:number of|how "
        r"many)\s+(?:\w+\s+){0,3}(?:users?|devices?|licen[sc]es?|seats?)"
    ),
    "orders": (
        r"\bpurchase order\b|\b(?:po|p\.o\.)\s*(?:#|number|no\.|num|attached|for)|"
        r"\border (?:number|confirmation|form)|\b(?:order|po)\s*#"
    ),
    "buying": (
        r"(?:would like|like|interested|need|want|looking|trying|plan|possible|how|"
        r"details|intend|wish|require|can|could).{0,42}(?:purchas|buy|order\b|"
        r"licen[sc]es?\b|procure)|(?:please|kindly) (?:proceed|issue|go ahead)"
    ),
    "ext": (
        r"renew|(?:existing|current|expire\w*|expiring) (?:\w+ ){0,2}(?:licen[sc]e|"
        r"subscription)|extend (?:the |our )?(?:licen[sc]e|subscription)|another year|"
        r"expiration date"
    ),
    "reminder": (
        r"renewal reminder|past due|has expired|will expire|not been renewed|renew.{0,"
        r"43}before|time to renew"
    ),
    "issued": (
        r"(?:please find|attached|here is|enclosed|sending|issued|issue).{0,"
        r"52}\binvoice|\binvoice.{0,35}(?:attached|enclosed|sent|number|due|#)|please "
        r"(?:remit|pay)|payment (?:received|is due)|past due"
    ),
    "settled": (
        r"\b(?:paid|remitted|payment made|processed the payment|completed the payment|"
        r"wire transfer|funds transferred|proof of payment|credit card details)\b"
    ),
    "ship": (
        r"thank.{0,42}(?:purchase|order|choosing|renewing)|license (?:key|details|"
        r"information)|activation key|license key number|instructions.{0,15}install"
    ),
    "receiptreq": (
        r"(?:send|need|require|provide|issue|request|could|can|share|correct|copy|"
        r"receive|reissue).{0,45}invoice|invoice (?:copy|request|details|address)"
    ),
    "show": r"\bdemos?\b|\bdemonstration\w*|\bwalk.?through\b|演示",
    "book": (
        r"(?:can|could|may|please|kindly|would|wish|need|like|arrange|schedule|join|"
        r"participate|offer|book|request|provide|looking for|appreciate|interested|set "
        r"up|organize|plan|get|want|possible|conduct|have|attend|give|availability|"
        r"show).{0,90}(?:\bdemo\b|demonstrat|walk.?through)|(?:demo\b|"
        r"demonstration).{0,45}(?:request|schedul|session|meeting|possible|next week|"
        r"available|please)"
    ),
    "offer": (
        r"(?:if|should|please let us know|feel free|you would like|in case).{0,"
        r"65}(?:demo\b|demonstration)|(?:can|happy to|would be glad to|can also|glad "
        r"to) (?:offer|provide|arrange|schedule|give|do|set up).{0,45}(?:demo\b|"
        r"demonstration)"
    ),
    "invited": (
        r"(?:sent|shared|received|accepted|forwarded).{0,42}(?:calendar|invite|"
        r"invitation|meeting link)|meeting (?:link|invite|id)|join (?:the |this |our "
        r")?(?:meeting|call|teams meeting)|invitation (?:sent|to)|(?:teams|zoom) "
        r"meeting|passcode|invite sent|calendar invitation"
    ),
    "attend": (
        r"\b(?:available|availability|free|convenient|works for|good for|time|tomorrow|"
        r"next week|schedule).{0,45}(?:monday|tuesday|wednesday|thursday|friday|"
        r"tomorrow|next week|next day|at num|num ?(?:am|pm)|(?:est|pst|edt|gmt|ist|"
        r"et)\b)|works for (?:me|us)|(?:availability|available|schedule).{0,"
        r"40}(?:meeting|demo|call)|(?:book|schedule|arrange|join|set up).{0,36}(?:call|"
        r"meeting)"
    ),
    "met": (
        r"thank.{0,64}(?:meeting|taking the time|joining|attending|demonstrating|for "
        r"(?:your time|the demo|the demonstration))|(?:after|during|following|as "
        r"discussed in|yesterday.s).{0,35}(?:demo|call|meeting)|as (?:discussed|"
        r"promised)"
    ),
    "decline": (
        r"(?:not|no longer|declin|don.t|cancel|without|not going).{0,62}(?:renew|"
        r"interested|purchas|need|extend|proceed|continu|licen[cs]e|budget)|discontinu|"
        r"no (?:plan|need|budget|requirement)"
    ),
    "explain": (
        r"(?:can|could|tell|question|know|ask|whether|confirm|explain|clarify|possible|"
        r"how|what|understand|help|information|inquire|wonder).{0,95}(?:us(?:er|e)|"
        r"open|support|work|feature|version|access|compatib|allow|view|install|licens|"
        r"policy|update|download|requirement|capabilit)|\b(?:difference|capabilities|"
        r"functionality|question|enquiry|inquiry|inquiries|clarification|compatible|"
        r"compatibility|requirement|requirements)\b"
    ),
    "askinfo": (
        r"looking for|could you (?:confirm|clarify)|would like to know|want to know|"
        r"interested in|question about|any information|product information|please "
        r"(?:advise|confirm|clarify)|more information|know (?:if|whether)|details "
        r"about|\b(?:enquiry|inquiry|inquiries)\b"
    ),
    "fault": (
        r"can(?:not|.t) (?:open|see|start|log|access|install|view|load|activate|submit|"
        r"find|run|download|upload|use)|not (?:working|able|show|open|responding|load|"
        r"available|able to)|unable to|(?:encounter|getting|having|experienced|"
        r"reported|facing).{0,45}(?:error|issue|problem|trouble)|crash|exception|bug\b|"
        r"fail(?:s|ed|ure)\b|(?:invalid|error) (?:code|message|when)|stuck|access "
        r"denied|no longer works"
    ),
    "repro": (
        r"\b(?:logs?|screenshot|debug|patch|workaround|troubleshooting|investigate|"
        r"reproduce|resolved|resolution|fixed|hotfix|root cause|ticket|defect|"
        r"reinstall|re-install|restart|steps to)\b|screen shot|teamviewer|screen shar|"
        r"remote (?:access|session|support)"
    ),
    "infra": (
        r"\b(?:citrix|vpn|sso|database|sql|deployment|admin|administration|windows "
        r"server|network|firewall|iis|api|azure|configuration|migrat\w+|administrator|"
        r"admin portal|saas|implementation|directory|maintenance|security patch|"
        r"on.premise\w*)\b"
    ),
    "docissue": (
        r"\b(?:xml|backbone|validation|sequence|corrupt|hyperlink|pdfs?|log files?|"
        r"m[1-5]|folder|leaf|index.xml)\b"
    ),
    "notebook": r"\b(?:laptop|pc|workstation|macbook|macos|windows|desktop|computer)\b",
    "service": (
        r"\b(?:technical issue|technical assistance|need help|require support|"
        r"assistance required|help needed|problem with|issue with|troubleshooting|"
        r"service request|customer support)\b"
    ),
    "vendor": (
        r"security (?:questionnaire|assessment|review|policy)|risk assessment|vendor|"
        r"nda\b|data privacy|privacy policy|supplier|compliance|agreement|eula|terms "
        r"of use|contract"
    ),
    "requestform": (
        r"contact us|contact form|first name|last name|your name|message:|enquiry:|"
        r"company:|how can we help|email address:"
    ),
    "newsletter": (
        r"unsubscribe|click here to|opt out|register (?:for|now)|join us|sponsor|"
        r"expo\b|conference|webinar|mailing list|advertis|special offer|invited to|"
        r"promotional"
    ),
}


CONCEPT_RX = {k: re.compile(v) for k, v in CONCEPTS.items()}


def find(t):
    return {k for k, rx in CONCEPT_RX.items() if rx.search(t)}


PAT = {
    "newqty": (
        r"\b(?:one|two|three|four|five|num|several|multiple|individual|additional|"
        r"single|more|extra|another|new)\s*(?:x\s*)?(?:[\w-]+\s+){0,4}(?:licen[cs]es?|"
        r"devices?|users?|seats?|subscriptions?|copies)\b|(?:licenses?|users?|"
        r"seats?)\s+(?:required|needed|for|:|=|-)\s*(?:num|one|two|three)\b"
    ),
    "intentbuy": (
        r"(?:want|require|would like|looking|wish|plan|interested in|hoping|we need|i "
        r"need|procure).{0,58}(?:purchas|buy|acquir|order|additional|new licen[cs]|"
        r"licen[sc]es?\b)|how.{0,28}(?:pay|purchase|order)\b"
    ),
    "neworder": (
        r"(?:new|attached|find|issuing|placed).{0,40}purchase order|purchase order.{0,"
        r"32}(?:new|attached|number|#)|please.*\bpo\b"
    ),
    "askrate": (
        r"(?:how much|what.{0,30}(?:cost|price|rate|fee)|(?:could|can|please|kindly|"
        r"share|send|request|tell|appreciate|provide|looking for|would like).{0,"
        r"68}\b(?:fees?|prices?|costs?|pricing|price list|rates?|charges?)\b)"
    ),
    "obtain": (
        r"(?:need|please|send|help|appreciate|asking|like|request|obtain|possible|give|"
        r"quote us|provide|looking for|get|require|wish).{0,65}(?:quote\b|quotation|"
        r"estimate\b|proposal\b|pricing for)|request for (?:a )?quote|rfq\b|quot(?:e|"
        r"ation) request|(?:quote|quotation)\s+for"
    ),
    "quantify": (
        r"(?:need|let us know|share|confirm|tell us|send|advise|require|information|"
        r"provide).{0,65}(?:how many|number of|quote|quotation|license cost|cost|"
        r"price)|(?:number of|how many|information|details).{0,70}(?:quote|quotation|"
        r"offer|cost|pricing)|(?:provide|determine|share).{0,38}(?:cost|quote|"
        r"price).{0,38}(?:need|require)"
    ),
    "activeq": (
        r"\b(?:quote|quotation).{0,60}(?:updated|revis|sent|attached|below|as "
        r"requested)|(?:enclos|attached|revis|please see|here is|find|sending|"
        r"including).{0,55}(?:quotation|quote)|(?:offer|provide|send).{0,"
        r"52}(?:quotation|quote)\b"
    ),
    "defq": (
        r"(?:please (?:find|see)|find attached|please review|as requested|attach(?:ed|"
        r"ing)|enclos|here is|below is).{0,63}\b(?:quotation|quote)\b|(?:quotation|"
        r"quote).{0,40}(?:is attached|valid until|valid for|enclosed|attached)"
    ),
    "money": (
        r"(?:usd|us\$|\$|eur|cad|gbp|€|£)\s*(?:num|\d)|\bnum\s*(?:usd|eur|gbp|dollars)|"
        r"annual license (?:cost|fee)|per (?:device|licen[sc]e|user|seat)\b"
    ),
    "wantdemo": (
        r"(?:can|could|please|like|schedule|interested|attend|want|possible|"
        r"participate|looking|join|need|require|available|arrange|give|organize|offer|"
        r"set up|request|appreciate|prefer|convenient|time).{0,72}\b(?:demo\b|"
        r"demonstrat|walk.?through)|(?:\bdemo\b|demonstration).{0,42}(?:please|"
        r"schedule|set up|meeting|interested|available|tomorrow|time|possible|arrange|"
        r"request|session)"
    ),
    "declinedemo": (
        r"(?:no\b|not|declin|cancel|don.t|won.t|without|unable to|unnecessary).{0,"
        r"45}(?:demo\b|demonstration)|(?:demo|demonstration).{0,32}(?:cancel|not\b|"
        r"unnecessary|no longer)"
    ),
    "discuss": (
        r"(?:can|please|arrange|have|schedule|organize|set up|attend|join|let.s|could|"
        r"want|request|invitation).{0,48}(?:meeting|call|session|discussion|teams)|"
        r"(?:meeting|call|session|calendar).{0,45}(?:availability|schedule|time|invite|"
        r"request|possible)"
    ),
    "positive": (
        r"(?:we|i|team).{0,20}(?:available|free|join|confirm|accept)|(?:works|good|"
        r"convenient) for (?:me|us)|looking forward to (?:the|our|meeting|speaking)|"
        r"scheduled (?:for|at)|(?:join|meeting) (?:link|invite|id|now)|(?:sent|"
        r"received|accepted).{0,30}(?:invite|invitation)"
    ),
    "rateinfo": (
        r"(?:cost|price|license model|annual).{0,32}(?:desktop|annual|licen[cs]e|user|"
        r"device)|(?:cost|pricing|price|fee) (?:is|will be)|(?:discount|purchase) "
        r"(?:for|of|a|the) (?:num|multiple)"
    ),
    "usage": (
        r"how (?:do|to|can|does|will)|can (?:i|we|you|the|this|it).{0,42}(?:use|"
        r"install|support|allow|open|share|view|access|tell)|does (?:the|your|it|this)|"
        r"confirm (?:whether|if|that)|possible to|is there|whether|difference between|"
        r"requirement|clarif|questions?\b"
    ),
    "upkeep": (
        r"\brenew(?:al|ed|ing|s)?\b|renewals|extending (?:the )?license|current "
        r"subscription|existing licen[cs]es?|current licen[cs]es?|previously purchased|"
        r"expiration date"
    ),
    "renewask": (
        r"(?:for (?:the )?renewal|renew (?:the|our|my|licen[cs])|(?:renewal|updated) "
        r"(?:quote|quotation)|license renewal|already have|currently have|purchased "
        r"last|last year|previously purchased|current subscription|existing licen[cs]e)"
    ),
    "nothanks": (
        r"no longer|not (?:currently )?(?:interested|ready|needed|planning|going|"
        r"purchasing|using|necessary|renewing)|do not (?:need|wish|want|require)|no "
        r"(?:need|plan|longer|budget|intention|interest|requirement)|decided (?:to "
        r"stop|not to)|cancel(?:ling)? (?:our|my|the)|discontinu|uninstall|won.t (?:be|"
        r"need|renew)"
    ),
    "personal": (
        r"license (?:numbers?|keys?|holder)|whose (?:name|email)|installed (?:under|"
        r"on)|which (?:version|license|user)|list of (?:all|users|licenses)|change "
        r"(?:in|the|of).{0,28}(?:email|contact|name|address)|contact information|"
        r"contact person"
    ),
    "device": (
        r"workstation|macbook|laptop|\bpc\b|machine|computer|device|installed|"
        r"uninstall|reinstall|administrative privileges"
    ),
    "actualissue": (
        r"not (?:able to|working|opening|loading|responding)|cannot (?:open|access|"
        r"find|view|see|download|use|install|run|log)|can.t (?:open|access|find|view|"
        r"see|use|download|install)|\b(?:failed|fails|crash|crashes|bug)\b|unable to "
        r"(?:open|access|view|install|see|connect|use|log|read|start|activate|run|"
        r"load)|encounter|gets? (?:a|the|an) error|error messages?|this issue|issue "
        r"(?:with|when|in)|trouble (?:opening|installing|using)|working (?:now|fine)"
    ),
    "answerissue": (
        r"issue (?:has|is|was|can|with)|troubleshoot|reproduce|resolved|patch\b|"
        r"screen.?shot|please try|error message|log file|investigat|remote session|"
        r"resolve the|reporting|workaround|new build|technical team|unable to "
        r"reproduce|fixed (?:the|this)|screen shar"
    ),
    "paymentstep": (
        r"(?:purchase|payment|credit card|key|invoice|order|license details).{0,"
        r"36}(?:received|processed|issued|has been|already|sent to|sent via|sent by|"
        r"attached)|payment (?:instructions|link|options)|your (?:order|purchase|"
        r"payment|renewal)\b"
    ),
    "invoicefile": (
        r"(?:(?:please find|please see|attache|enclos|sending|here is).{0,42}\binvoice|"
        r"\binvoice.{0,48}(?:attached|due|overdue|enclosed|sent to|sent by))"
    ),
    "contractq": (
        r"questionnaire|security (?:assessment|policy|review)|vendor (?:form|setup|"
        r"registration)|legal|privacy policy|agreement|eula|terms (?:of|and)|data "
        r"processing|compliance|signed (?:agreement|document)"
    ),
    "questiontitle": (
        r"information|support period|question|inquiry|enquiry|clarif|details|guidance|"
        r"requirement|how to|whether|\?"
    ),
}


ACTION_RX = {k: re.compile(p) for k, p in PAT.items()}


def newtags(t):
    return {k for k, r in ACTION_RX.items() if r.search(t)}


REGEX = {
    "release": (
        r"\b(?:version|versions|release|upgrade|updates?|upgrading|maintenance|support "
        r"period|support life|end.of.life|new features|compatibility)\b"
    ),
    "expiry": (
        r"\b(?:expir\w*|dates?|valid\w*|validity|active|currently|current|existing|"
        r"remaining|continue|continuing|still|same|already|registered|available)\b"
    ),
    "policyq": (
        r"(?:how (?:long|many|much|does|can|large|big)|which (?:version|licen)|(?:can|"
        r"could) you (?:please )?(?:provide (?:details|a list|information)|let (?:us|"
        r"me) know|advise|clarify|explain|confirm)|would like to (?:know|ask|confirm)|"
        r"want to know|please (?:advise|confirm|clarify|explain)|(?:question|inquiry) "
        r"(?:about|regarding|on)|(?:do (?:i|we)|will (?:i|we)|would (?:i|we)) (?:have "
        r"to|need to)|is (?:there|it possible)|what (?:is|are)|whether|if (?:we|i) "
        r"need|maximum|minimum)"
    ),
    "releaseq": (
        r"(?:(?:details?|information|clarify|upgrading|upgrade|know|version|supported|"
        r"require|support|existing|current|still|licen[cs]e|update).{0,53}(?:version|"
        r"upgrade|release|end.of.life|maintenance)|(?:version|upgrade|software|apply|"
        r"key|licen[cs]e).{0,48}(?:support date|supported|need to|updat|re.install|"
        r"expire|still|valid|continue|same|change|necessar|longer|new version|require|"
        r"previous|key number))"
    ),
    "policyanswer": (
        r"(?:no (?:additional|further|change|need|new|extra|action)|(?:do|does|is|are|"
        r"will) not (?:need|have to|require)|not (?:necessary|required)|can "
        r"(?:continue|still|use|upgrade|access)|will (?:remain|continue)|remain(?:s)? "
        r"(?:valid|unchanged|active)|already (?:installed|have|using|the latest)|new "
        r"(?:features?|functions?|capabilities|functionalities)|not (?:change|affect)|"
        r"unless you|optional|if (?:needed|required|necessary|you (?:wish|prefer|would "
        r"like|want)))"
    ),
    "agreement": (
        r"\b(?:agreement|eula|contract|addendum|questionnaire|nda|terms of (?:use|"
        r"service)|security review|risk assessment|compliance|data privacy|vendor "
        r"registration)\b"
    ),
    "paymentterms": (
        r"(?:payment (?:terms|method|options|period|can|due)|terms of payment|within "
        r"num days|net num|advance payment|(?:make|arrange|process) (?:the |a "
        r")?payment|invoice (?:format|requirements))"
    ),
    "supportq": (
        r"support (?:date|period|until|end|lifecycle|policy)|(?:end|last date) of "
        r"support|eol\b|supported until|(?:licen[cs]e|users?).{0,42}(?:list|assigned|"
        r"registered|status|when|current version)|list of (?:available|active|current|"
        r"all|users?|licen)|(?:why|explain|clarify).{0,80}(?:renewal|sent|invoic|"
        r"license|key)"
    ),
    "usageq": (
        r"(?:how (?:do|can|to)|(?:is|would) it possible|can (?:we|i|you|the|it)|which|"
        r"does (?:it|the|this)|possible to).{0,78}(?:format|support|view|create|"
        r"convert|export|read|compare|open|document|file|version|license|feature|user|"
        r"additional|limit|multiple)|(?:file|document|path).{0,40}(?:size|limit|length|"
        r"longer|maximum)|(?:difference|functionality|file format|file type|capabilit|"
        r"system requirements)"
    ),
    "incident": (
        r"\b(?:fail(?:ed|ing|s|ure)|crash\w*|error|troubleshoot\w*|ticket|exception|"
        r"malfunction|screenshot|debug|permission denied|access denied|reproduc\w*|"
        r"restart|resolved|workaround|patch)\b|(?:unable to|problem|issue|difficulty|"
        r"trouble).{0,36}(?:install|access|load|open|start|log|reading|launch|using|"
        r"software|update|licen[cs]e|activat)|(?:download|activation|technical|"
        r"installation|login) (?:issue|problem)|stopped working|not working|doesn.t "
        r"work|as soon as possible|please try"
    ),
    "setup": (
        r"\b(?:server|host|deployment|deploying|citrix|database|administrative|remote "
        r"access|installing|set up the|installation guide|migration|sql|firewall|"
        r"production environment|test environment|vpn|implementation|validation "
        r"protocol|upgrade process|access rights|administrator)\b"
    ),
    "needinvoice": (
        r"(?:please|could|can|share|require|request|like|send).{0,40}(?:an |the "
        r")?invoice\b|(?:provide|generate|raise|issue) (?:us )?(?:the |an )?invoice\b"
    ),
    "issuedkey": (
        r"license (?:information|details|key).{0,45}(?:sent|issued|emailed|provided|"
        r"registered)|(?:sent|issued|emailed|provided|activated).{0,60}(?:license "
        r"(?:information|details|key)|invoice)|thanks? for (?:your |the )?(?:purchase|"
        r"renewal|order)|(?:activated|activation code|user license key)"
    ),
    "askcall": (
        r"(?:arrange|schedule|would like|can you|please|send|share|looking forward).{0,"
        r"56}(?:invitation|invite|meeting|call|calendar)|(?:meeting|calendar) "
        r"(?:invite|invitation)"
    ),
    "talkoffer": (
        r"(?:(?:please )?let (?:me|us) know (?:if|whether)|if you (?:are|would|want|"
        r"need|wish)|would you (?:be|like)|in case you).{0,75}(?:demo|presentation|"
        r"demonstrat|walk.?through)"
    ),
    "verif": (
        r"(?:confirm|check|clarify|explain|enquir|inquir|understand|please advise|"
        r"question|please let us know|could you please|kindly let|appreciate|why)\b"
    ),
    "clientq": (
        r"(?:would like|will need|need to|need|want|looking|plan|planning|interested|"
        r"obtain|get|require|considering).{0,46}(?:licen[cs]e|purchase|pricing|cost|"
        r"quote|quotation)"
    ),
    "submitq": (
        r"request (?:for|a) (?:a )?(?:quote|quotation)|request (?:a )?discount|"
        r"discount request|request.{0,35}(?:quote|quotation)|quote request|quotation "
        r"request"
    ),
    "firmorder": (
        r"(?:quote|quotation) (?:for|on|to)|(?:require|need|request|would like|"
        r"appreciate|please|send|provide|give|share|can we|get).{0,65}(?:quote|"
        r"quotation|proposal)\b"
    ),
    "askprice": (
        r"price\b|pricing|\bcosts?\b|how much|annual fees?|discount|quote\b|quotation|"
        r"charges?"
    ),
    "paymentproof": (
        r"(?:we have paid|payment (?:was|has|is|received|confirmation|details)|bank "
        r"transfer|wire transfer|credit card (?:payment|information)|confirmation of "
        r"payment|please pay|will pay|paid (?:the |this )?invoice)"
    ),
    "buyer": (
        r"(?:want|wish|like|need|looking|require|plan|intend|proceed|ready|"
        r"interested).{0,66}(?:buy|purchas|order|obtain|acquir|licen[cs]es?\b)|"
        r"additional licen[cs]es?"
    ),
}


CONTEXT_RX = {k: re.compile(v) for k, v in REGEX.items()}


def detect(txt):
    return {k for k, r in CONTEXT_RX.items() if r.search(txt)}


PATS = {
    "despatch": (
        r"(?:(?:license|licence) (?:key|information|details)|invoic\w*).{0,60}(?:sent|"
        r"has been|have been|issued|emailed|delivered|activated|separat\w* (?:e-?mail|"
        r"message))|(?:sent|issued|emailed|delivered|please find attached|find "
        r"attached).{0,70}(?:licen[sc]e (?:key|information|details)|invoic\w*)|"
        r"thank.{0,48}(?:for (?:your |the )?(?:payment|purchase|order|renewal))"
    ),
    "docpair": (
        r"licen[sc]e (?:key|information|details).{0,38}invoice|invoice.{0,"
        r"38}licen[sc]e (?:key|information|details)|thank.{0,34}(?:order|purchas|"
        r"renew).{0,55}(?:sent|invoice|license information|attached)"
    ),
    "docask": (
        r"(?:i|we) (?:want|need|would like|require).{0,36}invoice|(?:please|could|"
        r"kindly|can|share|send|need|provide|issue).{0,42}(?:an |the |us )?invoice\b|"
        r"invoice (?:address|copy|details)"
    ),
    "trialask": (
        r"(?:request|looking|need|like|interested|extend|available|possible).{0,"
        r"55}(?:trial|evaluation|test licen)|(?:trial|evaluation) (?:account|license|"
        r"access|period|extension)"
    ),
    "ratequestion": (
        r"(?:license|pricing|price|fee|charges?|costs?|payment|discount|budget|quote|"
        r"quotation|invoice).{0,26}\?|(?:what|send|share|know|give|please|could|"
        r"looking|would).{0,60}(?:cost|prices?|pricing|invoice|discount|fee|payment "
        r"terms|rate)"
    ),
    "orderintent": (
        r"(?:we |i |we.d )?(?:would like|ready|intend|want|need|proceed|place|decided|"
        r"go ahead|interested).{0,40}(?:purchas|buy|order|licen[cs]e)|(?:purchase|"
        r"order).{0,36}(?:licen[cs]e|subscription)|purchase order|\bpo\b|\bpo #|"
        r"payment (?:made|terms|method|option)|please (?:proceed|issue)|how (?:can|to|"
        r"do).{0,28}(?:pay|purchase)|credit card|bank (?:account|transfer)"
    ),
    "checkpay": (
        r"(?:processed|made|make|credit card|purchase order|arrange|process|confirm|"
        r"payment).{0,38}(?:payment|paid|confirmation|pay for|for the order)|(?:paid|"
        r"payment) (?:for|to|has|will|via)|payment link"
    ),
    "docafter": (
        r"(?:additional|another|one more|more|extra) (?:\w+ ){0,2}(?:licen[cs]e|device|"
        r"user|seat)|(?:add|increase).{0,50}(?:licenses?|devices?|users?|seats?)"
    ),
    "whenrenew": (
        r"(?:renewal (?:quotation|quote)|quote for (?:the )?renewal|please (?:find|"
        r"see).{0,48}renew|renew.{0,40}(?:licen[cs]es?|subscription)|previously "
        r"(?:purchased|ordered))"
    ),
    "salesquestion": (
        r"(?:full|detailed|itemi[sz]ed|formal|official|updated|revised|additional|new) "
        r"(?:quotation|quote)|(?:purchase|obtain|need|request|want|like|interested|"
        r"provide|email|prepare).{0,85}(?:quote\b|quotation)|quote request|quotation "
        r"request"
    ),
    "finalquery": (
        r"why (?:is|are|do|did|have|has|was|would)|(?:clarif|explain).{0,42}(?:why|"
        r"about|whether)|could you (?:please )?(?:tell|explain|clarify|let us know)|"
        r"please clarify|would like to know (?:if|why|how|whether)|how (?:can|do|does) "
        r"(?:i|we|the|this)|what (?:is|are) (?:the|our)"
    ),
    "requestupdate": (
        r"(?:need|request|please|can|send|share|provide|want|looking|require).{0,"
        r"54}(?:install|documentation|download link|technical document|manual|"
        r"replacement|upgrade|installer|new version)|upgrade (?:from|to|process|plan)"
    ),
    "formalask": (
        r"(?:(?:interested|like|available|let (?:me|us) know|book|request|confirm|"
        r"arrange|availability|schedule|please|could|can|possible|join|appreciate|plan|"
        r"organize).{0,55}(?:product demo|demo session|demonstration|demo\b|"
        r"walk.?through)|(?:product demo|demo session|demonstration|demo\b).{0,"
        r"38}(?:available|confirm|time|request|schedule))"
    ),
    "available": (
        r"(?:availability|available|free|schedule|time (?:is|works)|works for|can meet|"
        r"let.s meet|next week|attend).{0,58}(?:call|meeting|time|(?:mon|tues|wednes|"
        r"thurs|fri)day|next week|demo|join|num ?(?:am|pm)|eastern|gmt|ist|utc|edt|est|"
        r"pst)|(?:call|meeting|demo).{0,48}(?:schedule|availability|available|tomorrow|"
        r"next week|num ?(?:am|pm))"
    ),
}


TRANSACTION_RX = {k: re.compile(p) for k, p in PATS.items()}


def calc(t):
    return {k for k, p in TRANSACTION_RX.items() if p.search(t)}


def event_stream(doc):
    title, posts = messages(doc)
    _, body, ft, mode = posts[0]
    top = tags(title) | find(title) | newtags(title) | detect(title) | calc(title)
    signals = tags(body) | find(body) | ft | {mode} | newtags(body) | detect(body) | calc(body)
    if len(body) < 52:
        signals.add("brief")
    if len(body) > 500:
        signals.add("long")
    if re.search(r"[\u4e00-\u9fff]{3}", body):
        signals.add("han")
    if mode == "expanded":
        signals.update(
            set(doc.get("routing", [])) & {"helpto", "salesto", "multiTo", "externalTo", "indirect"}
        )
    if doc.get("quoted"):
        signals.update("past" + s for s in find(tidy(doc["quoted"][:3500])))
        signals.update("hist" + s for s in newtags(tidy(doc.get("previous", doc["quoted"])[:3500])))
    return [("T", top), ("C", signals)]


def actions(ll):
    a = event_stream(ll)
    assert len(a) == 2 and a[1][0] == "C"
    title, body = (row[1] for row in a)
    tags = set("title/" + k for k in title) | set("body/" + k for k in body)
    tags.update("either/" + k for k in title | body)
    tags.update("both/" + k for k in title & body)
    tags.update("joint/" + str(k) for k in summarize(a))
    return sorted(tags)
