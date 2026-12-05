# model.json 字段与表达式

写或排查 model.json 时读。`scripts/new_model.py` 生成的骨架已含全部顶层字段；`assets/example-model.json` 是完整示例。字段名一律英文，取值里的文字跟随 `meta.lang`。

## 表达式（expression）

凡是写数字的地方都可以写表达式：`S012*A003`、`(S004+S006)*A_share`、`MIN(fl.RP.value, fl.AN.value)`。

- 运算：`+ - * / ^`，比较 `< <= > >= = <>`（结果 1/0），括号。
- 函数：`SUM MIN MAX AVERAGE MEDIAN ABS EXP LN IF DIV0 SUMPRODUCT SUMSQ LARGESUM`；`DIV0(a,b)` 在 b=0 时取 0；向量写 `[a,b,c]`。
- 百分比：假设的 `unit` 含 `%` 时按小数存（0.08 = 8%），Excel 显示为百分比；来源保留原文刻度（世界银行的 73.6 表示 73.6%），在表达式里除以 100。
- 引用：来源 ID（`S` 开头）、假设 ID（`A` 开头）；前沿和校准字段还可以引用节点 ID（见末节）。来源和假设在表达式里出现即算“使用”；只作佐证、不进算式的来源，在相关假设的 `source_ids`、玩家的 `notes` 或 `narrative` 里写出它的 ID 也算引用，校验器只对谁都没引用的来源发警告。
- 数字字面量只允许 0, 1, 2, 3, 4, 7, 10, 12, 24, 30, 52, 100, 365, 1000, 1e4, 1e6, 1e8, 1e9, 1e12。其他数字一律做成假设。分摊比例例外，见 `players[].mix`。
- 占位符：`topdown.cells` 里 `{r}` 换成地区 ID，`{s}` 换成客群 ID，`{y}` 换成年份；分摊里 `{r}` 换成成员 ID。
- 按年取值：`{"2024": "S010", "2025": "S011", "default": "A_x"}`；没有该年又没有 `default` 会报错。

## meta

| 字段 | 说明 |
|---|---|
| `title`, `market_definition`, `business_description` | 市场名、一句话定义、被测业务描述 |
| `mode` | `established` / `emerging` / `frontier` |
| `lang` | `zh` / `en`，决定 Excel 和应用标签语言 |
| `depth` | `full` / `quick` |
| `as_of` | 研究截止日 `YYYY-MM-DD` |
| `base_year` | Y0，必须等于 `history_years` 最后一年 |
| `history_years` | 连续年份，默认 Y0−3…Y0 |
| `forecast_years` | 从 Y0+1 起连续；成熟型、成长型 3 年，前沿型 5 年 |
| `run_rate_year` | 可选，例如 Y0+1；玩家在该年写运行率收入 |
| `currency`, `money_unit`, `money_scale` | 例如 `USD`、`百万美元`、`1e6`（所有金额以这个单位记） |
| `user_unit`, `user_scale` | 例如 `百万`、`1e6` |
| `revenue_concept` | 厂商收入 / 终端消费 / GMV / 抽佣收入，只能选一个 |
| `demand_type` | `incremental` / `replacement` / `hybrid` |
| `includes`, `excludes` | 边界清单 |
| `reconcile_warn`, `reconcile_block` | 两条主线差距的提示和阻断阈值，默认 0.3 和 1.0 |

## dimensions

`regions`（`id`, `name`, `countries` ISO3 列表）、`categories`（`id`, `name`, `definition`）、`segments`（`id`, `name`, `kind: people|firms`, `definition`）。ID 用大写字母、数字、下划线。每个国家只能属于一个地区。默认大区内部差异可能很大（OAP 含澳新、港台，也含巴基斯坦、孟加拉、中亚；EUR 含俄罗斯、土耳其），需求侧比例按地区写 `{r}` 时先看 `countries` 清单，必要时用 `--regions` 拆出关键国家。默认 10 个大区见 `assets/regions.json`：NAM 北美、CHN 中国大陆、JPN 日本、KOR 韩国、IND 印度、SEA 东南亚、EUR 欧洲、LAT 拉美、MEA 中东与非洲、OAP 其他亚太（含港澳台、澳新、南亚其他、中亚）。`new_model.py --regions NAM,CHN,EUR` 把其余国家并入 ROW。

## sources（一行一个数据点）

必填：`id`（S 开头）, `metric`, `value`（数字）, `unit`, `period`, `geography`, `source_type`, `publisher`, `title`, `url`, `retrieved_at`, `confidence`（High/Medium/Low）, `fact_type`；可选 `notes`。

