# 数据源与取数脚本

选数据源、判断可信度、使用取数脚本时读。

## 内置脚本

| 脚本 | 数据 | 说明 |
|---|---|---|
| `scripts/fetch_macro.py --model M` | 世界银行国家级指标，IMF DataMapper 补缺 | 默认取人口、15–64 岁人口、65 岁以上人口、联网比例、联网人口、GDP、人均 GDP、居民最终消费、劳动力。`--extra CODE:WB_CODE:unit_kind:agg` 加指标（例如移动订阅 `IT.CEL.SETS`）。`--no-imf` 不用 IMF 补缺。 |
| `scripts/fetch_sec.py --model M --ticker T --years A-B --ua "Name email"` | SEC EDGAR XBRL 年报收入 | 优先日历年框架 CY<年>，否则取该年结束的财年；写入 `S_SEC_<TICKER>_<YEAR>`。只给公司总收入，业务占比要另做假设。 |

两个脚本只访问 api.worldbank.org、www.imf.org、www.sec.gov、data.sec.gov，不需要密钥。SEC 要求在 User-Agent 里写联系人；用户没给时向用户要，或让用户设环境变量 `SEC_USER_AGENT`。

宏观数据规则：当年没有观测值时取 6 年内最近的较早年份（`carried_forward`），没有再取较晚年份（`carried_back`），Excel 里显示为灰色斜体，不插值。地区汇总只加有数据的国家，缺失国家人口占比较高时 `validate_model.py` 会警告。

## 其他常用来源（需要自己检索）

- 公司：年报、招股书、投资者日材料、业绩会纪要；港股和 A 股用交易所披露网站；日韩用 EDINET、DART。
- 私营公司：官方公告、融资新闻稿、可信媒体引述的 ARR 或收入；注意是年化收入还是当年收入。
- 应用与网页：应用商店收入与下载监测、网页流量监测，用于长尾和地区分摊，不直接当收入。
- 行业：行业协会、监管机构统计、方法公开的研究报告。研报数字只做校准，写清口径。
- 宏观补充：OECD、各国统计局、国际电信联盟。

## 可信度与使用方式

| 情况 | confidence | 用法 |
|---|---|---|
| 审计财报、官方统计、口径一致 | High | 直接进玩家收入或基数 |
| 业绩稿、监测机构、透明推导 | Medium | 进收入时配业务占比或换算假设 |
| 媒体转述、旧数据、口径不符 | Low | 只做边界或校准，并在区间里体现 |

同一指标有多个来源时，选口径最匹配的作点值，其余放进 `calibration.external` 或作为假设区间的依据。
