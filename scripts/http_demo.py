"""真实 HTTP 记录：起一个真的 uvicorn（真 PostgreSQL 库），按顺序打接口并写 transcript。

时钟用可逐步推进的 StepClock（HTTP 层验证「冻结时间推进 → days_in_stage 同步」），
这样记录里能看到 days_in_stage 随日期变化，而不是全是 0。

用法：python scripts/http_demo.py [输出文件]
"""

from __future__ import annotations

import io
import json
import os
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import psycopg
import uvicorn
from alembic import command
from alembic.config import Config

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.config import Settings  # noqa: E402
from app.db import build_session_factory, create_engine_from_url  # noqa: E402
from app.iam import StubIamProvider  # noqa: E402
from app.main import create_app  # noqa: E402

PG_HOST = os.environ.get("CRM_TEST_PG_HOST", "127.0.0.1")
PG_PORT = int(os.environ.get("CRM_TEST_PG_PORT", "55917"))
PG_USER = os.environ.get("CRM_TEST_PG_USER", "postgres")
DEMO_DB = os.environ.get("CRM_DEMO_DB", "crm2898_demo")
DEMO_URL = f"postgresql+psycopg://{PG_USER}@{PG_HOST}:{PG_PORT}/{DEMO_DB}"
HTTP_PORT = int(os.environ.get("CRM_DEMO_PORT", "55918"))
BASE = f"http://127.0.0.1:{HTTP_PORT}"
ORG_ID = "11111111-1111-1111-1111-111111111111"
SITE_ID = "22222222-2222-2222-2222-222222222222"
OTHER_ORG = "33333333-3333-3333-3333-333333333333"
T0 = datetime(2026, 3, 1, 9, 0, 0, tzinfo=timezone.utc)


class StepClock:
    """可手动推进的时钟：演示「冻结时间」下阶段停留天数的计算。"""

    def __init__(self, at: datetime) -> None:
        self._at = at

    def now(self) -> datetime:
        return self._at

    def advance(self, *, days: float = 0, hours: float = 0) -> None:
        self._at = self._at + timedelta(days=days, hours=hours)


def recreate_database() -> None:
    with psycopg.connect(
        dbname="postgres", autocommit=True, host=PG_HOST, port=PG_PORT, user=PG_USER
    ) as admin, admin.cursor() as cur:
        cur.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
            (DEMO_DB,),
        )
        cur.execute(f'DROP DATABASE IF EXISTS "{DEMO_DB}"')
        cur.execute(f'CREATE DATABASE "{DEMO_DB}"')


def migrate() -> None:
    os.environ["CRM_DATABASE_URL"] = DEMO_URL
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    command.upgrade(config, "head")


class Transcript:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def add(self, text: str = "") -> None:
        self.lines.append(text)

    def request(self, method: str, path: str, *, body=None, headers=None) -> None:
        self.add(f"### {method} {path}")
        if body is not None:
            self.add("request body: " + json.dumps(body, ensure_ascii=False))
        if headers:
            shown = {k: v for k, v in headers.items() if k.startswith("X-")}
            if shown:
                self.add("request headers: " + json.dumps(shown, ensure_ascii=False))

    def response(self, method: str, path: str, response: httpx.Response) -> None:
        self.add(f"HTTP {response.status_code}  <- {method} {path}")
        interesting = {
            key: value
            for key, value in response.headers.items()
            if key.lower() in {"x-as-of", "content-type"}
        }
        if interesting:
            self.add("response headers: " + json.dumps(interesting, ensure_ascii=False))
        try:
            self.add(json.dumps(response.json(), ensure_ascii=False, indent=2))
        except json.JSONDecodeError:
            self.add(response.text)
        self.add()


def call(client: httpx.Client, transcript: Transcript, method: str, path: str, **kwargs):
    body = kwargs.get("json")
    transcript.request(method, path, body=body, headers=kwargs.get("headers"))
    response = client.request(method, BASE + path, **kwargs)
    transcript.response(method, path, response)
    return response


