"""Generate the demo mailbox: synthetic customer mail dated relative to a reference day.

    python evals/samples/demo/generate.py [--today YYYY-MM-DD] [--out DIR]

Every person, company and conversation is made up; external domains use the reserved
`.example` TLD and every file carries `X-Synthetic-Sample: true`. Mail spans the 14 days
up to the reference day (default today in Asia/Shanghai), so the overview, yesterday's
daily digest and last week's weekly digest all have content on the day of a demo. Mail
of the reference day is kept before the current time.

Group mail is written once per group it reached, with that group's List-Id, as Google
Groups delivers it; the copies share a Message-ID. Replies quote the previous message.
"""

import argparse
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime
from pathlib import Path

TZ = timezone(timedelta(hours=8))
OUT = Path(__file__).with_name("mail")

GROUPS = {
    "sales@example.com": ("sales.example.com", 1002),
    "support@example.com": ("support.example.com", 1001),
    "billing@example.com": ("billing.example.com", 1003),
}
SALES, SUPPORT, BILLING = GROUPS
PARTNERS = "partners@example.com"
DIGEST_SENDER = "digest-agent@example.com"


@dataclass(frozen=True)
class Person:
    name: str
    address: str

    @property
    def domain(self) -> str:
        return self.address.partition("@")[2]


# Staff
ZHANG_WEI = Person("张伟", "zhang.wei@example.com")
LI_NA = Person("李娜", "li.na@example.com")
CHEN_GANG = Person("陈刚", "chen.gang@example.com")
WANG_FANG = Person("王芳", "wang.fang@example.com")

# Customers
LIU_YANG = Person("刘洋", "liu.yang@hdjm.example")
SUN_LEI = Person("孙磊", "sun.lei@yuanhang-logistics.example")
ZHOU_MIN = Person("周敏", "zhou.min@qinghe-edu.example")
WU_HAO = Person("吴昊", "wu.hao@xinghe-med.example")
ZHAO_JING = Person("赵静", "zhao.jing@borui-law.example")
WANG_LEI = Person("王磊", "wang.lei@hengda.example")
ZHENG_KAI = Person("郑凯", "zheng.kai@lanhai-retail.example")
LIN_XIAO = Person("林晓", "lin.xiao@qiming-design.example")
HE_PING = Person("何平", "he.ping@jiahe-food.example")
MA_CHAO = Person("马超", "ma.chao@yuntu-survey.example")
HANNAH = Person("Hannah Schmidt", "hannah.schmidt@globex.example")
PETER = Person("Peter Novak", "peter.novak@northwind.example")
JONAS = Person("Jonas Weber", "jonas.weber@fabrikam.example")
IVAN = Person("Ivan Horvat", "ivan.horvat@tailspin.example")
OMAR = Person("Omar Haddad", "omar.haddad@contoso.example")
GRACE = Person("Grace Lee", "grace.lee@adatum.example")
KEN = Person("Ken Sato", "ken.sato@litware.example")
MARIA = Person("Maria Garcia", "maria.garcia@wingtip.example")
REPORTER = Person("钱珊", "qian.shan@techdaily-media.example")
SUMMIT = Person("数字化峰会组委会", "events@summit-cn.example")


@dataclass
class Mail:
    """One message. `day` counts days before the reference day; `at` is local time."""

    day: int
    at: str
    sender: Person
    to: tuple[str | Person, ...]
    body: str
    cc: tuple[str | Person, ...] = ()
    # The thread subject when None; replies get `Re: `.
    subject: str | None = None
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class Thread:
    key: str
    subject: str
    mails: list[Mail]
    # Noise is not part of a conversation, so it never quotes or threads.
    noise: bool = False


def _addr(value: str | Person) -> str:
    return f"{value.name} <{value.address}>" if isinstance(value, Person) else value


def _address(value: str | Person) -> str:
    return value.address if isinstance(value, Person) else value


def _is_staff(person: Person) -> bool:
    return person.domain == "example.com"


def _visible(prior: Mail, reader: Person) -> bool:
    """Whether `reader` saw `prior`: customers never see notes among staff."""
    if _is_staff(reader) or not _is_staff(prior.sender):
        return True
    return any(not _address(a).endswith("@example.com") for a in (*prior.to, *prior.cc))


SIG_HDJM = "刘洋\n采购部经理\n华东精密制造有限公司\n电话：0512-5555-0101"
DISCLAIMER_GLOBEX = (
    "--\nThis e-mail and any attachments are confidential and intended solely for the\n"
    "addressee. If you have received it in error, please notify the sender and delete it."
)

