# S2-CRM-046 会员空间平台 · 商机阶段停留时长：商机字段留痕与阶段历程接口

招商商机接入通用变更历史：14 个跟踪字段进出留痕、金额变化 ≥20% 标 `significant`、
阶段历程由 `crm_change_log` 推导、变更历史游标分页。真 PostgreSQL 16.9 + Alembic 迁移 +
FastAPI，`python -m pytest` 116 条用例全绿。

## 本单交付

| 交付物 | 位置 |
| --- | --- |
| 跟踪字段注册表与金额显著性 | `app/tracked_fields.py` |
| `crm_change_log` + `record_change(...)`（与通用变更历史工单同签名） | `app/change_log.py`、`app/models.py` |
| 商机写服务（建单 / 更新 / 合并，每次写留痕） | `app/opportunity_service.py` |
| 阶段历程推导（纯函数 + 服务封装） | `app/stage_history.py` |
| 变更历史游标分页 | `app/history_view.py` |
| 两个查询接口 + 写入口 | `app/api/routes.py`、`app/api/deps.py` |
| IAM 桩（权限码 `crm.opportunity.read`） | `app/iam.py` |
| 迁移 | `migrations/versions/2898a1_opportunity_change_log.py` |
| 用例 | `tests/`（116 条，真库真迁移） |
| 证据 | `evidence/tests.txt`、`evidence/http-transcript.txt`、`evidence/pg-version.txt`、`evidence/pg-ddl.sql` |

## 跟踪字段（注册表，改动即留痕）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `name` | text | 商机名称 |
| `owner_user_id` | uuid | 负责人 |
| `stage` | enum | `discovery` / `proposal` / `negotiation` / `won` / `lost` |
| `win_probability` | numeric(5,2) | 赢单概率 0–100 |
| `expected_first_year_amount_fen` | bigint | 预计首年金额（分，整数） |
| `membership_tier` | text | 会员档位 |
| `space_type` | text | 空间类型 |
| `seats_needed` | int | 工位需求 |
| `area_sqm` | numeric(12,2) | 面积 |
| `expected_move_in_date` | date | 预计入驻日期 |
| `expected_close_date` | date | 预计签约日期 |
| `lost_reason` | text | 输单原因 |
| `closed_at` | timestamptz | 关闭时间 |
| `force_reason` | text | 强制推进原因 |

不在注册表里的字段（派生分值、统计列等）既不校验也不留痕，历史不会被噪声灌满。

## 金额显著性（整数运算，不用浮点）

```
|新值 − 旧值| × 5 ≥ 旧值   →  significant = true
```

- `100000 → 120000`：`20000×5 = 100000 ≥ 100000` → **significant=true**；
- `100000 → 119999`：`19999×5 = 99995 < 100000` → **significant=false**；
- 旧值为 `null`（无基准）或新值被清空：`significant=false`、`delta_fen=null`；
- 旧值为 `0`：任何非零变化都算显著。

判定在写入时做，落在 `crm_change_log.field_meta`：

```json
{"expected_first_year_amount_fen": {"significant": true, "delta_fen": 20000,
                                    "old_fen": 100000, "new_fen": 120000}}
```

读侧（`/history`）用落库值；若上游工单写的历史没有 `field_meta`，按同一整数规则现算，
两处口径一致（`tests/test_significance.py::test_reader_recomputes_when_meta_is_missing`）。

## 接口

### GET /api/crm/opportunities/{id}/stage-history

返回数组，从 `crm_change_log` 推导；权限码 `crm.opportunity.read`。响应头 `X-As-Of`
给出本次计算所用的「现在」（冻结时钟/回放时可复现）。

```json
[{"stage":"discovery","entered_at":"2026-03-01T09:00:00Z","left_at":"2026-03-03T09:00:00Z",
  "days_in_stage":2,"changed_by":"tester","note":"招商线索转入"},
 {"stage":"proposal","entered_at":"2026-03-03T09:00:00Z","left_at":null,
  "days_in_stage":3,"changed_by":"bob","note":"需求确认，进入方案"}]
```

- 当前段 `left_at=null`，`days_in_stage` 算到「现在」；
- 后退（`negotiation → proposal`）与重开（`won/lost → proposal`）按实际发生顺序各成一段；
- `days_in_stage = floor((end − entered_at) / 86400)`：完整 24 小时数，UTC，不四舍五入；
- `changed_by` 是开启该段那条历史的操作人，`note` 是那条历史的 `reason`；
- 没有建单历史的老数据：以商机自身 `created_at` / `created_by` 作第 1 段。

### GET /api/crm/opportunities/{id}/history

游标分页，`limit` 默认 20、最大 100（>100 返回 422 `limit_too_large`），权限码同上。

```json
{"items":[{"id":"…","action":"update","actor":"dave","reason":"客户追加上限",
           "operation_id":null,"created_at":"2026-03-18T09:00:00Z",
           "before":{"expected_first_year_amount_fen":100000},
           "after":{"expected_first_year_amount_fen":120000},
           "changes":{"expected_first_year_amount_fen":
                      {"before":100000,"after":120000,"significant":true,"delta_fen":20000}}}],
 "limit":20,"has_more":true,"next_cursor":"eyJ0Ijoi…"}
```

- `changes` 只含真正变化的字段；非金额字段不带 `significant`；
- 游标是 `(created_at, id)` 的不透明 base64url 编码，翻页条件
  `(created_at, id) < (游标)`，深翻不退化、不重复不丢条；非法游标 400 `invalid_cursor`；
- 跨组织（`X-Org-Id` 不匹配）与软删除商机一律 404，不泄露存在性。

