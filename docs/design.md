# 商机变更历史与阶段历程：设计说明

## 1. 为什么只存变更、不建阶段快照表

阶段历程完全由 `crm_change_log` 推导，避免「历史表 + 阶段快照表」双写不一致。
一次阶段变更就是一条 `after.stage != before.stage` 的历史；后退与重开天然按发生顺序排列，
不需要额外的状态机表。代价是推导时要按 `(created_at, id)` 稳定排序，见第 3 节。

## 2. 写入路径

```
create_opportunity / update_opportunity / merge_opportunities
        ├── validate_payload(payload)            注册表校验，未知字段 422
        ├── snapshot(opportunity)                14 字段 JSON 快照（含 null）
        ├── diff(old, new)                       只保留真正变化的字段
        ├── setattr + updated_at = clock.now()
        └── record_change(..., before, after)    通用历史签名
                └── field_meta = build_field_meta(changes)   金额 → significant
```

- `before` / `after` 只写变化字段，历史行小、审计清晰；
- 没有变化（同值 PATCH）不写历史，避免刷屏；
- `action` 由字段变化推导：`create` / `update` / `stage_change` / `back` / `reopen` / `close`
  / `merge_in` / `merge_into`。

## 3. 顺序保证

冻结时钟下连续写多条历史 `created_at` 会相同，`(created_at, id)` 排序就会随机
（UUID v4 不单调）。写入侧在插入前查该对象当前最大 `created_at`，新值不大于它就 +1µs。
因此：

- 同一事务内的多条历史严格有序；
- 读取端只按 `(created_at, id)` 排序，不需要额外序列列；
- 上游工单若自带序列列，可把 `_strictly_increasing` 降级为直写，排序键再加一列即可。

## 4. 阶段历程推导

```
entries = change_log(object_type='crm.opportunity', object_id=?, deleted_at is null)
         ORDER BY created_at, id
for entry in entries:
    if 'stage' not in entry.after: continue          # 金额/字段更新不产生段
    if 还没有段:
        建单行（action=create 或 before.stage is null）→ 该段起点 = entry.created_at
        否则 → 用商机 created_at / created_by 补第 1 段（存量数据兜底）
    if entry.after.stage != 当前段.stage:
        开新段（entered_at=entry.created_at, changed_by=entry.actor, note=entry.reason）
left_at = 下一段 entered_at；最后一段 left_at = null
days_in_stage = floor((left_at or now - entered_at) / 86400)
```

- `days_in_stage` 用完整 24 小时数（UTC），不做日历日四舍五入，跨时区/夏令时不会漂；
- `now` 由注入时钟给出，响应头 `X-As-Of` 回传，冻结时间回放可复现；
- 合并历史（`merge_in` / `merge_into`）`after` 里没有 `stage`，不会产生伪段。

## 5. 游标分页

`(created_at DESC, id DESC)` 键集分页：

```sql
SELECT ... WHERE (created_at, id) < (:t, :id) ORDER BY created_at DESC, id DESC LIMIT :n+1
```

- 索引 `ix_crm_change_log_object_time` 就是 `(org_id, object_type, object_id, created_at DESC, id DESC)`，
  深页与首页代价一致；
- 游标 base64url(`{"t": iso, "i": uuid}`)，服务端无状态，多实例任意续页；
- `limit+1` 探测 `has_more`，`next_cursor` 取本页最后一条；
- 非法游标 400 `invalid_cursor`，`limit>100` 422 `limit_too_large`。

## 6. 权限与租户

- 查询接口依赖 `crm.opportunity.read`；写入口依赖 `crm.opportunity.write`；
- 权限先于数据查询校验：无权限一律 403，不通过 404 泄露商机是否存在；
- 所有查询带 `org_id`，跨组织按 404 处理；软删除商机查询按 404 处理。

## 7. 失败模式

| 场景 | 行为 |
| --- | --- |
| 未知字段 / 非法阶段 / 负数金额 | 422 `unknown_field` / `invalid_field_value`，不落库 |
| 同一操作重试（同 `operation_id`） | 返回既有历史，不重复写 |
| 合并到已合并的记录 | 400 `merge_target_invalid` |
| 合并到自己 / 跨组织 | 400 `merge_target_invalid` |
| 数据库慢 | 每请求 `statement_timeout`，超时整体回滚，无半写状态 |
| 老数据缺建单历史 | 以商机 `created_at` 兜底，接口不返回空数组 |
