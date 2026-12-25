# 公开数据集

本仓库通过 GitHub Actions 采集证券行情、宏观经济、新闻、天气和全球事件等公开数据。各类数据按分支发布，采集脚本和工作流保存在 `main` 分支。

## 分支

| 分支 | 内容 | 写入方 |
|---|---|---|
| `main` | 采集脚本与工作流 | 人工提交 |
| `data` | 行情、扫描结果、基金、债券、期货、宏观、休市安排、卫星与发射 | 下表中除 news、weather、events、qa、history、history-hk、history-index 外的工作流 |
| `history` | A 股各股上市以来的日线、分红与股本变动，单个提交覆盖 | `history.yml` |
| `history-hk` | 港股上市以来的日线、派息、拆合股与供股，单个提交覆盖 | `history-hk.yml` |
| `history-index` | A 股指数自基日以来的日线，单个提交覆盖 | `history-index.yml` |
| `news` | 最新 `news.json`，单个提交覆盖 | `news.yml` |
| `weather` | 最新 `weather.json`，单个提交覆盖 | `weather.yml` |
| `events` | 冲突与灾害事件 `events.json`，单个提交覆盖 | `events.yml` |
| `qa` | 沪深投资者互动问答，每只股票一个文件，单个提交覆盖 | `qa.yml` |

读取单个文件时，在 GitHub 切换到对应分支，打开文件并选择 **Raw**。例如，最新行情的元数据位于 `data` 分支的 `meta.json`。

## 工作流

| 工作流 | 脚本 | 产物 |
|---|---|---|
| `data.yml` | `update.py`、`index_history.py`、`etf_shares.py`，以及外部脚本 `scan`、`overseas`、`etf-market`、`company` | `meta.json`、`market.json`、`scan.json`、`store/`、`etf-szse/` 等 |
| `funds.yml` | 外部脚本 `funds.mjs` | `funds/` |
| `bonds.yml` | `bonds.py`、`cn_bonds.py` | `bonds/` |
| `futures.yml` | `futures.py` | `futures/` |
| `fred.yml` | `fred.mjs` | `fred.json` |
| `holidays.yml` | `holidays.py` | `holidays.json` |
| `sats.yml` | `sats.mjs`、`launches.mjs` | `sats.json`、`launches.json` |
| `history.yml` | `history.py` | `history` 分支，手动运行 |
| `history-hk.yml` | `history_hk.py` | `history-hk` 分支，手动运行 |
| `history-index.yml` | `history_index.py` | `history-index` 分支，手动运行 |
| `news.yml` | `news.py` | `news` 分支 |
| `weather.yml` | `weather.py` | `weather` 分支 |
| `events.yml` | `events.mjs` | `events` 分支；来源为维基百科每日时事、UCDP、GDACS、USGS、NASA EONET |
| `qa.yml` | `qa.py` | `qa` 分支；来源为深交所互动易、上证 e 互动，北京时间 8:00–24:00 每半小时更新 |
| `flights.yml` | `flights.mjs` | 按需采集全球航班快照，直接推送到指定接口，不写入仓库 |
| `space-assets.yml` | `space-assets.mjs` | 手动运行，产物供人工审核 |

写 `data` 分支的工作流使用同一个并发组 `daily-data`，避免同时推送。

## etf-szse 目录

`data` 分支的 `etf-szse/<年份>.json.gz` 保存深交所全部 ETF 的每日份额，格式为 `{日期: {代码: 份额（万份）}}`，最早到 2016-12-26。相邻两日相减为当日净申赎份额；份额拆分、合并也会造成跳变，使用时需剔除。

## history 分支

- `index.json`：每只股票的名称、上市日、首末交易日、根数、分红条数，以及核对结果 `check`。
- `stock/<代码>.json.gz`：单只股票，日期均为 `yyyymmdd` 整数。

| 字段 | 含义 |
|---|---|
| `d` `o` `h` `l` `c` | 日期、开、高、低、收，**不复权**，按列存放 |
| `v` `amt` `tr` | 成交量（手）、成交额（元）、换手率（%） |
| `adj` | `[除权日, 因子]`；某日价格乘以其后所有除权日的因子，即为前复权价 |
| `adjSkipped` `adjUnknown` | 与价格不符而未采用的早年除权日；缺少配股条款、未复权的除权日 |
| `dividends` | 分红送转，每 10 股口径；`source: tencent` 表示由腾讯标记补充 |
| `rights` `placements` | 配股、增发 |
| `capital` | 股本变动：`[日期, 总股本, 流通 A 股, 原因]` |
| `ipo` `names` | 发行信息、曾用名 |

因子按公告条款计算。早年配股若有股东未全额认购，与交易所除权价可能相差约 1%–3%。

## history-index 分支

文件结构与 `history` 相同，文件名带市场前缀（如 `stock/sh000001.json.gz`），`listed` 为首根 K 线日期，`adj` 恒为空，没有公司行为字段。

## history-hk 分支

文件结构与 `history` 相同，文件名为五位代码（如 `stock/00700.json.gz`），最早到 1980 年。不同之处：

| 字段 | 含义 |
|---|---|
| `v` `lot` `currency` | 成交量（股）、每手股数、交易币种；无成交的交易日也保留 |
| `adj` `adjCapital` | 全部因子；仅含拆合股、送股、供股与分派股份、不含现金派息的因子 |
| `adjFrom` | 此日期之前没有公司行为记录，价格**未复权**，可能有断层 |
| `dividends` | `cash` 为交易币种的每股现金，`est` 表示按同年汇率估算；`bonus` 为每股送转股数 |
| `splits` `rights` | 拆合股（`factor` 为价格倍数）、供股（`ratio` 为每股可供股数） |
| `distributions` | 分派其他公司股份，因子由 Yahoo 调整价反推 |
| `adjUnknown` `reused` | 无法计价而未复权的事件；因代码曾属其他公司而剔除的根数 |

## qa 分支

`stock/<代码>.json` 的 `items` 按答复时间从新到旧排列，每只股票最多 60 条、保留一年，不含提问者信息。没有问答的股票没有文件。

| 字段 | 含义 |
|---|---|
| `id` | `z` 开头为深市，`h` 开头为沪市 |
| `q` `a` | 提问、公司答复 |
| `qt` `at` | 提问、答复时间（秒）。沪市页面只给相对时间，首次回补的近期答复可能有一小时误差 |

## Actions secrets

| 名称 | 用途 |
|---|---|
| `APP_REPOSITORY` `APP_DEPLOY_KEY` | 外部脚本仓库的 `owner/repo` 和只读部署密钥，供 `data.yml` 与 `funds.yml` 使用 |
| `IWENCAI_API_KEY` | 问财 OpenAPI，`cn_bonds.py` 使用 |
| `OPENSKY_ID` `OPENSKY_SECRET` | OpenSky API，`flights.mjs` 使用 |
| `FLIGHTS_URL` `FLIGHTS_KEY` | 航班快照的推送地址与密钥，`flights.mjs` 使用 |
| `WISBURG_KEY` | 智堡研报 MCP，`cn_bonds.py` 使用 |

密钥只保存在 Actions secrets，不写入代码、日志或 artifact。

## 本地运行

```bash
python3 -m unittest discover tests
python3 pipeline/news.py .tmp-news.json
```
