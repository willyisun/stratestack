---
name: size-market
description: "Venture-research market sizing: bottom-up current market from player revenue, top-down potential market (TAM) from users, customers or spend pools, split by region, category and segment, users vs revenue, three-year history, scenarios and frontier-market ceilings; also a business's SAM and share from its users or revenue. Delivers a formula Excel and an offline interactive app. 市场规模测算、TAM/SAM、市占率、行业空间、新市场估算。Not for single-company valuation or financial-statement analysis."
license: MIT
compatibility: "Python 3.9+ with openpyxl. LibreOffice (soffice) for the independent recalculation check; Node.js optional for the app check. Network only to World Bank, IMF and SEC EDGAR APIs."
metadata:
  version: "3.0.0"
  author: willyisun
---

# size-market：服务风投研究的市场规模测算

目标：给出一个经得起逐项核对的市场规模，回答四个问题：今天有多大、天花板多大、结构和集中度怎样、过去三年怎么变、未来往哪走。所有数字落在一个 `model.json` 里，脚本据此生成带公式的 Excel 和离线交互应用，两者算出的数完全一致。

## 三层规模（Sizing layers）

| 层 | 含义 | 来源 |
|---|---|---|
| L0 可触达基数 | 人口、网民、企业数、支出池等物理上限，不算收入 | 宏观数据 |
| L1 潜在规模（TAM） | 需求侧天花板：人数 × 需求率 × 活跃 × 付费 × 客单价，或支出池 × 可拿份额 | 自上而下（top-down） |
| L2 当前规模 | 现有产品真实收入的加总，含长尾 | 自下而上（bottom-up） |
| L3 SAM | 被测公司能服务的地区 × 品类 × 客群内的当前规模，只在有被测公司时算 | L2 的子集 |
| L4 被测公司 | 被测公司收入与份额 | 来源 |

- 渗透率 = L2 ÷ L1，用户和收入分别算。拆开看是用的人少、付费的人少，还是付得少。
- 用户和收入是两套数：玩家用户加总（不去重）≠ 去重活跃用户，两者之比是多产品使用系数。
- 需求侧当前收入（L2'）是 L2 的独立核对，不替代 L2。

## 先选模式（mode）

- `established` 成熟型：头部玩家有财报或可靠披露，L2 能直接加总。
- `emerging` 成长型：玩家多为私营，收入靠 ARR、融资稿和第三方估计换算；需要运行率年份时用 `--run-rate-year`。
- `frontier` 前沿型：靠技术突破才出现、今天很小或不存在的市场。必须读 `references/frontier-sizing.md`，用至少 3 个天花板镜头和 S 曲线扩散，写清每个创造性假设。

拿不准时按证据可得性选：头部收入多数可查选 established，多数靠估计选 emerging，L2 小于天花板的 2% 或尚无成型产品选 frontier。深度默认 `full`；用户只要快速估计时用 `--depth quick`（证据门槛减半，输出结构不变）。

## 开工前确认卡

开工时用一条消息列出下面各项的默认取法，然后直接开始；只有市场定义本身有歧义（例如“AI 视频”是否含剪辑工具）才停下来问：

市场定义与包含/排除 · 收入口径（厂商收入 / 终端消费 / GMV）· 币种与单位 · 基准年 Y0（最近完整年，历史 Y0−3 到 Y0）· 地区口径（默认 10 个大区）· 品类与客群的定义 · 是否有被测公司（有则算 SAM/份额）· 模式与深度。

## 工作流程

