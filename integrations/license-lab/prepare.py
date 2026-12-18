"""Prepare an isolated lab from a pinned License Server commit, ignoring local edits."""

import hashlib
import io
import os
import re
import secrets
import subprocess
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REPO = Path(os.environ.get("LICENSE_REPO", ROOT.parent / "license-server")).resolve()
REV = "23eedc686e505bf04325e17c806a44ffa24e7cfa"
LAB = HERE / ".lab"
SERVER = LAB / "LicenseServer"
SQL = SERVER / "sql" / "oracle"
RES = SERVER / "src/main/resources"


def source():
    files = [
        "LicenseAgent/src/license_agent",
        "LicenseAgent/requirements.txt",
        "LicenseServer/pom.xml",
        "LicenseServer/src/main/java",
        "LicenseServer/src/main/webapp",
        "LicenseServer/src/main/resources/application.properties",
        "LicenseServer/src/main/resources/version.properties",
        "LicenseServer/src/main/resources/mappers",
        "LicenseServer/src/main/resources/templates/*.html",
        "LicenseServer/sql/oracle/[1-5]*.sql",
    ]
    data = subprocess.check_output(["git", "-C", str(REPO), "archive", REV, *files])
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(LAB, filter="data")


def credentials():
    path = LAB / "env"
    if not path.exists():
        values = {
            "ORACLE_PASSWORD": "Lab" + secrets.token_hex(10),
            "SCHEMA_PASSWORD": "Lab" + secrets.token_hex(10),
            "LAB_ADMIN_PASSWORD": secrets.token_hex(10),
            "LAB_DES": secrets.token_hex(8),
            "LAB_RESET": secrets.token_hex(20),
            "AGENT_KEY": "dbls_" + secrets.token_hex(32),
            "BRIDGE_TOKEN": secrets.token_hex(32),
            "LAB_PG_PASSWORD": secrets.token_hex(24),
        }
        with path.open("x", encoding="ascii") as f:
            path.chmod(0o600)
            f.writelines(f"{k}={v}\n" for k, v in values.items())
    values = dict(line.split("=", 1) for line in path.read_text().splitlines() if line)
    if "LAB_REVIEW_PASSWORD" not in values:
        values["LAB_REVIEW_PASSWORD"] = secrets.token_hex(10)
        with path.open("a", encoding="ascii") as f:
            f.write("LAB_REVIEW_PASSWORD=" + values["LAB_REVIEW_PASSWORD"] + "\n")
    for name, key in [("reviewer", "LAB_REVIEW_PASSWORD"), ("administrator", "LAB_ADMIN_PASSWORD")]:
        secret = LAB / (name + ".txt")
        secret.write_text(values[key] + "\n", encoding="ascii")
        secret.chmod(0o600)
    return values


def settings():
    # No source JDBC, mail, or private key settings enter the build.
    target = RES / "application.properties"
    text = target.read_text(encoding="latin1")
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip()
        and not line.strip().startswith(
            (
                "#",
                "!",
                "logging.",
                "license-server.rsa.",
                "license-server.des.key",
                "license-server.reset.secret",
            )
        )
    ]
    lines.extend(
        [
            "license-server.rsa.type=default",
            "license-server.rsa.keySize=2048",
            "license-server.des.key=${LAB_DES}",
            "license-server.reset.secret.key=${LAB_RESET}",
            "logging.level.root=WARN",
            "spring.main.banner-mode=off",
        ]
    )
    target.write_text("\n".join(lines) + "\n", encoding="latin1")
    (RES / "jdbc.properties").write_text(
        "jdbc.decrypt=false\njdbc.validation-query=SELECT 1 FROM DUAL\n"
        "jdbc.driver-class-name=oracle.jdbc.OracleDriver\n"
        "jdbc.url=jdbc:oracle:thin:@//oracle:1521/XEPDB1\njdbc.username=LICENSE_DB\n"
        "jdbc.password=${SCHEMA_PASSWORD}\n",
        encoding="ascii",
    )
    (RES / "mail-settings.properties").write_text(
        "license-server.config.decrypt=false\n"
        "license-server.mail.smtp-ssl-protocols=TLSv1.2\n"
        "license-server.mail.host=127.0.0.1\nlicense-server.mail.port=1\n"
        "license-server.mail.username=disabled@example.test\n"
        "license-server.mail.password=disabled\n"
        "license-server.mail.starttls.enable=false\nlicense-server.mail.smtp-auth=false\n"
        "license-server.mail.transport-protocol=smtp\nlicense-server.mail.store-protocol=pop3\n"
        "license-server.mail.default-encoding=UTF-8\nlicense-server.mail-task.cron.express=-\n"
        "license-server.notice.use-db-template=false\nlicense-server.notice.server.create=false\n"
        "license-server.notice.server.update=false\nlicense-server.notice.desktop.create=false\n"
        "license-server.notice.desktop.update=false\n",
        encoding="ascii",
    )


def initialize(env):
    sql = [
        "whenever sqlerror exit failure rollback",
        "set define off echo off sqlblanklines on",
        "alter session set container=XEPDB1;",
    ]
    for i in range(1, 6):
        (src,) = SQL.glob(f"{i}.*.sql")
        data = src.read_text(encoding="utf-8-sig")
        if i == 1:
            data, n = re.subn(
                r"(?im)^(\s*IDENTIFIED BY )\S+", r'\g<1>"' + env["SCHEMA_PASSWORD"] + '"', data
            )
            assert n == 1
            data += "\nalter session set current_schema=LICENSE_DB;"
        if i == 2:
            # The legacy web login uses this format. Generate a lab-only password.
            digest = hashlib.md5(
                env["LAB_ADMIN_PASSWORD"].encode(), usedforsecurity=False
            ).hexdigest()
            data, n = re.subn(
                r"(?is)(INSERT INTO TB_USER .*?VALUES\s*\(\s*'[^']+',\s*'[^']+',)"
                r"\s*'[^']*',\s*'[a-f0-9]{32}'",
                r"\g<1> 'admin@example.test', '" + digest + "'",
                data,
            )
            assert n == 1, "Check the upstream administrator seed"
        if i == 5:
            # Never import outbound mail, remote key services or file system settings.
            data = "\n".join(
                line for line in data.splitlines() if "INSERT INTO TB_CONFIG" not in line.upper()
            )
        sql.append(data)
    token = env["AGENT_KEY"]
    scopes = "customers:read,licenses:read,licenses:write,serials:read,serials:reset,audit:read"
    sql.append(
        "insert into tb_api_key (id,name,key_prefix,key_hash,scopes,is_active,created_by) "
        f"values ('lab-agent','agent-lab','{token[:12]}',"
        f"'{hashlib.sha256(token.encode()).hexdigest()}','{scopes}',1,'lab');"
    )
    sql.append((HERE / "seed.sql").read_text(encoding="utf8"))
    sql.append("commit;\nexit success;")
    out = LAB / "init"
    out.mkdir(exist_ok=True)
    (out / "01-lab.sql").write_text("\n".join(sql), encoding="utf8", newline="\n")


if __name__ == "__main__":
    LAB.mkdir(exist_ok=True, mode=0o700)
    source()
    settings()
    initialize(credentials())
    print(f"Prepared isolated lab from license-server {REV[:8]}. Local credentials in .lab/env.")
