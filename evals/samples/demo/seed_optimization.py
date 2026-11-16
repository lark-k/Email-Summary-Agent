"""Add Improvement Center test data on top of the demo loaded by `load_demo.py`.

    python evals/samples/demo/seed_optimization.py

Run it from anywhere on the host with the stack up; it needs only the standard library and
calls no model. Annotations go through the console API, so isolation, example generation,
case freezing and candidate rebuilds behave as they do for an administrator. Steps:

1. Confirm the true category of 22 conversations as held-out evaluation cases.
2. Correct three discount questions from inquiry to quote_new and confirm them as examples,
   which mines a pending inquiry/quote_new distinction.
3. Mark the three CloudMetrics newsletters as marketing and confirm them as examples, which
   mines a domain block; accept it, so the candidate gets a filter entry to revoke.
4. Leave three corrections waiting for a purpose.
5. Date every classification back to the mail it answers, and the seeded corrections a few
   hours later, so the weekly trend spans the demo's weeks instead of the load time.

Running it again skips what already exists. Evaluations and reprocessing are left to the
console, because they call the configured model.
"""

import json
import sys
import urllib.error

from load_demo import ADMIN, Console, compose, psql, step

EVAL_CASES = {
    "关于采购 50 套桌面版的报价": "quote_new",
    "Account locked after too many login attempts": "tech_support_reset",
    "新购 10 套桌面版的发票": "invoice_new",
    "Free trial for our design team": "free_trial_new",
    "激活码提示已被使用": "tech_support_activation",
    "Demo of the admin console for our IT team": "demo",
    "iOS app crashes when opening shared folders": "tech_support_others_app",
    "Invoice for extending our license until 2027": "invoice_extend",
    "桌面版导出 PDF 中文乱码": "tech_support_others_desktop",
    "企业版 SSO 对接医院统一认证": "tech_support_others_enterprise",
    "Quote for 120 Enterprise seats": "quote_new",
    "申请企业版 30 天试用": "free_trial_new",
    "Invoice for PO-88214": "invoice_new",
    "希望安排一次线上演示给院领导": "demo",
    "Activation fails on offline machines": "tech_support_activation",
    "咨询数据存储位置和合规问题": "inquiry",
    "Desktop app very slow after update 6.2": "tech_support_others_desktop",
    "续费合同已盖章，请开发票": "invoice_extend",
    "Quote for 40 Professional licenses": "quote_new",
    "管理员密码忘记了，申请重置": "tech_support_reset",
    "Demo for our finance team": "demo",
    "iPad 上文件同步失败": "tech_support_others_app",
}
DISCOUNT_QUESTIONS = (
    "咨询：是否支持 Mac，有没有设计院所优惠",
    "Question about reseller discounts",
    "Do you offer a nonprofit discount?",
)
DISCOUNT_REASON = "询价和折扣问题按新购报价跟进"
NEWSLETTER_SENDER = "news@cloudmetrics.example"
NEWSLETTER_DOMAIN = "cloudmetrics.example"
# (subject, stage, field, value, reason)
PENDING = (
    ("上次说的事情", "classification", "category", "quote_extend", "郑凯在跟进续费加购的报价"),
    ("诚邀参加 2026 企业数字化转型峰会", "filtering", "is_marketing", True, "会议推广邮件"),
    ("Trial of the mobile module", "priority", "priority", "high", "Litware 正在评估扩大采购"),
)
TREND_SQL = """
UPDATE classification c
SET created_at = t.answered + interval '10 minutes'
FROM (
    SELECT t.id, coalesce(t.last_customer_message_at, max(m.internal_date)) AS answered
    FROM thread t JOIN message m ON m.thread_id = t.id
    GROUP BY t.id
) t
WHERE t.id = c.thread_id AND c.created_at > t.answered + interval '10 minutes';
UPDATE annotation a
SET created_at = least(c.created_at + interval '6 hours', now() - interval '5 minutes')
FROM classification c
WHERE c.thread_id = a.thread_id AND a.id IN ({ids});
"""


class Seeder:
    def __init__(self, console: Console) -> None:
        self.console = console
        self.annotation_ids: list[int] = []
        self.skipped = 0

    def call(self, method: str, path: str, body: object = None) -> object | None:
        try:
            return self.console.call(method, path, body)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            print(f"    {method} {path}: {exc.code} {detail}", flush=True)
            return None

    def annotate(
        self, thread_id: int, stage: str, field: str, value: object, reason: str
    ) -> dict | None:
        """An existing active annotation with the same value is reused."""
        page = self.console.call("GET", f"/api/threads/{thread_id}/annotations?page_size=100")
        for row in page["items"]:
            if row["status"] == "active" and row["field"] == field and row["new_value"] == value:
                self.skipped += 1
                return row
        body = {"stage": stage, "field": field, "value": value, "reason": reason}
        row = self.call("POST", f"/api/threads/{thread_id}/annotations", body)
        if row is not None:
            self.annotation_ids.append(row["id"])
        return row

    def confirm(self, annotation: dict | None, purpose: str) -> bool:
        if annotation is None:
            return False
        if annotation["confirmation_status"] == "confirmed":
            return annotation["purpose"] == purpose
        path = f"/api/annotations/{annotation['id']}/confirm"
        return self.call("POST", path, {"purpose": purpose}) is not None