1. 建骨架：`python3 scripts/new_model.py --out work/model.json --title "<市场名>" --mode <mode> --lang <zh|en> --base-year <Y0> [--run-rate-year <Y0+1>] [--regions NAM,CHN,...]`。`--lang` 跟随用户语言，决定 Excel 和应用的标签语言。
2. 拉宏观：`python3 scripts/fetch_macro.py --model work/model.json`。世界银行国家级数据，台湾等缺口用 IMF 补；沿用年份会被标记，不插值。完成标志：model.json 出现 `macro.file` 和 `S_WB_*` 来源行。
3. 定义维度：`dimensions.categories` 和 `segments` 互斥穷尽，每个成员写 `definition`。客群 `kind` 为 `people` 或 `firms`。
4. 找玩家与证据：先读 `references/research-protocol.md`。列候选全集，逐个写纳入或排除理由（`players[].inclusion_reason` / `screened_out`）。每个外部数字一行 `sources`，带 URL、期间、可信度。美国上市公司用 `python3 scripts/fetch_sec.py --model work/model.json --ticker <T1,T2> --years <Y0-3>-<Y0> --ua "<Name email>"` 取年报收入。
5. 写自下而上：每个玩家逐年 `revenue`（可选 `users`、`paying_users`），用来源或假设的表达式；`mix` 写地区、品类、客群分摊并在 `mix_basis` 写依据；加一个 `type: long_tail` 的长尾玩家。字段和语法查 `references/model-schema.md`。
6. 写自上而下：`topdown.cells` 按地区 × 客群写需求漏斗或支出池，`current` 与 `ceiling` 分开。先读 `references/sizing-logic.md`。
7. 对账：运行 `python3 scripts/run_all.py work/model.json`，看 09_勾稽。差距超过提示阈值的单元在 `reconciliation_notes` 写原因；超过阻断阈值说明口径不一致，回去修定义或数据，不许调参数凑数。
8. 校准：`calibration.leader_checks` 用龙头收入 ÷ 份额倒推市场，`external` 放第三方研报口径对比。
9. 趋势与情景：成熟型、成长型写 `scenarios.cases` 三情景的量、价、新场景、约束四个驱动，先读 `references/trends-scenarios.md`；前沿型写 `frontier`。
10. 结构与竞争：读 `references/structure-competition.md`，写 `narrative` 的结构、变化、竞争、3–5 条 KSF、至少 2 个证伪指标、2–3 个最脆弱假设。
11. 交付门：`python3 scripts/run_all.py work/model.json --strict`。完成标志：退出码 0，Excel 公式由 LibreOffice 独立重算 0 处不一致，应用与引擎 0 处不一致。没有 LibreOffice 时加 `--no-recalc` 并在回复里说明未做独立重算。
12. 回复：按 `references/output-spec.md` 的格式，附上 `<slug>-model.xlsx` 和 `<slug>-app.html`。

## 硬规则

- 不编数字。示意也不行。没有来源的数只能作为 `assumptions` 里的判断，带 `low`/`high`、`rationale` 和所依据的 `source_ids`。
- 表达式里的数字字面量只允许单位换算常数（0, 1, 2, 3, 4, 7, 10, 12, 24, 30, 52, 100, 365, 1000, 1e4, 1e6, 1e8, 1e9, 1e12）。分摊比例可以写数字，但必须有 `mix_basis`。
- 用户提供的数字（例如被测公司收入）记为 `sources` 行，`fact_type: "user_input"`，Excel 里显示为蓝字黄底；用户没给就留空并在确认卡里问，不默认填 0。
- 公司总收入不等于市场收入；只取相关业务时，乘一个显式的业务占比假设。
- 运行率只覆盖部分玩家时，明说覆盖比例（脚本会算 `rr.rev.coverage`）。
- 不为过检查改模型：不写乘以 0 的引用，不把需求侧假设调到和自下而上一致，不留空字段凑格式。警告要么用新证据解决，要么在回复里解释。需求侧只能靠倒推时标 `calibrated: true` 并在回复里说明“对账不独立”。假设的 `kind` 如实写（来源算出 = derived，可比市场 = analog，其余 = judgment）。
- 当前规模过半来自归因或判断（检查项 l2_judgment）时，回复先报可观测的核心，再报归因层，并点名决定标题数字的几个假设。
- 两条主线用了同一机构的数据时，回复里写“同源”，不说“交叉验证”。
- 不手改 xlsx 或 html。改 model.json 后重跑 `run_all.py`。
- 回复里的数字必须来自 `<slug>-summary.md`，与 Excel 一致。

## 参考文件

| 文件 | 什么时候读 |
|---|---|
| `references/sizing-logic.md` | 写自上而下单元、决定 L1/L2/SAM、做单位换算前 |
| `references/research-protocol.md` | 找玩家、筛选、写来源行前 |
| `references/data-sources.md` | 选数据源、判断可信度、用取数脚本时 |
| `references/structure-competition.md` | 写分摊、看集中度、写竞争与 KSF 时 |
| `references/trends-scenarios.md` | 写历史与三情景前 |
| `references/frontier-sizing.md` | frontier 模式必读；emerging 有新场景时也读 |
| `references/model-schema.md` | 写或排查 model.json 时 |
| `references/output-spec.md` | 交付前，以及用户问 Excel 或应用怎么看时 |
| `assets/example-model.json` | 第一次写 model.json 时照着改：全球 DBMS 成熟型真实案例，通过 `--strict`，来源都已逐条核对；文件较长，用 jq 或 Python 按块看（例如只看 `players[0]`） |

## 脚本出错时

- `validate_model.py` 报 ERROR：按 JSON 路径改 model.json；带 `check:` 的错误是模型检查（对账、分摊合计），不是格式问题。WARNING 不阻断交付（`--strict` 下也一样），但每条都要在回复里解释或用新证据消除，不要为消警告改模型。
- `run_all.py` 显示 DRAFT / NOT DELIVERABLE：文件已生成可用于排查，但不能交付，先修 CHECK 项。
- 公式不一致或错误值：不要改 Excel，把 `<slug>-check.json` 里的单元格与节点 ID 对照 `references/model-schema.md` 的“节点 ID”排查。