- `fact_type`：`reported`（文件里的数）、`user_input`（用户给的，`url` 可写 `user-provided`）、`dataset`（宏观数据集，由 `fetch_macro.py` 写入）。推算和判断不进 sources。
- `source_type`：`filing`、`prospectus`、`company-ir`、`official-statistics`、`regulator`、`government` 算一手；另有 `research`、`media`、`panel`（应用或流量监测）等。
- `value` 用 `meta` 的金额或用户单位记，原文单位写在 `unit` 和 `notes`。

## assumptions（全部判断）

`id`（A 开头）, `name`, `value`, `low`, `high`, `unit`, `kind`（`analog` 类比 / `derived` 推算 / `judgment` 判断）, `rationale`, `source_ids`, `group`（可选；`scenario` 表示情景驱动，可不带区间）。前沿假设加 `creative: true`、`must_be_true`、`counter_evidence`、`signpost`。没有 `low`/`high` 的假设不进敏感性和区间。需求侧假设实在只能由自下而上结果倒推时加 `calibrated: true`（见 `references/sizing-logic.md` 第 4 节），否则校验器会拦下依据里写着“校准”“使检查通过”的需求侧假设。

## players

```json
{"id": "P01", "name": "Kling", "group": "Kuaishou", "type": "listed_segment", "hq": "CHN", "entry_year": 2024,
 "inclusion_reason": "...", "revenue": {"2024": "S010*A_k_fx", "2025": {"expr": "S011", "status": "disclosed"}, "2026": "S012"},
 "users": {"2025": "S013"}, "paying_users": {"2025": "S014"},
 "mix": {"region": {"CHN": "A_k_chn", "NAM": 0.2, "OAP": "1-A_k_chn-0.2"},
         "category": {"APP": 0.7, "API": 0.3}, "segment": {"CON": 0.5, "PRO": 0.4, "BIZ": 0.1}},
 "mix_basis": {"region": "S015 财报地区收入注释", "category": "judgment: 官网价格页与 API 文档", "segment": "S016 用户调研"},
 "user_mix": {"region": {...}}}
```

- `type`：`listed`、`listed_segment`、`private`、`bigtech_unit`、`open_source`、`long_tail`。长尾必须单列一个 `long_tail` 玩家，CR3/CR5/HHI 不计入长尾。
- `entry_year` 之前自动计 0（状态“未进入”）；之后每个历史年份必须有收入，缺年份用假设估计。
- `status` 可选 `disclosed`、`third_party`、`derived`、`estimated`、`interpolated`；不写时自动推断：单一一手来源或用户输入 = 披露，单一研究机构、媒体或监测平台的数 = 第三方估计，来源经公式换算（只含 `kind: derived` 的假设）= 推导，含判断或类比假设（例如 ARR × 归因比例）= 估计。估计部分超过当前规模一半时检查项会警告。
- `mix` 每个维度合计为 1，可按年写 `{"default": {...}, "2023": {...}}`。`user_mix` 不写时用户沿用收入分摊。
- `mix` 里可以引用玩家节点 `pl.<ID>.rev.{y}`（以及 `users`、`pay`），`{y}` 换成当年；写了 `{y}` 的分摊每个历史年份各算一次。例如混合厂商的云收入是单列的另一个玩家时：`"category": {"CLOUD": "DIV0(pl.P03C.rev.{y},pl.P03.rev.{y})", "ONPREM": "1-DIV0(pl.P03C.rev.{y},pl.P03.rev.{y})"}`。
- `mix_basis` 每个维度写一句依据，以来源 ID 或 `judgment:` 开头，例如 `"S015 10-K 地区收入注释"`、`"judgment: 官网价格页与流量结构"`。
- 长尾玩家的收入必须独立估计（例如长尾家数 × 平均收入、应用商店或流量监测里的长尾占比 × 已知总额），不能写成“第三方总额 − 已列玩家”：那样自下而上只是复制了第三方总额，失去了对账的意义。玩家收入表达式因此不能引用其他玩家节点。
- 排除的候选写进 `screened_out: [{"name", "reason"}]`。

## topdown.cells（需求侧）

人或企业计数（`kind: "units"`）：

```json
{"regions": "*", "segment": "CON", "kind": "units",
 "base": {"macro": "NET_USERS", "share": "A_age_share"},
 "need_rate": "A_need_{r}",
 "active_rate": {"current": "A_act_{r}", "ceiling": "A_act_ceil"},
 "paying_rate": {"current": "A_pay", "ceiling": "A_pay_ceil"},
 "arppu": {"current": "A_arppu_{r}", "ceiling": "A_arppu_ceil_{r}"}}
```

支出池（`kind: "pool"`）：`{"regions": ["NAM"], "segment": "BIZ", "kind": "pool", "base": "S020*A_fx", "share": {"current": "A_s", "ceiling": "A_s_ceil"}, "customers": {"potential": "...", "current": "...", "paying": "..."}}`。

