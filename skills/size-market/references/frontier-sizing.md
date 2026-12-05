# 前沿测算：今天很小或还不存在的市场

`mode: frontier` 必读；`mode: emerging` 也要读第 2 节：成长型市场至少写 1 个天花板镜头（只填 `lenses`，不用写扩散），作为不从当前收入出发的 L1 交叉检查，严格交付门会检查。这里的大部分数字没有直接证据，靠类比和推理。做法是把创造性假设摆上台面：每个都写清必须成立的前提、反证和观察信号，让读者能逐条反对。

## 1. 先写新市场假设（`frontier.hypothesis`）

四个字段都要写，一句话一个：

- `who`：谁会用（例如“有日程和事务管理需求的知识工作者”）。
- `job`：替他们完成什么事。
- `replaces`：替代什么现有支出或时间（人工助理、外包、软件、自己的时间）。
- `unlock`：要突破什么门槛才会规模化（可靠性、成本、权限接入、监管）。

## 2. 至少 3 个天花板镜头（`frontier.lenses`）

每个镜头是几步相乘（`steps`），每一步引用来源或假设。镜头之间要用不同的数据，才算独立。每个镜头通常有一个“收口系数”（可替代比例、捕获比例、可分配比例）；它最决定结果，必须有类比或调查来源（写进 `source_ids`）。几个镜头都靠判断或没有来源的系数收口时，镜头“收敛”不是证据，只说明几个判断大致相容，校验器会提醒，回复里要照实说。`kind` 要如实写：从来源算出来的才是 `derived`，借可比市场的比例才是 `analog`，其余都是 `judgment`；把判断标成类比来躲过检查，等同于凑检查。

| 镜头 `kind` | 思路 | 典型步骤 |
|---|---|---|
| `replacement` 替代支出池 | 今天花在这件事上的钱有多少会转过来 | 现有支出 × 可替代比例 × 新旧价格比 |
| `analog` 类比市场 | 结构相似的已发生市场达到了多大 | 类比市场规模 × 用户或支付能力的规模比 |
| `value_capture` 价值捕获 | 创造的价值里供应商能拿走多少 | 用户数 × 每人节省的时间或增加的收入 × 供应商捕获比例 |
| `wallet` 钱包上限 | 买方预算里最多能分给这类产品多少 | 用户或企业数 × 可支配支出或 IT 预算 × 可分配比例 |
| `supply` 供给约束 | 供给侧在某年最多能服务多少 | 可用算力或产能 × 单位价格 × 利用率 |

选天花板（`frontier.ceiling`）：写一个表达式选或组合镜头，例如 `MIN(fl.RP.value, fl.VC.value)`、`MEDIAN([fl.RP.value, fl.AN.value, fl.VC.value])` 或 `AVERAGE(...)`，并在 `rationale` 说明为什么。镜头步骤里可以直接引用宏观节点（`macr.NAM.NET_USERS.2025`、`mac.USA.POP.2025`），不必另抄成来源行。镜头结果相差 10 倍以上时，不要取平均，先回去查哪个镜头的口径错了。

## 3. 扩散路径（`frontier.diffusion`）

渗透率 p 从今天出发，按 S 曲线逐年逼近天花板：

p(t) = 1 ÷ (1 + (1 − p(t−1)) ÷ p(t−1) × e^(−k))，市场规模(t) = p(t) × 天花板(t)

- 起点：p(Y0) = 今天的当前规模 L2 ÷ 天花板，所以曲线一定从真实收入出发。L2 为 0 时用 `p_floor`（例如试点收入占天花板的比例），并写依据。
- k 是爬坡速度。直观含义：渗透率从 10% 爬到 90% 需要 T 年，k = ln(81) ÷ T ≈ 4.39 ÷ T。T 要用类比技术的真实采用数据确定（例如 Our World in Data 的技术采用数据集、类比产品的用户增长），写成带来源的假设。
- `unlock_year` 之前用较慢的 `k_pre`：门槛没突破前增长慢，突破后才加速。
- `ceiling_growth`：天花板本身每年的增长（人口、预算、价格），没有依据就写 0。
- 三个情景分别写 `k`、`k_pre`、`unlock_year`，必要时写不同的 `ceiling`（例如保守情景用 `fr.ceiling*A_ceil_cons`）。前沿型默认预测 5 年。

```json
"frontier": {
  "hypothesis": {"who": "...", "job": "...", "replaces": "...", "unlock": "..."},
  "lenses": [{"id": "RP", "name": "替代支出池", "kind": "replacement",
              "steps": [{"label": "人工助理年支出", "expr": "S020"}, {"label": "可替代比例", "expr": "A_rp_share"}, {"label": "新旧价格比", "expr": "A_rp_price"}]}],
  "ceiling": {"expr": "MIN(fl.RP.value,fl.VC.value)", "rationale": "..."},
  "diffusion": {"p_floor": 0, "cases": {
    "conservative": {"k": "A_k_cons", "k_pre": "A_kpre_cons", "unlock_year": 2028, "ceiling": "fr.ceiling*A_ceil_cons"},
    "base": {"k": "A_k_base", "k_pre": "A_kpre_base", "unlock_year": 2027},
    "aggressive": {"k": "A_k_aggr", "unlock_year": 2026, "ceiling_growth": "A_ceil_g"}}},
  "sanity": [{"name": "天花板 ÷ 全球企业 IT 支出", "expr": "fr.ceiling", "compare": "S030", "max_ratio": 0.05, "note": "..."}]
}
```

## 4. 创造性假设

前沿型至少 3 个，`assumptions` 里加 `creative: true` 和三个字段：

- `must_be_true`：这个数成立的前提（例如“代理执行任务的出错率降到人工水平以下”）。
- `counter_evidence`：已有的反面证据。
- `signpost`：可观察的信号和阈值（例如“头部产品付费用户突破 X，或企业采购进入年度预算”）。

区间要宽，宽到能装下合理的反对意见。敏感性里排名前三的创造性假设要写进 `narrative.fragile_assumptions`。

## 5. 一致性检查（`frontier.sanity`）

用外部总量给天花板设上限：天花板 ÷ 对应的总支出（全球 IT 支出、广告支出、相关劳动力工资总额、GDP 某一项），比值超过 `max_ratio` 会警告。还要检查：激进情景末年的规模对应的用户数不超过可触达人口；供给镜头在预测年份能否支撑需求侧路径。

## 6. 成长型市场里的新场景

成长型市场有一部分收入来自尚未成型的新场景时，主体仍按自下而上和自上而下做，把新场景写成一个 `pool` 单元或情景的 `uplift`，并用本节的镜头给它设天花板，在 `frontier.lenses` 和 `sanity` 里留档。