THREADS: list[Thread] = [
    # The week before last.
    Thread(
        "edu-quote",
        "关于采购 50 套桌面版的报价",
        [
            Mail(
                13,
                "10:12",
                ZHOU_MIN,
                (SALES,),
                "您好，\n\n我们学校计划为教研室采购 50 套桌面版，想了解教育机构的价格，"
                "以及是否包含安装培训。麻烦提供一份正式报价，我们下周要提交预算。\n\n"
                "谢谢！\n周敏\n青禾教育 行政部",
            ),
            Mail(
                12,
                "15:40",
                ZHANG_WEI,
                (ZHOU_MIN,),
                "周老师您好，\n\n附件是 50 套桌面版的教育报价，单价 680 元/套，含一次线上培训，"
                "报价有效期 30 天。如有疑问随时联系我。\n\n张伟\n销售部",
                cc=(SALES,),
            ),
        ],
    ),
    Thread(
        "fabrikam-reset",
        "Account locked after too many login attempts",
        [
            Mail(
                13,
                "16:05",
                JONAS,
                (SUPPORT,),
                "Hello,\n\nOur admin account (admin@fabrikam.example) is locked after too many "
                "failed logins. Could you please reset it? We cannot add new users until it "
                "is unlocked.\n\nKind regards,\nJonas Weber\nHead of Engineering Tools, "
                "Fabrikam GmbH",
            ),
            Mail(
                13,
                "17:20",
                LI_NA,
                (JONAS,),
                "Hi Jonas,\n\nThe account is unlocked and a reset link has been sent to the "
                "admin mailbox. It expires in 24 hours.\n\nBest regards,\nLi Na\nSupport",
                cc=(SUPPORT,),
            ),
        ],
    ),
    Thread(
        "jiahe-invoice",
        "新购 10 套桌面版的发票",
        [
            Mail(
                12,
                "09:30",
                HE_PING,
                (BILLING,),
                "您好，我们上周新购的 10 套桌面版（订单号 SO-2026-0871）已付款 6800 元，"
                "请开具增值税专用发票。\n抬头：嘉禾食品股份有限公司\n税号：91320000MA0000000X\n\n"
                "何平\n嘉禾食品 财务部",
            ),
            Mail(
                11,
                "11:02",
                WANG_FANG,
                (HE_PING,),
                "何经理您好，发票已开具并寄出，快递单号 SF0000000001，电子版见附件。\n\n"
                "王芳\n财务部",
                cc=(BILLING,),
            ),
        ],
    ),
    Thread(
        "adatum-trial",
        "Free trial for our design team",
        [
            Mail(
                12,
                "14:18",
                GRACE,
                (SALES,),
                "Hi,\n\nOur design team (12 people) would like to try the Professional edition "
                "before buying. Can you set up a free trial for us?\n\nThanks,\nGrace Lee\n"
                "Adatum Corporation",
            ),
            Mail(
                12,
                "16:45",
                ZHANG_WEI,
                (GRACE,),
                "Hi Grace,\n\nYour 30-day trial for 12 users is active; the download link and "
                "trial key are attached. I will check in next week.\n\nBest,\nZhang Wei\nSales",
                cc=(SALES,),
            ),
        ],
    ),
    Thread(
        "yuanhang-activation",
        "激活码提示已被使用",
        [
            Mail(
                11,
                "09:05",
                SUN_LEI,
                (SUPPORT,),
                "你好，\n\n我们新买的企业版激活码在第三台电脑上激活时提示“激活码已被使用”，"
                "但我们只装了两台。请帮忙看一下，现在有同事没法用。\n\n孙磊\n远航物流 IT 部",
            ),
            Mail(
                11,
                "10:30",
                CHEN_GANG,
                (SUN_LEI,),
                "孙工您好，后台显示该激活码已绑定 3 台设备，其中一台是旧电脑。"
                "我已解绑旧设备，请重新激活试试。\n\n陈刚\n技术支持",
                cc=(SUPPORT,),
            ),
            Mail(
                10,
                "14:12",
                SUN_LEI,
                (CHEN_GANG,),
                "陈工，还是不行，现在提示错误代码 E-1023，截图见附件。",
                cc=(SUPPORT,),
            ),
            Mail(
                9,
                "10:08",
                CHEN_GANG,
                (SUN_LEI,),
                "孙工，E-1023 是本地时间不同步导致的，校准系统时间后再激活即可。"
                "我们远程确认过已经激活成功。\n\n陈刚\n技术支持",
                cc=(SUPPORT,),
            ),
        ],
    ),
    Thread(
        "qiming-inquiry",
        "咨询：是否支持 Mac，有没有设计院所优惠",
        [
            Mail(
                11,
                "13:20",
                LIN_XIAO,
                (SALES,),
                "你好，想咨询两个问题：\n1. 桌面版是否支持 macOS？\n2. 设计院所有没有优惠政策？\n\n"
                "林晓\n启明设计",
            ),
            Mail(
                11,
                "17:05",
                ZHANG_WEI,
                (LIN_XIAO,),
                "林先生您好：\n1. 支持 macOS 13 及以上版本；\n"
                "2. 设计类机构采购 20 套以上可享 9 折。\n\n"
                "张伟\n销售部",
                cc=(SALES,),
            ),
        ],
    ),
    Thread(
        "wingtip-demo",
        "Demo of the admin console for our IT team",
        [
            Mail(
                11,
                "15:30",
                MARIA,
                (SALES,),
                "Hello,\n\nWe are evaluating document tools for 40 users. Could we book a "
                "30-minute online demo of the admin console for our IT team next week?\n\n"
                "Regards,\nMaria Garcia\nIT Manager, Wingtip",
            ),
            Mail(
                10,
                "10:15",
                ZHANG_WEI,
                (MARIA,),
                "Hi Maria,\n\nHappy to. How about Thursday 15:00 (UTC+8)? I will send the "
                "meeting invite once you confirm.\n\nBest,\nZhang Wei\nSales",
                cc=(SALES,),
            ),
        ],
    ),
    Thread(
        "hengda-renewal-quote",
        "明年续费 200 个账号的报价",
        [
            Mail(
                10,
                "09:40",
                WANG_LEI,
                (SALES,),
                "您好，我们的企业版订阅（合同号 HD-2025-018，200 个账号）年底到期，"
                "请提供明年续费一年的报价。\n\n王磊\n恒达集团 信息中心",
            ),
            Mail(
                10,
                "16:20",
                ZHANG_WEI,
                (WANG_LEI,),
                "王主任您好，续费一年报价见附件，老客户续费价 9.5 折，合计 152,000 元。\n\n"
                "张伟\n销售部",
                cc=(SALES,),
            ),
        ],
    ),
    Thread(
        "litware-ios",
        "iOS app crashes when opening shared folders",
        [
            Mail(
                10,
                "11:25",
                KEN,
                (SUPPORT,),
                "Hi,\n\nSince the latest update, the iOS app crashes every time we open a "
                "shared folder. iPhone 15, iOS 19.1. Several colleagues have the same "
                "problem.\n\nKen Sato\nLitware Inc.",
            ),
            Mail(
                10,
                "14:00",
                LI_NA,
                (SUPPORT,),
                "已复现，iOS 19.1 + 共享文件夹必现，已提交研发（BUG-4521），"
                "我先跟客户同步临时方案。\n\n李娜",
            ),
        ],
    ),
    Thread(
        "tailspin-renewal-invoice",
        "Invoice for extending our license until 2027",
        [
            Mail(
                9,
                "10:00",
                IVAN,
                (BILLING,),
                "Hello,\n\nWe agreed to extend our license (TT-2025-31) until December 2027. "
                "Could you please send the invoice for the extension?\n\nThanks,\nIvan Horvat\n"
                "Tailspin Toys",
            ),
            Mail(
                9,
                "15:30",
                WANG_FANG,
                (IVAN,),
                "Hi Ivan,\n\nInvoice INV-2026-1187 for the extension is attached. Payment terms "
                "are 30 days.\n\nBest regards,\nWang Fang\nBilling",
                cc=(BILLING,),
            ),
        ],
    ),
    Thread(
        "borui-desktop",
        "桌面版导出 PDF 中文乱码",
        [
            Mail(
                9,
                "14:40",
                ZHAO_JING,
                (SUPPORT,),
                "您好，桌面版导出 PDF 时中文全部变成方块，Word 导出正常。"
                "系统是 Windows 11，版本 6.2。我们明天要交材料，比较急。\n\n赵静\n博瑞律师事务所",
            ),
            Mail(
                9,
                "16:10",
                CHEN_GANG,
                (ZHAO_JING,),
                "赵律师您好，请在“导出设置-字体”中勾选“嵌入字体”后重新导出即可。"
                "6.3 版本会默认开启。\n\n陈刚\n技术支持",
                cc=(SUPPORT,),
            ),
        ],
    ),
    Thread(
        "xinghe-sso",
        "企业版 SSO 对接医院统一认证",
        [
            Mail(
                8,
                "10:30",
                WU_HAO,
                (SUPPORT,),
                "您好，我们想把企业版接入医院的统一身份认证（SAML 2.0），"
                "请问需要提供哪些配置信息？有没有对接文档？\n\n吴昊\n星河医疗 信息科",
            ),
            Mail(
                8,
                "15:00",
                LI_NA,
                (WU_HAO,),
                "吴工您好，SAML 对接文档见附件，需要提供 IdP 元数据地址和证书。"
                "配置时我们可以远程协助。\n\n李娜\n技术支持",
                cc=(SUPPORT,),
            ),
        ],
    ),
    # Last week.
    Thread(
        "globex-quote",
        "Quote for 120 Enterprise seats",
        [
            Mail(
                7,
                "09:15",
                HANNAH,
                (SALES,),
                "Dear sales team,\n\nGlobex is rolling out a document platform to three sites. "
                "Please send us a quote for 120 Enterprise seats (3-year term), including "
                "SSO and on-site training. We need the quote by Friday for our board "
                "meeting.\n\nBest regards,\nHannah Schmidt\nHead of Procurement, Globex AG\n\n"
                + DISCLAIMER_GLOBEX,
            ),
            Mail(
                7,
                "11:40",
                ZHANG_WEI,
                (SALES,),
                "Globex 是战略客户，这单我来跟。需要和产品确认三地部署的培训报价，"
                "预计周四前给出。\n\n张伟",
            ),
            Mail(
                3,
                "10:05",
                HANNAH,
                (SALES,),
                "Hello,\n\nFollowing up on our request for the 120-seat quote. Our board "
                "meeting is next week; could you send it by Monday?\n\nBest regards,\n"
                "Hannah Schmidt\n\n" + DISCLAIMER_GLOBEX,
            ),
            Mail(
                0,
                "09:20",
                HANNAH,
                (SALES,),
                "Hello,\n\nSecond reminder: we still have not received the quote. If it does "
                "not arrive today, we will have to continue with the other vendor on our "
                "shortlist.\n\nHannah Schmidt\n\n" + DISCLAIMER_GLOBEX,
            ),
        ],
    ),
    Thread(
        "hdjm-unbind",
        "申请解绑旧电脑上的授权",
        [
            Mail(
                7,
                "10:20",
                LIU_YANG,
                (SUPPORT,),
                "您好，我们有 3 台旧电脑已经报废，上面的授权需要解绑，"
                "设备号见附件。解绑后要装到新电脑上。\n\n" + SIG_HDJM,
            ),
            Mail(
                7,
                "14:35",
                CHEN_GANG,
                (LIU_YANG,),
                "刘经理您好，3 台设备已解绑，新电脑可直接激活。\n\n陈刚\n技术支持",
                cc=(SUPPORT,),
            ),
        ],
    ),
    Thread(
        "yuntu-trial",
        "申请企业版 30 天试用",
        [
            Mail(
                6,
                "09:50",
                MA_CHAO,
                (SALES,),
                "你好，我们是一家测绘公司，约 60 人，想申请企业版 30 天试用，"
                "重点评估权限管理和大文件同步。\n\n马超\n云图测绘",
            ),
            Mail(
                6,
                "13:30",
                ZHANG_WEI,
                (MA_CHAO,),
                "马总您好，试用账号已开通，有效期 30 天，登录信息见附件。"
                "下周我约您做一次使用回访。\n\n张伟\n销售部",
                cc=(SALES,),
            ),
        ],
    ),
    Thread(
        "northwind-invoice",
        "Invoice for PO-88214",
        [
            Mail(
                6,
                "15:10",
                PETER,
                (BILLING,),
                "Hello,\n\nPlease issue the invoice for our purchase order PO-88214 "
                "(25 Professional licenses, USD 7,250). Our accounts payable needs the PO "
                "number on the invoice.\n\nThanks,\nPeter Novak\nNorthwind Traders",
            ),
            Mail(
                5,
                "10:40",
                WANG_FANG,
                (PETER,),
                "Hi Peter,\n\nInvoice INV-2026-1203 with PO-88214 is attached.\n\nBest regards,\n"
                "Wang Fang\nBilling",
                cc=(BILLING,),
            ),
        ],
    ),
    Thread(
        "xinghe-demo",
        "希望安排一次线上演示给院领导",
        [
            Mail(
                6,
                "16:30",
                WU_HAO,
                (SALES,),
                "您好，SSO 对接测试很顺利，院领导希望下周看一次完整的线上演示，"
                "重点是移动端审批和数据安全。请问周三或周四下午可以安排吗？\n\n"
                "吴昊\n星河医疗 信息科",
            ),
            Mail(
                0,
                "10:30",
                ZHANG_WEI,
                (WU_HAO,),
                "吴工您好，抱歉回复晚了。演示定在本周四 14:30，会议链接稍后发您。\n\n张伟\n销售部",
                cc=(SALES,),
            ),
        ],
    ),
    Thread(
        "lanhai-renewal-more",
        "续费的同时再加 30 个账号",
        [
            Mail(
                5,
                "11:00",
                ZHENG_KAI,
                (SALES,),
                "您好，我们的订阅下个月到期，准备续费一年，另外新开的门店还需要再加 30 个账号。"
                "续费和新增能不能一起出一份报价？新增的部分希望和原来同价。\n\n郑凯\n蓝海零售",
            ),
        ],
    ),
    Thread(
        "adatum-activation",
        "Activation fails on offline machines",
        [
            Mail(
                5,
                "14:25",
                GRACE,
                (SUPPORT,),
                "Hi,\n\nWe bought the licenses after the trial. Activation works on office PCs "
                "but fails on our offline workstations with 'cannot reach license server'. "
                "Is there an offline activation option?\n\nGrace Lee\nAdatum Corporation",
            ),
            Mail(
                4,
                "09:30",
                LI_NA,
                (GRACE,),
                "Hi Grace,\n\nYes: use Help > Offline activation, send us the request file and "
                "we return a response file. Instructions are attached.\n\nBest,\nLi Na\nSupport",
                cc=(SUPPORT,),
            ),
            Mail(
                2,
                "16:50",
                GRACE,
                (LI_NA,),
                "Hi Li Na,\n\nThe response file you sent is rejected with error 0x8007. "
                "Could you check it again?\n\nGrace",
                cc=(SUPPORT,),
            ),
        ],
    ),
    Thread(
        "borui-compliance",
        "咨询数据存储位置和合规问题",
        [
            Mail(
                5,
                "15:45",
                ZHAO_JING,
                (SALES,),
                "您好，律所对数据合规要求较高，想咨询：文件存储在哪里？是否在境内？"
                "是否有等保三级认证？\n\n赵静\n博瑞律师事务所",
            ),
            Mail(
                4,
                "11:15",
                ZHANG_WEI,
                (ZHAO_JING,),
                "赵律师您好，数据存储在境内机房，已通过等保三级，相关证书见附件。"
                "也支持私有化部署。\n\n张伟\n销售部",
                cc=(SALES,),
            ),
        ],
    ),
    Thread(
        "litware-desktop-slow",
        "Desktop app very slow after update 6.2",
        [
            Mail(
                4,
                "10:10",
                KEN,
                (SUPPORT,),
                "Hi,\n\nAfter updating the desktop app to 6.2, opening large projects takes "
                "over a minute (it was a few seconds before). Windows 11, 16 GB RAM.\n\n"
                "Ken Sato\nLitware Inc.",
            ),
            Mail(
                4,
                "15:20",
                CHEN_GANG,
                (SUPPORT,),
                "已复现，6.2 打开大项目时索引重建导致变慢，已转研发（BUG-4560），"
                "预计下个补丁修复。\n\n陈刚",
            ),
        ],
    ),
    Thread(
        "hengda-renewal-invoice",
        "续费合同已盖章，请开发票",
        [
            Mail(
                4,
                "14:00",
                WANG_LEI,
                (BILLING,),
                "您好，续费合同已盖章寄回，请按合同金额 152,000 元开具续费发票。\n\n"
                "王磊\n恒达集团 信息中心",
            ),
            Mail(
                3,
                "10:20",
                WANG_FANG,
                (WANG_LEI,),
                "王主任您好，续费发票已开具，电子版见附件，纸质版今天寄出。\n\n王芳\n财务部",
                cc=(BILLING,),
            ),
        ],
    ),
    Thread(
        "contoso-reseller",
        "Question about reseller discounts",
        [
            Mail(
                4,
                "16:40",
                OMAR,
                (PARTNERS,),
                "Hello,\n\nWe resell software in the Middle East. What discount levels do you "
                "offer to resellers, and is there a minimum annual volume?\n\nThanks,\n"
                "Omar Haddad\nContoso Distribution",
            ),
        ],
    ),
    Thread(
        "jiahe-quote",
        "再采购 20 套桌面版的报价",
        [
            Mail(
                3,
                "09:35",
                HE_PING,
                (SALES,),
                "您好，我们分公司也要用，想再采购 20 套桌面版，麻烦出一份报价，"
                "能否沿用上次的价格？\n\n何平\n嘉禾食品 财务部",
            ),
            Mail(
                2,
                "11:30",
                ZHANG_WEI,
                (HE_PING,),
                "何经理您好，20 套按上次单价 680 元，合计 13,600 元，报价单见附件。\n\n"
                "张伟\n销售部",
                cc=(SALES,),
            ),
        ],
    ),
    Thread(
        "qinghe-android",
        "安卓手机 App 无法登录",
        [
            Mail(
                3,
                "14:50",
                ZHOU_MIN,
                (SUPPORT,),
                "您好，老师们用安卓手机登录 App 一直转圈，苹果手机正常，"
                "电脑端也正常。麻烦帮忙看看。\n\n周敏\n青禾教育",
            ),
        ],
    ),
    Thread(
        "summit-invite",
        "诚邀参加 2026 企业数字化转型峰会",
        [
            Mail(
                3,
                "16:00",
                SUMMIT,
                (SALES,),
                "尊敬的合作伙伴：\n\n2026 企业数字化转型峰会将于下月在上海举办，"
                "诚邀贵司参会并申请展位。早鸟票限时 8 折，名额有限，欢迎报名。\n\n"
                "峰会组委会",
            ),
        ],
    ),
    Thread(
        "fabrikam-onprem",
        "Upgrading our on-prem server to 6.3",
        [
            Mail(
                2,
                "10:45",
                JONAS,
                (SUPPORT,),
                "Hello,\n\nWe run the Enterprise server on-premises (version 5.8). Can we "
                "upgrade directly to 6.3, or do we need to go through 6.0 first? Is a "
                "database backup enough for rollback?\n\nKind regards,\nJonas Weber",
            ),
        ],
    ),
    Thread(
        "lanhai-vague",
        "上次说的事情",
        [
            Mail(
                2,
                "17:30",
                ZHENG_KAI,
                (SALES,),
                "你好，上次电话里说的那个事情，现在有进展了吗？我们这边比较着急。\n\n郑凯",
            ),
        ],
    ),
    Thread(
        "wingtip-quote",
        "Quote for 40 Professional licenses",
        [
            Mail(
                1,
                "09:10",
                MARIA,
                (SALES,),
                "Hi Zhang Wei,\n\nThanks for the demo last week, the team liked it. Please send "
                "a quote for 40 Professional licenses (annual) so we can start the purchase "
                "process.\n\nRegards,\nMaria Garcia\nIT Manager, Wingtip",
            ),
        ],
    ),
    Thread(
        "yuanhang-reset",
        "管理员密码忘记了，申请重置",
        [
            Mail(
                1,
                "10:05",
                SUN_LEI,
                (SUPPORT,),
                "你好，我们企业版后台的管理员密码忘记了，绑定的邮箱也换了，"
                "请问怎么重置？\n\n孙磊\n远航物流 IT 部",
            ),
            Mail(
                1,
                "11:20",
                CHEN_GANG,
                (SUN_LEI,),
                "孙工您好，核实身份后已将管理员邮箱改为您的新邮箱，重置链接已发送。\n\n陈刚\n技术支持",
                cc=(SUPPORT,),
            ),
        ],
    ),
    Thread(
        "tailspin-nonprofit",
        "Do you offer a nonprofit discount?",
        [
            Mail(
                1,
                "13:40",
                IVAN,
                (SALES,),
                "Hello,\n\nOur foundation (a separate nonprofit) would also like to use the "
                "product. Do you offer a discount for nonprofit organisations?\n\nIvan Horvat",
            ),
        ],
    ),
    Thread(
        "xinghe-invoice",
        "新购移动端模块的发票",
        [
            Mail(
                1,
                "15:00",
                WU_HAO,
                (BILLING,),
                "您好，我们新购的移动端模块（订单 SO-2026-0932，48,000 元）请开具发票，"
                "开票信息与之前一致。\n\n吴昊\n星河医疗 信息科",
            ),
            Mail(
                1,
                "16:30",
                WANG_FANG,
                (BILLING,),
                "合同还没盖章回来，等合同到了再开票，我先跟客户说明一下。\n\n王芳",
            ),
        ],
    ),
    Thread(
        "litware-trial-mobile",
        "Trial of the mobile module",
        [
            Mail(
                1,
                "16:10",
                KEN,
                (SALES,),
                "Hi,\n\nWhile the iOS issue is being fixed, we would like a free trial of the "
                "new mobile approval module for 10 users. Who can help us with the setup?\n\n"
                "Ken Sato\nLitware Inc.",
                cc=(SUPPORT,),
            ),
        ],
    ),
    Thread(
        "media-interview",
        "科技日报采访邀请",
        [
            Mail(
                1,
                "17:15",
                REPORTER,
                (SALES,),
                "您好，我是科技日报记者钱珊，正在做一期关于企业协同办公的专题，"
                "希望能采访贵司负责人，时间约 30 分钟。请问方便安排吗？\n\n钱珊",
            ),
        ],
    ),
    # Today.
    Thread(
        "hdjm-quote",
        "新工厂采购 80 套桌面版的报价",
        [
            Mail(
                0,
                "08:45",
                LIU_YANG,
                (SALES,),
                "您好，我们苏州新工厂下月投产，需要采购 80 套桌面版，"
                "请提供报价和交付周期，本周五前需要报给领导。\n\n" + SIG_HDJM,
            ),
        ],
    ),
    Thread(
        "jiahe-activation",
        "换电脑后无法激活",
        [
            Mail(
                0,
                "09:00",
                HE_PING,
                (SUPPORT,),
                "您好，财务部换了新电脑，用原来的激活码激活时提示超出设备数量，"
                "旧电脑已经不用了。\n\n何平\n嘉禾食品 财务部",
            ),
            Mail(
                0,
                "09:50",
                LI_NA,
                (HE_PING,),
                "何经理您好，已为您解绑旧电脑，新电脑可以正常激活了。\n\n李娜\n技术支持",
                cc=(SUPPORT,),
            ),
        ],
    ),
    Thread(
        "northwind-demo",
        "Demo for our finance team",
        [
            Mail(
                0,
                "10:10",
                PETER,
                (SALES,),
                "Hello,\n\nAfter the rollout in purchasing, our finance team (30 people) is "
                "interested too. Could you arrange a demo focused on approval workflows "
                "this week?\n\nThanks,\nPeter Novak\nNorthwind Traders",
            ),
        ],
    ),
    Thread(
        "adatum-renewal-invoice",
        "Invoice for the license renewal (PO-5521)",
        [
            Mail(
                0,
                "11:05",
                GRACE,
                (BILLING,),
                "Hi,\n\nPlease send the invoice for renewing our 12 Professional licenses for "
                "another year, with our PO-5521 on it.\n\nThanks,\nGrace Lee",
            ),
        ],
    ),
    Thread(
        "qiming-ipad",
        "iPad 上文件同步失败",
        [
            Mail(
                0,
                "11:40",
                LIN_XIAO,
                (SUPPORT,),
                "你好，我们设计师用 iPad 版 App 时，大于 500MB 的文件同步到一半就失败，"
                "Wi-Fi 正常。\n\n林晓\n启明设计",
            ),
        ],
    ),
    # Noise: ads, auto-replies, a bounce and a digest loop-back.
    Thread(
        "ad-cloudmetrics",
        "5 dashboards every sales leader needs in 2027",
        [
            Mail(
                13,
                "08:00",
                Person("CloudMetrics Weekly", "news@cloudmetrics.example"),
                (SALES,),
                "CloudMetrics Weekly\n\nRead the guide: https://cloudmetrics.example/blog\n\n"
                "Unsubscribe: https://cloudmetrics.example/u/8812",
                headers={
                    "List-Unsubscribe": "<https://cloudmetrics.example/u/8812>",
                    "Precedence": "bulk",
                },
            ),
            Mail(
                6,
                "08:00",
                Person("CloudMetrics Weekly", "news@cloudmetrics.example"),
                (SALES,),
                "CloudMetrics Weekly\n\nPipeline forecasting in 10 minutes a week.\n\n"
                "Unsubscribe: https://cloudmetrics.example/u/8813",
                subject="Forecast your pipeline in 10 minutes a week",
                headers={
                    "List-Unsubscribe": "<https://cloudmetrics.example/u/8813>",
                    "Precedence": "bulk",
                },
            ),
            Mail(
                0,
                "07:30",
                Person("CloudMetrics Weekly", "news@cloudmetrics.example"),
                (SALES,),
                "CloudMetrics Weekly\n\nYour year-end sales checklist.\n\n"
                "Unsubscribe: https://cloudmetrics.example/u/8814",
                subject="Your year-end sales checklist",
                headers={
                    "List-Unsubscribe": "<https://cloudmetrics.example/u/8814>",
                    "Precedence": "bulk",
                },
            ),
        ],
        noise=True,
    ),
    Thread(
        "ad-keyword",
        "【限时特惠】办公软件年终大促，低至 3 折",
        [
            Mail(
                10,
                "09:00",
                Person("办公优选", "service@office-mall.example"),
                (SALES,),
                "年终大促，全场低至 3 折，点击抢购。",
            ),
            Mail(
                2,
                "09:00",
                Person("Software Deals", "offers@softdeals.example"),
                (SUPPORT,),
                "Limited time offer: 70% off all productivity bundles this week only.",
                subject="Limited time offer: 70% off productivity bundles",
            ),
        ],
        noise=True,
    ),
    Thread(
        "ad-blocked-domain",
        "Grow your leads 10x",
        [
            Mail(
                8,
                "11:00",
                Person("Promo Blast", "hello@promo-blast.example"),
                (SALES,),
                "Buy 10,000 verified B2B leads today.",
            ),
            Mail(
                1,
                "11:30",
                Person("Promo Blast", "hello@promo-blast.example"),
                (SALES,),
                "Last chance: verified B2B leads at half price.",
                subject="Last chance: leads at half price",
            ),
        ],
        noise=True,
    ),
    Thread(
        "ad-blocked-sender",
        "本周精选：企业采购清单",
        [
            Mail(
                6,
                "10:00",
                Person("Deals Weekly", "newsletter@deals.example"),
                (SALES,),
                "本周精选企业采购清单，点击查看。",
            ),
        ],
        noise=True,
    ),
    Thread(
        "auto-reply-hengda",
        "Automatic reply: 续费发票",
        [
            Mail(
                3,
                "10:21",
                WANG_LEI,
                (BILLING,),
                "您好，您的邮件已收到，我会尽快处理。",
                headers={"Auto-Submitted": "auto-replied"},
            ),
        ],
        noise=True,
    ),
    Thread(
        "ooo-zh",
        "自动回复：关于试用回访",
        [
            Mail(
                12,
                "16:50",
                GRACE,
                (SALES,),
                "I am out of the office until Monday with limited access to e-mail.",
                subject="Out of office: Free trial for our design team",
            ),
            Mail(
                5,
                "13:35",
                MA_CHAO,
                (SALES,),
                "您好，我于本周外出，期间不能及时回复邮件，紧急事务请致电。",
            ),
        ],
        noise=True,
    ),
    Thread(
        "bounce",
        "Delivery Status Notification (Failure)",
        [
            Mail(
                4,
                "09:31",
                Person("Mail Delivery Subsystem", "mailer-daemon@googlemail.com"),
                (SUPPORT,),
                "Your message to it-desk@old-domain.example could not be delivered: the "
                "domain does not exist.",
            ),
        ],
        noise=True,
    ),
    Thread(
        "digest-loop",
        "[Email digest] Daily digest",
        [
            Mail(
                1,
                "08:00",
                Person("Email digest", DIGEST_SENDER),
                (SALES,),
                "A digest that came back through the group; it is dropped on import.",
            ),
        ],
        noise=True,
    ),
]


