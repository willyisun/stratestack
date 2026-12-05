# StrateStack

Reusable strategy skills for AI agents. 面向 AI Agent 的可复用战略研究技能。

## size-market v3

[中文](#中文) · [English](#english)

### 中文

`size-market` 为风投研究测算市场规模。它把研究结果落在一个 `model.json` 里，再由脚本生成两样东西：

- **带公式的 Excel**：15 张表，每个外部数字一行来源、每个判断一行假设，其余全是公式；改一个假设，整本表随之重算。
- **离线交互应用**：单个 HTML 文件，双击打开，不联网。可以看规模阶梯、地区 × 品类 × 客群的结构（可下钻）、玩家排名与份额变化、集中度、需求侧与供给侧对账、宏观底数，并在“假设实验室”里拖动假设实时重算。

测算框架：

| 层 | 含义 |
|---|---|
| L1 潜在规模（TAM） | 自上而下：人数 × 需求率 × 活跃 × 付费 × 客单价，或支出池 × 可拿份额 |
| L2 当前规模 | 自下而上：现有产品收入加总，含长尾 |
| L3 SAM / L4 份额 | 有被测公司时，按其可服务范围计算 |

- 分 10 个大区（国家级世界银行数据汇总）、产品品类和客群；用户规模和收入规模分开算。
- 过去三年历史，玩家份额此消彼长、新进入者贡献、CR3/CR5/HHI。
- 成熟型、成长型用三情景驱动（量 × 价 × 新场景 × 约束）；前沿型（今天很小或不存在的市场）用至少 3 个天花板镜头和以今天规模为起点的 S 曲线扩散，并逐条写清创造性假设。
- 防止凑数：校验器拦下没有来源的数字字面量、乘以 0 的“假引用”、按自下而上结果倒推的需求侧假设和空字段；摘要会写明当前规模里披露、第三方估计、推导、判断各占多少，以及两条主线是否同源；判断部分过半、几个天花板镜头都靠判断收口时会提醒。
- 交付前自动复核：LibreOffice 独立重算全部公式并与引擎逐格比对；浏览器引擎与 Python 引擎逐节点比对。
- 自带一个通过严格交付门的真实示例（全球 DBMS，来源逐条核对），可照着写。

#### 安装

下载 [size-market-v3.zip](dist/size-market-v3.zip)（SHA-256 `b470b73d04631578ced691c5a95f1493770a8f45af14ae16e4aa2a08c6750375`），解压得到 `size-market/` 文件夹，放进你所用 Agent 的技能目录：

| 环境 | 目录 |
|---|---|
| Codex | `~/.agents/skills/size-market/` |
| Claude Code | `~/.claude/skills/size-market/`（或项目内 `.claude/skills/`） |
| DeepSeek Harness | `~/.agents/skills/` 或项目内 `.dsh/skills/` |
| DeepSeek TUI | `~/.deepseek/skills/` |
| WorkBuddy | 在技能设置里上传 ZIP，或放到 `~/.workbuddy/skills/` |
| 其他支持 Agent Skills 的环境 | 该环境的技能目录 |

也可以用 `npx skills add willyisun/stratestack@size-market`。

运行环境：Python 3.9+ 和 `pip install openpyxl`；独立重算复核需要 LibreOffice（没有时脚本会提示，并在交付说明里注明未做独立重算）；Node.js 可选，用于应用复核。脚本只访问世界银行、IMF 和 SEC EDGAR 的公开接口，不执行远程代码，不需要密钥。

#### 用法示例

> 用 size-market 帮我测算全球 AI 视频生成工具市场，以 2025 年为基准，分地区、品类和客群，区分用户和收入，看过去三年变化和未来三年情景。

> 我们做一个跨平台创意工具，月活 1000 万、年化收入 3000 万美元，帮我算我们所在市场的规模和我们的份额。

### English

`size-market` sizes markets for venture research. Research lands in a single `model.json`; scripts then build:

- **A formula-driven Excel workbook** (15 sheets): one row per external number, one row per judgment, formulas everywhere else.
- **An offline interactive app** (one HTML file, no network): sizing ladder, drill-down structure by region × category × segment, player ranking and share shifts, concentration, demand-vs-supply reconciliation, macro base data, and an assumption lab that recalculates live.

Framework: L1 potential market (TAM, top-down from users, customers or spend pools), L2 current market (bottom-up sum of player revenue including the long tail), L3 SAM and L4 share when a subject company is given. Ten world regions built from country-level World Bank data, product categories and customer segments, users and revenue kept separate, three years of history, three driver-based scenarios, and a frontier mode for markets that are tiny or do not yet exist (at least three ceiling lenses, an S-curve calibrated to today's revenue, and explicit creative assumptions). The validator blocks unsourced literals, references multiplied by zero, demand-side assumptions back-solved from the bottom-up result and empty placeholder fields; the summary states how much of the current market rests on disclosures versus judgment and whether the two lines share a source, and warns when judgment is more than half of it or when every ceiling lens closes on a judgment. Before delivery, LibreOffice independently recalculates every formula and the browser engine is checked node by node against the Python engine. A worked, source-checked example (global DBMS) ships in `assets/`.

Install: unzip [size-market-v3.zip](dist/size-market-v3.zip) (SHA-256 `b470b73d04631578ced691c5a95f1493770a8f45af14ae16e4aa2a08c6750375`) into your agent's skills directory (see the table above), or `npx skills add willyisun/stratestack@size-market`. Requires Python 3.9+ with `openpyxl`; LibreOffice for the recalculation check; Node.js optional. Network access is limited to the World Bank, IMF and SEC EDGAR public APIs.

## Repository layout

```text
skills/size-market/
├── SKILL.md            # workflow (Chinese body, English field names)
├── references/         # sizing logic, research protocol, schema, output spec ...
├── scripts/            # new_model, fetch_macro, fetch_sec, validate, build, check, run_all
├── assets/             # regions, app template, browser engine, example model
└── agents/openai.yaml
dist/size-market-v3.zip   # current package
dist/size-market-v2.zip   # previous version, kept for reference
```

Version: `v3.0.0`