### 合并

`POST /api/crm/opportunities/{id}/merge`（写入口）：主记录与被合并记录**各写一条**，
共用同一个 `operation_id`；同一 `operation_id` 重放返回既有两条，不重复写。

## 数据与配置来源

| 数据 / 配置 | 来源 | 获取方式 |
| --- | --- | --- |
| 商机、历史记录 | 客户 PostgreSQL 16（自有云账号） | 本单迁移 `crm_opportunity` / `crm_change_log`；仓库内全是臆造样本 |
| 数据库连接 | 客户环境注入 | 环境变量 `CRM_DATABASE_URL`，仓库无 DSN、无密钥 |
| 租户 / 站点 / 操作人 | 请求头 `X-Org-Id` / `X-Site-Id` / `X-Actor` | 缺省读 `CRM_DEFAULT_ORG_ID` / `CRM_DEFAULT_SITE_ID` / `CRM_DEFAULT_ACTOR` |
| 权限集合 | S2-IAM（未合入前用桩） | `CRM_IAM_DEFAULT_PERMISSIONS` + 请求头 `X-Actor-Permissions`；替换点见下 |
| 分页上限 | 环境变量 | `CRM_HISTORY_PAGE_DEFAULT`、`CRM_HISTORY_PAGE_MAX` |
| 语句超时 | 环境变量 | `CRM_STATEMENT_TIMEOUT_MS`（每请求 `SET LOCAL statement_timeout`） |
| 演示/联调写入口 | 环境变量开关 | `CRM_DEMO_ENDPOINTS=0` 时只挂两个查询接口 |

## 与上游工单的对接点

1. **企业变更历史工单**：`crm_change_log` 表与 `record_change(session, object_type,
   object_id, action, before, after, actor, reason=None, operation_id=None)` 签名逐字一致
   （`tests/test_change_log.py::test_signature_matches_the_shared_contract` 断言参数顺序与默认值）。
   合入步骤：
   1. 用上游迁移替换 `migrations/versions/2898a1_*.py` 里的 `crm_change_log` 建表段，
      保留 `(org_id, operation_id, object_id)` 部分唯一索引（幂等重放）与
      `(org_id, object_type, object_id, created_at DESC, id DESC)` 查询索引（键集分页）；
   2. 把 `app/change_log.py` 整体替换为上游实现，业务调用点（`opportunity_service.py`、
      `tracked_fields.py`）不动；
   3. 兼容性验证：`python -m pytest tests/test_change_log.py tests/test_merge.py
      tests/test_stage_history.py` 全绿；`alembic downgrade base && alembic upgrade head`
      可回退（`tests/test_migration.py` 覆盖）；
   4. 若上游表没有 `field_meta` 列（本单用于 `significant`），读侧已按同一整数规则现算
      （`tests/test_significance.py::test_reader_recomputes_when_meta_is_missing`），口径不变。
2. **S2-IAM**：`create_app(permission_provider=...)` 传入的对象实现
   `resolve(actor, headers) -> frozenset[str]` 即可换真 IAM，路由与业务代码不改。
3. **CRM 商机主表**：本单自带 `crm_opportunity` 仅用于闭环验证；接入正式 CRM 表时，
   把 `snapshot()` 的取值源换成商机模型，注册表与两个查询接口不变。

## 运行与测试

```bash
pip install -r requirements-dev.txt
export CRM_DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:5432/crm
export CRM_TEST_PG_PORT=5432          # 测试库所在实例
alembic upgrade head                  # 或 python -m pytest 会自动建库迁移
python -m pytest                      # 116 passed，全量输出见 evidence/tests.txt
python scripts/http_demo.py           # 重新生成 evidence/http-transcript.txt
python scripts/collect_evidence.py    # 版本 / DDL / 测试 / HTTP 四项证据
python scripts/verify_evidence.py     # 逐项核对证据与实现
```

## 生产可行性

- 并发：写历史只追加，不更新旧行；同一对象的连续历史在写入侧保证 `created_at` 严格递增
  （相等时 +1µs），避免冻结时钟或同事务多写导致阶段顺序随机；
  合并对 `(org_id, operation_id, object_id)` 有部分唯一索引，重试不会写出第二条。
- 幂等：`record_change` 命中同一 `operation_id` 返回既有行；合并服务对同一 `operation_id`
  重放返回既有两条，HTTP 超时重试安全。
- 失败与降级：单事务内写业务行与历史行，任一失败整体回滚；`statement_timeout` 每请求设置，
  慢查询不会拖垮连接池；查询接口只读，数据库不可用时返回 5xx 由上游网关重试，不产生脏数据。
- 多实例：无进程内状态，历史与阶段历程全部由数据库推导；分页游标无服务端会话，任意实例可续页。
- 真实来源：DSN、租户、分页上限、超时全部来自环境变量；表名固定 `crm_*`，SQL 全参数化，
  游标只做 `(created_at, id)` 二元组比较，不接受外部拼接。

## 范围与修改边界

- 不含：阶段停留超时预警规则与通知、驾驶舱图表、历史数据的回溯补录、商机合并后的子对象迁移、
  前端页面；
- 修改边界：验收后若调整 `days_in_stage` 口径（改日历日）、新增跟踪字段、或改游标编码，
  改动集中在 `tracked_fields.TRACKED_FIELDS`、`stage_history._days_between`、`history_view` 三个点，
  不动表结构与接口形状；
- 返工：单条缺陷指一条验收标准未满足或一个接口返回与约定不符；按条返工、48 小时内修复、
  不另计费；新增跟踪字段、改阶段枚举、加预警规则属需求变更，另行报价。
