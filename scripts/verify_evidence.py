"""证据自检：把 evidence/ 与实现/接口契约逐项对齐，防止证据与代码脱节。

用法：python scripts/verify_evidence.py
退出码 0 表示全部通过；任何一项不符都非 0。
"""

from __future__ import annotations

import io
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EVIDENCE = REPO_ROOT / "evidence"

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, ok, detail))


def read(name: str) -> str:
    path = EVIDENCE / name
    if not path.exists():
        check(f"{name} 存在", False, "缺失")
        return ""
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        check(f"{name} 编码", False, "UTF-16")
        return ""
    return raw.decode("utf-8").lstrip("\ufeff")


def main() -> int:
    tests = read("tests.txt")
    check("tests.txt 为 UTF-8", bool(tests))
    lines = [line for line in tests.splitlines() if line.strip()]
    last = lines[-1] if lines else ""
    passed = re.search(r"(\d+) passed", last)
    check("tests.txt 末行是 pytest 汇总", bool(passed), last[:120])
    check("用例全部通过（无 failed）", "failed" not in last and "error" not in last.lower(), last[:120])
    check("用例数量 ≥ 100", bool(passed) and int(passed.group(1)) >= 100,
          f"{passed.group(1) if passed else '-'} passed")

    transcript = read("http-transcript.txt")
    check("HTTP 记录 5 段阶段历程", transcript.count('"stage": "discovery"') >= 1
          and "discovery -> proposal -> negotiation -> proposal -> won" in transcript)
    check("阶段数 5", "阶段数: 5" in transcript)
    check("金额 120000 significant=true",
          '"significant": true' in transcript and "120000" in transcript)
    check("金额 119999 significant=false",
          '"significant": false' in transcript and "119999" in transcript)
    check("当前段 left_at 为 null", '"left_at": null' in transcript)
    check("X-As-Of 头随冻结时钟推进",
          '"x-as-of": "2026-03-15T09:00:00Z"' in transcript
          and '"x-as-of": "2026-03-18T09:00:00Z"' in transcript)
    check("游标分页有 next_cursor", "cursor=eyJ0Ijoi" in transcript)
    check("超限 limit 返回 422", "HTTP 422" in transcript)
    check("无权限返回 403", "HTTP 403" in transcript)
    check("跨组织返回 404", "HTTP 404" in transcript)
    check("合并两条历史共用 operation_id",
          "合并 operation_id（两条历史共用）" in transcript)

    ddl = read("pg-ddl.sql")
    check("DDL 含 crm_opportunity", "CREATE TABLE public.crm_opportunity" in ddl)
    check("DDL 含 crm_change_log", "CREATE TABLE public.crm_change_log" in ddl)
    check("DDL 含 DESC 游标索引", "created_at DESC" in ddl and "ix_crm_change_log_object_time" in ddl)
    check("DDL 含部分唯一索引", "uq_crm_change_log_operation" in ddl
          and "operation_id IS NOT NULL" in ddl)
    check("DDL 含金额非负约束", "ck_crm_opportunity_amount_non_negative" in ddl)

    version = read("pg-version.txt")
    check("证据来自 PostgreSQL 16", "PostgreSQL 16" in version, version.splitlines()[-1][:80]
          if version else "缺失")
    check("服务端编码 UTF8", "UTF8" in version)

    total = len(CHECKS)
    ok_count = sum(1 for _, ok, _ in CHECKS if ok)
    for name, ok, detail in CHECKS:
        print(f"{'PASS' if ok else 'FAIL'}  {name}{('  — ' + detail) if detail else ''}")
    print(f"\n{ok_count}/{total} 项通过")
    return 0 if ok_count == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
