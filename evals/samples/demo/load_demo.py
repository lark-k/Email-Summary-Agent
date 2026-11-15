"""Load the demo data into the docker compose stack, replacing its database.

    python evals/samples/demo/load_demo.py [--today YYYY-MM-DD] [--model openai|fake] [--yes]

Run it from anywhere on the host with Docker running; it drives `docker compose` in the
repository root and needs only the standard library. Steps:

1. Generate the mail with `generate.py`, dated up to `--today` (default today).
2. Drop and recreate the application database; the test database is left alone.
3. Register the groups, users and category priorities, then take the first config
   snapshot while importing. Processing settings are pinned in that snapshot, so the
   model, company domain, ad lists and boost rules are passed only to that import.
4. Start the stack and wait until the worker has classified every thread.
5. Add recipient rules, send the daily digests of the last three days and last week's
   weekly digest, and copy the outbox to `evals/samples/demo/outbox`.

`--model openai` (default) classifies with the model in `.env` and needs `LLM_API_KEY`
there; `--model fake` uses the keyword rules and works offline.
"""

import argparse
import json
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta
from http.cookiejar import CookieJar
from pathlib import Path

from generate import GROUPS, OUT, TZ, generate

ROOT = Path(__file__).resolve().parents[3]
OUTBOX = Path(__file__).with_name("outbox")
CONTAINER_MAIL = "/samples/demo/mail"
ADMIN = "ke.liang@doublebridge.com"
CLASSIFY_TIMEOUT_SECONDS = 15 * 60

GROUP_NAMES = {
    "sales@example.com": "销售组",
    "support@example.com": "技术支持组",
    "billing@example.com": "财务组",
}
USERS = [
    (ADMIN, "admin", "梁科"),
    ("manager@example.com", "viewer", "部门经理"),
]
# Sales opportunities first, general questions last; the rest stays medium.
PRIORITIES = {
    "quote_new": "high",
    "quote_extend": "high",
    "demo": "high",
    "inquiry": "low",
}
# Pinned in the first config snapshot; see the module docstring.
SNAPSHOT_ENV = {
    "COMPANY_DOMAINS": "example.com",
    "DIGEST_SENDER": "digest-agent@example.com",
    "BLOCKED_DOMAINS": "promo-blast.example",
    "BLOCKED_SENDERS": "newsletter@deals.example",
    "BLOCKED_KEYWORDS": "限时特惠,Limited time offer",
    "ALLOWED_DOMAINS": "",
    "ALLOWED_SENDERS": "",
    # A customer chasing an answer, or a key account, raises the category default a level.
    "PRIORITY_BOOST_ENABLED": "true",
    "PRIORITY_BOOST_SIGNALS": "follow_up",
    "PRIORITY_BOOST_DOMAINS": "globex.example,hengda.example",
}
RECIPIENT_RULES = [
    {
        "name": "管理层日报",
        "period": "daily",
        "recipients": ["manager@example.com", "ceo@example.com"],
        "language": "zh-CN",
    },
    {
        "name": "销售组日报",
        "period": "daily",
        "group": "sales@example.com",
        "recipients": ["sales-team@example.com"],
        "language": "zh-CN",
        "skip_if_empty": True,
    },
    {
        "name": "Support daily (EN)",
        "period": "daily",
        "group": "support@example.com",
        "recipients": ["support-lead@example.com"],
        "language": "en",
        "skip_if_empty": True,
    },
    {
        "name": "管理层周报",
        "period": "weekly",
        "recipients": ["manager@example.com", "ceo@example.com"],
        "language": "zh-CN",
    },
]

PENDING_SCRIPT = """
from app.core.config import get_settings
from app.core.db import create_db_engine, create_session_factory, session_scope
from app.pipeline.classify import threads_to_classify
from sqlalchemy import text
engine = create_db_engine(get_settings().database_url)
with session_scope(create_session_factory(engine)) as s:
    run = s.execute(text(
        "select status, error_code, started_at > (select max(finished_at) from job_run "
        "where job_name = 'sync' and status = 'succeeded') as after_sync "
        "from job_run where job_name = 'classify' order by id desc limit 1")).first()
    status = run.status if run else "-"
    if status == "succeeded" and not run.after_sync:
        status = "before_sync"
    print(len(threads_to_classify(s)), status, run.error_code if run else "-")
"""