def main() -> int:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO_ROOT / "evidence" / "http-transcript.txt"
    recreate_database()
    migrate()

    clock = StepClock(T0)
    settings = Settings(
        database_url=DEMO_URL,
        default_org_id=uuid.UUID(ORG_ID),
        default_site_id=uuid.UUID(SITE_ID),
        default_actor="tester",
        iam_default_permissions=("crm.opportunity.read", "crm.opportunity.write"),
        history_page_default=20,
        history_page_max=100,
        statement_timeout_ms=8000,
        demo_endpoints_enabled=True,
    )
    engine = create_engine_from_url(DEMO_URL)
    factory = build_session_factory(engine)
    app = create_app(
        settings=settings,
        session_factory=factory,
        clock=clock,
        permission_provider=StubIamProvider(
            grants={
                actor: {"crm.opportunity.read", "crm.opportunity.write"}
                for actor in ("tester", "bob", "carol", "dave")
            }
        ),
    )

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=HTTP_PORT,
                                           log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    if not server.started:
        print("uvicorn 未能启动", file=sys.stderr)
        return 1

    transcript = Transcript()
    transcript.add("CRM 商机变更历史 / 阶段历程 —— 真实 HTTP 记录")
    transcript.add(f"服务: uvicorn {BASE}")
    transcript.add(f"数据库: PostgreSQL {PG_HOST}:{PG_PORT}/{DEMO_DB}（Alembic 迁移后的真库）")
    transcript.add(f"冻结时钟起点: {T0.isoformat()}")
    transcript.add("")

    headers = {"X-Actor": "tester"}
    try:
        with httpx.Client(trust_env=False, timeout=15.0) as client:
            created = call(
                client, transcript, "POST", "/api/crm/opportunities",
                headers=headers,
                json={
                    "name": "星海科技 2026 年度会员空间",
                    "stage": "discovery",
                    "win_probability": 20,
                    "expected_first_year_amount_fen": 100000,
                    "membership_tier": "gold",
                    "space_type": "independent_office",
                    "seats_needed": 12,
                    "area_sqm": 180.5,
                    "expected_move_in_date": "2026-06-01",
                    "expected_close_date": "2026-05-15",
                    "reason": "招商线索转入",
                },
            )
            opportunity_id = created.json()["id"]

            steps = [
                (2, "proposal", "需求确认，进入方案", "bob"),
                (5, "negotiation", "方案通过，进入商务谈判", "carol"),
                (9, "proposal", "客户要求补充会员权益，退回方案", "bob"),
                (14, "won", "签约并付款", "dave"),
            ]
            previous_day = 0
            for day, stage, reason, actor in steps:
                clock.advance(days=day - previous_day)
                previous_day = day
                call(
                    client, transcript, "PATCH", f"/api/crm/opportunities/{opportunity_id}",
                    headers={"X-Actor": actor},
                    json={"stage": stage, "reason": reason},
                )

            call(client, transcript, "GET",
                 f"/api/crm/opportunities/{opportunity_id}/stage-history", headers=headers)

            clock.advance(days=3)  # 进入 won 之后再过 3 天
            call(client, transcript, "GET",
                 f"/api/crm/opportunities/{opportunity_id}/stage-history", headers=headers)

            # 金额显著性：100000 → 120000（≥20%，significant=true）
            call(
                client, transcript, "PATCH", f"/api/crm/opportunities/{opportunity_id}",
                headers={"X-Actor": "dave"},
                json={"expected_first_year_amount_fen": 120000, "reason": "客户追加上限"},
            )
            # 120000 → 119999：仅差 1 分，不标记
            call(
                client, transcript, "PATCH", f"/api/crm/opportunities/{opportunity_id}",
                headers={"X-Actor": "dave"},
                json={"expected_first_year_amount_fen": 119999, "reason": "汇率取整"},
            )
            call(client, transcript, "GET",
                 f"/api/crm/opportunities/{opportunity_id}/history?limit=3", headers=headers)

            first_page = client.get(
                BASE + f"/api/crm/opportunities/{opportunity_id}/history",
                params={"limit": 3},
                headers=headers,
            ).json()
            cursor = first_page["next_cursor"]
            cursor_query = "" if not cursor else f"&cursor={cursor}"
            call(client, transcript, "GET",
                 f"/api/crm/opportunities/{opportunity_id}/history?limit=3{cursor_query}",
                 headers=headers)

            call(client, transcript, "GET",
                 f"/api/crm/opportunities/{opportunity_id}/history?limit=101", headers=headers)
            call(client, transcript, "GET",
                 f"/api/crm/opportunities/{opportunity_id}/history",
                 headers={"X-Actor": "guest", "X-Actor-Permissions": "crm.other"})
            call(client, transcript, "GET",
                 f"/api/crm/opportunities/{opportunity_id}/stage-history",
                 headers={"X-Org-Id": OTHER_ORG, "X-Actor": "tester"})

            # 合并：主记录与被合并记录各写一条，共用 operation_id
            duplicate = call(
                client, transcript, "POST", "/api/crm/opportunities",
                headers=headers,
                json={"name": "星海科技（重复录入）", "stage": "proposal",
                      "expected_first_year_amount_fen": 50000},
            ).json()
            merged = call(
                client, transcript, "POST",
                f"/api/crm/opportunities/{opportunity_id}/merge",
                headers=headers,
                json={"merged_opportunity_id": duplicate["id"], "reason": "同一客户重复录入"},
            ).json()
            call(client, transcript, "GET",
                 f"/api/crm/opportunities/{duplicate['id']}/history?limit=1", headers=headers)
            call(client, transcript, "GET",
                 f"/api/crm/opportunities/{opportunity_id}/history?limit=1", headers=headers)
            transcript.add("合并 operation_id（两条历史共用）: " + merged["operation_id"])
            transcript.add("")

            final = call(client, transcript, "GET",
                         f"/api/crm/opportunities/{opportunity_id}/stage-history", headers=headers)
            transcript.add(f"阶段数: {len(final.json())}")
            transcript.add("阶段顺序: " + " -> ".join(item["stage"] for item in final.json()))
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        engine.dispose()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(out_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(transcript.lines) + "\n")
    print(f"已写入 {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