def threads(database: str, user: str) -> tuple[dict[str, int], list[int]]:
    """Thread ids by subject, and the newsletter threads by sender."""
    rows = psql(
        "SELECT t.id || chr(31) || coalesce(t.subject, '') || chr(31) || "
        "string_agg(DISTINCT m.from_address, ',') "
        "FROM thread t JOIN message m ON m.thread_id = t.id GROUP BY t.id ORDER BY t.id",
        database,
        user,
    )
    by_subject: dict[str, int] = {}
    newsletters: list[int] = []
    for line in rows.splitlines():
        if not line.strip():
            continue
        thread_id, subject, senders = line.split("\x1f")
        by_subject.setdefault(subject, int(thread_id))
        if NEWSLETTER_SENDER in senders.split(","):
            newsletters.append(int(thread_id))
    return by_subject, newsletters


def find(by_subject: dict[str, int], subject: str) -> int | None:
    thread_id = by_subject.get(subject)
    if thread_id is None:
        print(f"    not found, skipped: {subject}")
    return thread_id


def seed_eval_cases(seeder: Seeder, by_subject: dict[str, int]) -> int:
    confirmed = 0
    for subject, category in EVAL_CASES.items():
        thread_id = find(by_subject, subject)
        if thread_id is None:
            continue
        row = seeder.annotate(
            thread_id, "classification", "category", category, "评测用例：确认分类"
        )
        confirmed += seeder.confirm(row, "eval_case")
    return confirmed


def seed_examples(seeder: Seeder, by_subject: dict[str, int], newsletters: list[int]) -> int:
    confirmed = 0
    for subject in DISCOUNT_QUESTIONS:
        thread_id = find(by_subject, subject)
        if thread_id is None:
            continue
        row = seeder.annotate(thread_id, "classification", "category", "quote_new", DISCOUNT_REASON)
        confirmed += seeder.confirm(row, "example")
    for thread_id in newsletters:
        row = seeder.annotate(thread_id, "filtering", "is_marketing", True, "CloudMetrics 营销邮件")
        confirmed += seeder.confirm(row, "example")
    return confirmed


def seed_pending(seeder: Seeder, by_subject: dict[str, int]) -> int:
    created = 0
    for subject, stage, field, value, reason in PENDING:
        thread_id = find(by_subject, subject)
        if thread_id is not None and seeder.annotate(thread_id, stage, field, value, reason):
            created += 1
    return created


def accept_newsletter_block(seeder: Seeder) -> str:
    page = seeder.console.call("GET", "/api/suggestions?kind=domain_filter&page_size=100")
    for row in page["items"]:
        if row["payload"].get("value") != NEWSLETTER_DOMAIN:
            continue
        if row["status"] != "pending":
            return f"#{row['id']} already {row['status']}"
        body = {"note": "CloudMetrics 只发营销邮件"}
        if seeder.call("POST", f"/api/suggestions/{row['id']}/accept", body) is None:
            return f"#{row['id']} could not be accepted"
        return f"#{row['id']} accepted"
    return "not mined"


def main() -> None:
    database, user = compose(
        "exec", "-T", "postgres", "printenv", "POSTGRES_DB", "POSTGRES_USER", capture=True
    ).split()
    by_subject, newsletters = threads(database, user)
    if not by_subject:
        sys.exit("no threads; load the demo first with evals/samples/demo/load_demo.py")
    host_port = compose("port", "api", "8000", capture=True).strip().splitlines()[-1]
    seeder = Seeder(Console(f"http://{host_port.replace('0.0.0.0', '127.0.0.1')}"))

    step("Confirming held-out evaluation cases")
    print(f"    {seed_eval_cases(seeder, by_subject)}/{len(EVAL_CASES)} confirmed")
    step("Confirming examples: discount questions and CloudMetrics newsletters")
    total = len(DISCOUNT_QUESTIONS) + len(newsletters)
    print(f"    {seed_examples(seeder, by_subject, newsletters)}/{total} confirmed")
    step("Leaving corrections that wait for a purpose")
    print(f"    {seed_pending(seeder, by_subject)}/{len(PENDING)} waiting")

    step("Dating classifications and the seeded corrections back to their mail")
    ids = ",".join(str(i) for i in seeder.annotation_ids) or "NULL"
    psql(TREND_SQL.format(ids=ids), database, user)

    step("Mining suggestions")
    counts = seeder.call("POST", "/api/suggestions/mine")
    print(f"    {json.dumps(counts)}")
    print(f"    {NEWSLETTER_DOMAIN} block: {accept_newsletter_block(seeder)}")

    step("Done")
    rows = psql(
        "SELECT 'annotations waiting ' || count(*) FROM annotation "
        "WHERE status = 'active' AND confirmation_status = 'pending' UNION ALL "
        "SELECT 'evaluation cases ' || count(*) FROM eval_case UNION ALL "
        "SELECT 'examples ' || count(*) FROM example UNION ALL "
        "SELECT 'suggestions ' || string_agg(s, ', ') FROM (SELECT status || ' ' || count(*) "
        "AS s FROM suggestion GROUP BY status ORDER BY status) s UNION ALL "
        "SELECT 'candidate ' || coalesce(candidate_id::text, '-') FROM config_state",
        database,
        user,
    )
    for row in rows.strip().splitlines():
        print(f"    {row}")
    print(f"    {seeder.skipped} annotations already existed")
    web = compose("port", "web", "80", capture=True).strip().splitlines()[-1]
    print(f"\nImprovement Center: http://{web.replace('0.0.0.0', 'localhost')}/optimization")
    print(f"Sign in as {ADMIN}")


if __name__ == "__main__":
    main()