def compose(*args: str, capture: bool = False, stdin: str | None = None) -> str:
    result = subprocess.run(
        ["docker", "compose", *args],
        cwd=ROOT,
        input=stdin,
        text=True,
        encoding="utf-8",
        capture_output=capture,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip() if capture else ""
        sys.exit(f"docker compose {' '.join(args[:3])} failed ({result.returncode}) {detail}")
    return result.stdout if capture else ""


def psql(sql: str, database: str, user: str) -> str:
    return compose(
        "exec", "-T", "postgres", "psql", "-U", user, "-d", database, "-v", "ON_ERROR_STOP=1",
        "-qtAc", sql, capture=True,
    )  # fmt: skip


def step(text: str) -> None:
    print(f"\n==> {text}", flush=True)


def check_model(model: str) -> None:
    if model != "openai":
        return
    out = compose(
        "run", "--rm", "--no-deps", "api", "python", "-c",
        "from app.core.config import get_settings; print(bool(get_settings().llm_api_key))",
        capture=True,
    )  # fmt: skip
    if out.strip().splitlines()[-1] != "True":
        sys.exit("LLM_API_KEY is not set in .env; set it or run with --model fake")


def reset_database() -> tuple[str, str]:
    compose("up", "-d", "--wait", "postgres")
    database, user = compose(
        "exec", "-T", "postgres", "printenv", "POSTGRES_DB", "POSTGRES_USER", capture=True
    ).split()
    compose("stop", "web", "worker", "api")
    psql(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)', "postgres", user)
    psql(f'CREATE DATABASE "{database}" OWNER "{user}"', "postgres", user)
    compose("run", "--rm", "migrate")
    return database, user


def register(database: str, user: str) -> None:
    commands = [
        f"email-digest groups add {address} --list-id {GROUPS[address][0]} --name '{name}'"
        for address, name in GROUP_NAMES.items()
    ]
    commands += [
        f"email-digest users add {email} --role {role} --name '{name}'"
        for email, role, name in USERS
    ]
    compose("run", "--rm", "--no-deps", "api", "sh", "-c", " && ".join(commands))
    for code, priority in PRIORITIES.items():
        psql(
            f"UPDATE priority_rule SET priority = '{priority}' FROM category "
            f"WHERE category.id = priority_rule.category_id AND category.code = '{code}'",
            database,
            user,
        )


def import_mail(model: str) -> None:
    env = {"LLM_PROVIDER": model, **SNAPSHOT_ENV}
    flags = [arg for name, value in env.items() for arg in ("-e", f"{name}={value}")]
    compose("run", "--rm", "--no-deps", *flags, "api", "email-digest", "import", CONTAINER_MAIL)


def wait_for_classification() -> None:
    deadline = time.monotonic() + CLASSIFY_TIMEOUT_SECONDS
    last = None
    while time.monotonic() < deadline:
        time.sleep(10)
        out = compose("exec", "-T", "api", "python", "-", capture=True, stdin=PENDING_SCRIPT)
        pending, status, error = out.split()[-3:]
        if pending != last:
            print(f"    {pending} threads waiting for classification", flush=True)
            last = pending
        if status == "failed":
            print(f"    the last classify run failed ({error}); the worker retries", flush=True)
        if pending == "0" and status == "succeeded":
            return
    sys.exit("classification did not finish; check `docker compose logs worker`")


class Console:
    def __init__(self, base: str) -> None:
        self.base = base
        cookies = urllib.request.HTTPCookieProcessor(CookieJar())
        self.opener = urllib.request.build_opener(cookies)
        self.call("POST", "/api/auth/login", {"email": ADMIN})

    def call(self, method: str, path: str, body: object = None) -> object:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.base + path, data=data, method=method, headers={"Content-Type": "application/json"}
        )
        with self.opener.open(request, timeout=30) as response:
            return json.loads(response.read() or b"null")


def add_recipient_rules() -> None:
    host_port = compose("port", "api", "8000", capture=True).strip().splitlines()[-1]
    console = Console(f"http://{host_port}")
    groups = {g["address"]: g["id"] for g in console.call("GET", "/api/settings/groups")}
    for rule in RECIPIENT_RULES:
        body = {k: v for k, v in rule.items() if k != "group"}
        if "group" in rule:
            body["group_id"] = groups[rule["group"]]
        console.call("POST", "/api/settings/recipient-rules", body)
        print(f"    {rule['name']}: {', '.join(rule['recipients'])}")


def send_digests(today: date) -> None:
    for days in (3, 2, 1):
        day = (today - timedelta(days=days)).isoformat()
        compose("exec", "-T", "api", "email-digest", "send", "daily", "--date", day)
    monday = today - timedelta(days=today.weekday() + 7)
    compose("exec", "-T", "api", "email-digest", "send", "weekly", "--date", monday.isoformat())
    shutil.rmtree(OUTBOX, ignore_errors=True)
    compose("cp", "api:/data/outbox", str(OUTBOX))


def summary(database: str, user: str) -> None:
    rows = psql(
        "SELECT 'threads ' || count(*) FROM thread UNION ALL "
        "SELECT 'messages ' || count(*) FROM message UNION ALL "
        "SELECT 'excluded ' || count(*) FROM exclusion UNION ALL "
        "SELECT 'status ' || string_agg(s, ', ') FROM (SELECT status || ' ' || count(*) AS s "
        "FROM thread GROUP BY status ORDER BY status) t UNION ALL "
        "SELECT 'priority ' || string_agg(p, ', ') FROM (SELECT priority || ' ' || count(*) AS p "
        "FROM classification GROUP BY priority ORDER BY priority) c",
        database,
        user,
    )
    for row in rows.strip().splitlines():
        print(f"    {row}")
    web = compose("port", "web", "80", capture=True).strip().splitlines()[-1]
    print(f"\nConsole: http://{web.replace('0.0.0.0', 'localhost')}  (sign in as {ADMIN})")
    print(f"Digests sent with EMAIL_SENDER=file: {OUTBOX}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--today", type=date.fromisoformat, help="reference day, YYYY-MM-DD")
    parser.add_argument("--model", choices=("openai", "fake"), default="openai")
    parser.add_argument("--yes", action="store_true", help="do not ask before wiping")
    args = parser.parse_args()
    now = datetime.now(TZ)
    today = args.today or now.date()

    if not args.yes:
        answer = input("This replaces the stack's application database. Continue? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            sys.exit("cancelled")

    step(f"Generating mail up to {today}")
    print(f"    {generate(OUT, today, now)} files in {OUT}")
    step("Checking the model configuration")
    check_model(args.model)
    step("Recreating the database")
    database, user = reset_database()
    step("Registering groups, users and category priorities")
    register(database, user)
    step(f"Importing mail and pinning the first configuration (model: {args.model})")
    import_mail(args.model)
    step("Starting the stack")
    compose("up", "-d", "--wait")
    step("Waiting for the worker to clean and classify every thread")
    wait_for_classification()
    step("Adding recipient rules")
    add_recipient_rules()
    step("Sending the daily digests of the last three days and last week's weekly digest")
    send_digests(today)
    step("Done")
    summary(database, user)


if __name__ == "__main__":
    main()