- `base` 在每个“地区 × 客群”单元各算一次。用 `{"macro": CODE, "share": expr}` 时，先把该地区所有国家的宏观值加总并换成 `user_scale`/`money_scale`，再乘 `share`（share 里可以写 `{r}` 让各地区不同）。直接写表达式时，覆盖多个地区的单元必须带 `{r}`（例如 `S_firms_{r}`、`S_global*A_reg_share_{r}`），否则同一个数会按地区数重复计入；校验器会拦下。
- 当前值算 L2'（需求侧当前收入），天花板值算 L1。`arppu` 是每个付费用户每年的支出，币种与金额单位一致，按 `money_scale/user_scale` 自动换算。
- 每个“地区 × 客群”只能出现一次；不需要覆盖全部单元，没覆盖的当前规模会单独显示。

## 其他块

- `reconciliation_notes`: `[{"region": "EUR", "segment": "CON", "note": "..."}]`，一个单元一条；`"*"` 表示该地区的全部客群或该客群的全部地区。
- `calibration.leader_checks`: `[{"name", "revenue": expr, "share": {"point", "low", "high"}, "note"}]`；`calibration.external`: `[{"name", "value": expr, "definition"}]`。
- `subject`（有被测公司才写）：`{"name", "player_id"}` 或 `{"name", "revenue": expr, "users": expr}`，加 `"sam": {"regions": [...], "categories": [...], "segments": [...]}`（省略 = 全部）。
- `scenarios.cases.{conservative|base|aggressive}`: `{"rationale", "drivers": [{"scope": {"region"?, "segment"?}, "volume", "price", "uplift", "constraint", "rationale"}]}`。必须有一个 `scope: {}` 的默认驱动；越具体的 scope 优先。驱动可按年写。
- `frontier`：见 `references/frontier-sizing.md`。
- `narrative`: `key_findings`（3–5 条字符串，带数字）, `structure`, `change`, `competition`（字符串）, `ksf`（3–5 个对象）, `falsifiers`（≥2 个对象）, `fragile_assumptions`（假设 ID 列表）, `limitations`（字符串列表）。

```json
"ksf": [{"capability": "托管服务的可用性与弹性", "metric": "云数据库收入占比", "effect": "迁移负载按用量计费，单客收入上升", "evidence": "S012 云占比 67%"}],
"falsifiers": [{"indicator": "云部署收入占比", "threshold": "连续两年 ≤ 67%", "direction": "低于阈值则下调迁移驱动"}]
```

## 节点 ID（排查与前沿表达式用）

| 前缀 | 含义 |
|---|---|
| `pl.{P}.{rev|users|pay}.{y}` | 玩家逐年收入、用户、付费用户 |
| `mix.{dim}.{P}.{m}`, `mixy.{dim}.{y}.{P}.{m}`, `umix…` | 分摊比例（默认 / 按年 / 用户） |
| `cube.{rev|users}.{y}.{r}.{c}.{s}` | 地区 × 品类 × 客群明细 |
| `piv.{rev|users}.{total|region.R|category.C|segment.S}.{y}` | 汇总 |
| `burs.{m}.{r}.{s}.{y}` | 地区 × 客群汇总（对账与情景起点） |
| `shr.{rev|users}.{P}.{y}`, `conc.{cr3|cr5|hhi}.{y}`, `pcagr.{P}`, `gd.{inc|ent}.{P}` | 份额、集中度、玩家 CAGR、增长来源 |
| `td.{r}.{s}.{y}.{field}`, `tdt.{field}.{y}`, `tdr…`, `tds…` | 需求侧单元、合计、按地区、按客群 |
| `rec.{r}.{s}.{bu|td|gap|l1|pen}` | 逐单元对账 |
| `hl.l2_rev`, `hl.l1_rev`, `hl.pen_rev`, `hl.td_rev`, `hl.active_users`, `hl.l1_users`, `hl.cagr_hist`, `hl.cr3`, `hl.fc.{case}` | 标题数字 |
| `sc.{case}.{r}.{s}.{t}`, `sct.{case}.{t}`, `scd.{case}.{k}.{driver}.{t}` | 情景 |
| `fl.{lens}.{i}`, `fl.{lens}.value`, `fr.ceiling`, `fr.{case}.{p|m|cap}.{t}`, `fs.{i}.ratio` | 前沿镜头、天花板、扩散、一致性检查 |
| `sam.rev`, `som.rev`, `som.rev_share` | SAM 与被测公司 |
| `rr.rev.{total|base|growth|coverage}` | 运行率 |
| `mac.{ISO3}.{CODE}.{y}`, `macr.{R}.{CODE}.{y}` | 国家和地区宏观数据 |
