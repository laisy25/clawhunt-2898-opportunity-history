"""收集证据：真库版本、迁移后的 DDL、pytest 全量输出、HTTP 记录。

产物（全部 UTF-8 / LF）：
  evidence/pg-version.txt
  evidence/pg-ddl.sql
  evidence/tests.txt
  evidence/http-transcript.txt

用法：python scripts/collect_evidence.py
"""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EVIDENCE = REPO_ROOT / "evidence"
PG_HOST = os.environ.get("CRM_TEST_PG_HOST", "127.0.0.1")
PG_PORT = os.environ.get("CRM_TEST_PG_PORT", "55917")
PG_USER = os.environ.get("CRM_TEST_PG_USER", "postgres")
DEMO_DB = os.environ.get("CRM_DEMO_DB", "crm2898_demo")
PG_BIN = Path(os.environ.get(
    "CRM_PG_BIN",
    r"C:\Users\36315\Documents\deepseek-harness\default-workspace\_pg\ext\pgsql\bin",
))


def write(name: str, text: str) -> Path:
    path = EVIDENCE / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text if text.endswith("\n") else text + "\n")
    return path


def run(cmd: list[str], *, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, **(env or {})},
    )
    if result.returncode != 0:
        raise SystemExit(f"命令失败 {cmd}: {result.stderr[-2000:]}")
    return result.stdout


def pg_version() -> str:
    sql = (
        "select version() "
        "union all select 'server_encoding=' || current_setting('server_encoding') "
        "union all select 'datcollate=' || datcollate || ' datctype=' || datctype "
        "from pg_database where datname = current_database() "
        "union all select 'timezone=' || current_setting('TimeZone')"
    )
    out = run([
        str(PG_BIN / "psql.exe"), "-h", PG_HOST, "-p", PG_PORT, "-U", PG_USER,
        "-d", DEMO_DB, "-Atc", sql,
    ])
    header = f"-- PostgreSQL at {PG_HOST}:{PG_PORT} / database {DEMO_DB}\n"
    return header + out


def pg_ddl() -> str:
    out = run([
        str(PG_BIN / "pg_dump.exe"), "-h", PG_HOST, "-p", PG_PORT, "-U", PG_USER,
        "--schema-only", "--no-owner", "--no-privileges", "-d", DEMO_DB,
    ])
    # 只保留本单两张表与相关索引/约束的段落，避免把 alembic_version 等噪声带进证据
    lines = []
    keep = False
    for line in out.splitlines():
        if line.startswith("CREATE TABLE") or line.startswith("CREATE INDEX") \
                or line.startswith("CREATE UNIQUE INDEX") or line.startswith("ALTER TABLE ONLY"):
            keep = "crm_" in line
        if keep and line.strip():
            lines.append(line)
        if line.strip() == "":
            keep = False
    return "\n".join(lines)


def tests() -> str:
    env = {"CRM_TEST_PG_PORT": PG_PORT}
    out = run([sys.executable, "-m", "pytest"], env=env)
    return out


def http_demo() -> str:
    out = run([sys.executable, "scripts/http_demo.py"], env={"CRM_TEST_PG_PORT": PG_PORT})
    print(out.strip())
    return (EVIDENCE / "http-transcript.txt").read_text(encoding="utf-8")


def main() -> int:
    write("pg-version.txt", pg_version())
    write("pg-ddl.sql", pg_ddl())
    write("tests.txt", tests())
    http_demo()
    print("证据已写入 evidence/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