def _timestamps(today: date, now: datetime) -> dict[tuple[str, int], datetime]:
    """Local send time of every mail; the reference day's mail is kept before `now`."""
    stamps = {
        (t.key, i): datetime.combine(
            today - timedelta(days=m.day), time.fromisoformat(m.at), tzinfo=TZ
        )
        for t in THREADS
        for i, m in enumerate(t.mails)
    }
    start = datetime.combine(today, time(), tzinfo=TZ)
    cutoff = now - timedelta(minutes=10)
    todays = sorted(k for k, v in stamps.items() if v >= start)
    if not todays or today != now.date():
        return stamps
    first = min(stamps[k] for k in todays)
    last = max(stamps[k] for k in todays)
    if last <= cutoff:
        return stamps
    # Squeeze the day's mail into the time already passed, keeping its order.
    low = max(start + timedelta(minutes=5), min(first, cutoff - (last - first)))
    span = (last - first) or timedelta(minutes=1)
    for k in todays:
        stamps[k] = low + (stamps[k] - first) * ((cutoff - low) / span)
    return stamps


def build(thread: Thread, stamps: dict[tuple[str, int], datetime]) -> list[tuple[str, bytes]]:
    """(file name, bytes) for every delivered copy of every message in the thread."""
    files = []
    ids = [f"<demo-{thread.key}-{i}@{m.sender.domain}>" for i, m in enumerate(thread.mails)]
    for index, mail in enumerate(thread.mails):
        sent = stamps[(thread.key, index)]
        message_id = ids[index]
        subject = mail.subject or thread.subject
        if index and not thread.noise and mail.subject is None:
            subject = f"Re: {thread.subject}"
        body = mail.body
        seen = (
            []
            if thread.noise
            else [i for i in range(index) if _visible(thread.mails[i], mail.sender)]
        )
        previous = [ids[i] for i in seen]
        if seen:
            prior = thread.mails[seen[-1]]
            when = format_datetime(stamps[(thread.key, seen[-1])])
            quoted = "\n".join(f"> {line}".rstrip() for line in prior.body.splitlines())
            body += f"\n\nOn {when}, {_addr(prior.sender)} wrote:\n{quoted}"

        recipients = [*mail.to, *mail.cc]
        groups = [a for a in map(_address, recipients) if a in GROUPS] or [None]
        for group in groups:
            msg = EmailMessage(policy=SMTP)
            msg["From"] = _addr(mail.sender)
            msg["To"] = ", ".join(map(_addr, mail.to))
            if mail.cc:
                msg["Cc"] = ", ".join(map(_addr, mail.cc))
            msg["Subject"] = subject
            msg["Date"] = format_datetime(sent)
            msg["Message-ID"] = message_id
            if previous:
                msg["In-Reply-To"] = previous[-1]
                msg["References"] = " ".join(previous)
            if group is not None:
                list_id, number = GROUPS[group]
                msg["List-Id"] = f"<{list_id}>"
                msg["List-Unsubscribe"] = (
                    mail.headers.get("List-Unsubscribe")
                    or f"<mailto:googlegroups-manage+{number}+unsubscribe@googlegroups.com>"
                )
                msg["Precedence"] = mail.headers.get("Precedence", "list")
            for name, value in mail.headers.items():
                if name not in ("List-Unsubscribe", "Precedence"):
                    msg[name] = value
            msg["X-Synthetic-Sample"] = "true"
            msg.set_content(body, charset="utf-8", cte="8bit")
            suffix = f".{group.partition('@')[0]}" if group and len(groups) > 1 else ""
            name = f"{sent:%Y%m%d-%H%M}-{thread.key}-{index}{suffix}.eml"
            files.append((name, msg.as_bytes()))
    return files


def generate(out: Path, today: date, now: datetime) -> int:
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.eml"):
        old.unlink()
    stamps = _timestamps(today, now)
    count = 0
    for thread in THREADS:
        for name, data in build(thread, stamps):
            (out / name).write_bytes(data)
            count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--today", type=date.fromisoformat, help="reference day, YYYY-MM-DD")
    parser.add_argument("--out", type=Path, default=OUT, help=f"output directory ({OUT})")
    args = parser.parse_args()
    now = datetime.now(TZ)
    today = args.today or now.date()
    count = generate(args.out, today, now)
    customer = sum(not t.noise for t in THREADS)
    print(f"wrote {count} files ({customer} customer threads) to {args.out}, up to {today}")


if __name__ == "__main__":
    main()
