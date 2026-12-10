# 观澜 · A股实时投研工作台（v0.2.0）

个人单机使用的 A 股实时监控与投研工作台。默认只报上升异动与利好新闻催化
（下跌异动为可选开关，默认关），不自动下单、不提供买卖指令。
数据为免费非官方接口，仅供个人研究参考。

## 六大核心能力

1. **全市场实时监控**：行情快照、板块、上升异动与自选股跟踪；快照完整性校验失败时保留上一完整快照，不以残缺数据冒充完整结果。
2. **9 源新闻与政策上下文**：新浪、华尔街见闻、同花顺、上市公司公告、深交所互动易、传闻/澄清、微博热搜、央视政策新闻、各地本地新闻；按可信度分层，传闻标注未证实、澄清不作利好。
3. **选股与个股研判**：短线/长线双榜、证据链、研究时点与历史回放、双剧本路由、数据缺失降级锁和大白话总结；规则评分透明展示，不自动下单。
4. **财报排雷与机构信号**：财报核查、定量红黄线、龙虎榜/大宗/资金流档位统计；资金流与量价信号均为统计或推断口径，不是真实账户数据。
5. **交易纪律与复盘工具**：手动持仓纪律、选股胜率自校准、竞价分析、情绪温度历史、公告 PDF 解析、研究笔记与策略回测。
6. **本地集成与运维**：只读 MCP（9 个工具）、可选 Webhook 简报与复盘哈希锁定、SQLite 备份/恢复、数据源熔断与系统自检。

## 功能明细

- **AI自动分析**：短线/长线双榜，行情+新闻催化+机构动向+量价信号四维融合评分
- **机构与主力信号**：龙虎榜机构/股通席位净买净卖、大宗折价、北向每日净买已停止披露说明、东财H5资金流四档净额主力净流入/流出榜、量价进场/低吸/撤离推断
- **个股财报核查**：三大报表11项规则核查（扣非、现金流含金量、资本开支、ROE、应收存货等）
- **知识库**：110条（书籍/大鳄/行为金融/人性心理/财报估值/宏观政策/制度事件/行业框架/回测陷阱等13类；含人设四大铁律+五步解剖+语感风控6条 ashare-09~14）
- **事件分析 / 研究笔记 / 策略实验室**：新闻异动自动标签关联知识、本地笔记、四策略日K回测
- **全市场搜索**：按名称/代码模糊搜索（含非交易时段）
- **SSE实时推送**：`/api/v1/stream` 推送行情摘要/异动/新闻，前端自动重连、轮询兜底
- **ECharts图表**：涨跌家数分钟线、板块涨幅条形图、个股日K蜡烛图、回测净值曲线
- **在线备份/恢复**：数据源状态页下载 SQLite 在线备份、上传恢复（完整性+表结构校验）
- **下跌异动开关**：页眉开关（默认关，持久化），开启后报急跌/放量下跌/新跌停/炸板/板块急跌
- **自选股**：个股页加入自选，驾驶舱展示，持久化保存
- **状态持久化**：设置/快照摘要/异动冷却/自选落 SQLite，重启可恢复
- **价格预警**（turn32合并）：个股页按大白话支撑/压力位（日内低/高点）
  一键或自定义价位创建突破/跌破预警，落 SQLite（迁移
  `0003_price_alerts`），采集每轮与查询时评估、触发一次并 SSE 推送；
  只提醒、不自动下单（`/api/v1/alerts`）
- **系统自检/自选推送摘要**（turn32合并）：`GET /api/v1/system/selftest`
  汇总数据库/行情新鲜度/采集器/数据源/知识库；`GET /api/v1/push/digest`
  只含自选的异动+新闻催化（传闻未证实不作催化）+窗口内触发预警，
  自选为空则全空
- **异动历史/统计**（turn21合并）：落库异动按日/类型/代码回放、日期清单、
  按类型与个股/板块高频统计（`/api/v1/anomalies/history|days|stats`）
- **选股榜单历史/每日播报**（turn21合并）：短/长榜按日存快照、两期对比
  （新进/跌出/名次变化）、每日播报文本（`/api/v1/analysis/picks/*`）
- **分析卡/规则研报**（turn21合并）：个股六维聚合卡与带证据引用（f1..fn）
  的确定性规则报告，无外部 LLM 密钥、不外发数据；传闻标注未证实、
  澄清否认不作利好（`/api/v1/stocks/{symbol}/analysis-card|research-report`）。
  五维之后、风控提醒之前有「大白话总结」（`plain_summary` 字段，分析卡
  与研报同文）：说人话讲清现在姿态、盯什么价位/信号、什么情况离场、
  仓位轻重；价位只用真实日内高低点，缺数据明说降级、不编价位
- **研究笔记关联个股**：笔记可带 symbol 并 PATCH 修改、按 symbol 过滤

- **市场驾驶舱**：八大指数、涨跌家数、成交额、中位涨跌、行业板块热力图、
  上升异动榜、利好新闻流
- **板块页**：49 个行业板块 + 172 个概念板块（涨跌幅、成交额、龙头），
  点击板块（或驾驶舱热力块）下钻成分股：新浪板块 node 接口
  （2026-12-03 实测 new_blhy 19 只与板块表计数/龙头一致、gn_hwqc 97 只；
  同期东财 push2 返回 502、push2delay 断连，故未采用），60 秒缓存，
  数据源失败时明确标注陈旧缓存或报错，不编造（
  `GET /api/v1/boards/{code}/constituents`）
- **个股查询**：按代码/名称查当前快照（价格、涨跌幅、高低开收、成交额）
- **数据源状态页**：各数据源健康、最后成功时间、延迟与错误
- **涨停复盘**：昨日（最近已落库交易日）涨停样本今日晋级率/收红率/
  赚钱效应、连板梯队、打板近似收益；样本非上一交易日时标注间隔，
  打板收益假设涨停价买入现价卖出，不代表排队真实成交、不含费用滑点
  （`GET /api/v1/market/limit-review`）
- **异动原因卡**：每只异动股汇总公告/新闻/板块/政策出处与可信度；
  传闻标注未证实、澄清不作利好、政策只作上下文、无明确催化明说；
  证据窗为异动前48小时至后2小时，异动后发布单独标注
  （`GET /api/v1/anomalies/reason-cards`）
- **一句话选股+条件选股器**：中文解析财务/市值/涨跌/成交/板块条件，
  解析结果可视可改、无法解析明示；财务条件只判定已取到真实披露
  摘要的股票，缺失排除并计数，候选池截断明示
  （`POST /api/v1/screener/parse|run`）
- **事件风险日历**：财报预约/解禁/分红/股东增减持/质押/融资融券
  统一时间线（东财数据中心公开报表，2026-12-07 实测）；质押与
  两融为最新披露快照并标注，单源失败标 source_down 不静默消失；
  自选过滤只是展示，不改变只推自选（`GET /api/v1/events/calendar`）
- **估值相对坐标**：3-5年 PE/PB 历史分位（原始价/已披露每股净资产
  与 TTM 每股收益，按披露日对齐的近似口径）+ 同板块（东财行业
  映射）PE/PB 中位数偏离，缺数据明示
  （`GET /api/v1/valuation/coordinate`）
- **选股榜增补**：长线 Top30 轻量排雷前置（红线剔除并单列、黄线
  重扣、缺数据降级）；短线板块涨停共振加分（真实成分股成员关系，
  同板块涨停≥2家）与情绪温度过滤（冰点提高入选门槛，温度无数据
  不设门槛并明示）
- **校准分桶修复**：连续维度按样本33/66分位数三分位，量价按
  进场/低吸/中性/撤离类别，缺失排除并计数，样本不足明示
- **回测增补**：除权连续价统一标记（缺原始价时用前复权价/入场
  因子，现金分红近似计入未扣分红税）；真实非对称成本（佣金/
  印花税0.05%/滑点/最低5元开关，现金记账）；多股组合回测
  （最大持股/单票上限/现金闲置）；择时开关（沪深300 20日线或
  情绪阈值，只闸新开仓，数据缺失拦截并计数）
  （`GET /api/v1/backtest` 增参数、`POST /api/v1/backtest/portfolio`）
- **纪律闭环**：止盈/移动锁利、行业集中度、情绪总仓位上限
  （温度映射明示）、买入计划到平仓归因并与校准衔接
  （迁移 `0016_discipline_plan`）

## 数据与规则（已实测架构）

- 全市场行情：股票代码表缓存（新浪分页接口获取）+ `hq.sinajs.cn`
  批量报价（每批 800 只、16 线程并发，板块/指数与报价重叠抓取），
  分页抓取只作回退且锁定同一快照（页数/条数/身份集合/首尾计数
  一致才发布，漂移即拒绝）；快照校验零容差，缺失/重复/额外任一
  即拒绝发布并保留上一完整快照。请求带浏览器 UA 与 Referer，
  GBK 解码
- 采集配置说明：本地包默认行情轮询 15 秒、批量每批 800 只、
  线程池上限 16。这与聊天监控线的 700 只/批、8 并发不同——
  本地包是单机工作台（板块/指数并行、页面即时刷新），监控线是
  长驻后台进程（更保守以降低源站压力）。采集耗时随网络与源站
  状态变化，README 不承诺固定秒数；Windows 盘中连续采集
  成功率/p50/p95 与手机实机仍未验证，需目标主机实测
- 板块：新浪行业表（49）+ 概念表（172）
- 资金流四档净额（2026-12-03 实测接入）：东财 push2 clist 同期
  返回 502，改用 H5 接口 `emdatah5.eastmoney.com/dc/ZJLX/getZDYLBData`
  （fields=f12,f14,f2,f3,f62,f184,f66,f72,f78,f84，pz 上限 100/页，
  fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23，带 H5 Referer；实测
  total=5566、单页约 0.9–1.5 秒）。`services/fund_flow.py` 全市场
  分页拉取（8 并发、300 秒缓存、失败回退陈旧缓存并标注 stale、
  部分分页失败标 complete=false+缺页清单，不静默截断），提供
  per-stock 四档/主力净额映射与主力净流入/流出 Top 榜，接入
  `GET /api/v1/capital/signals` 的 `fund_flow` 段（榜单+来源/口径/
  覆盖标注；单股查 `GET /api/v1/capital/fund-flow/{code}`）。
  口径：四档为东财按单笔金额分档统计（主力=超大单+大单），
  非真实账户/席位数据，与量价推断口径不同；**只作证据/展示，
  不参与 AI 评分权重**（未经样本外验证不擅自改规则）
- 未接入数据源（2026-12-03 实测/核查）：问财
  `iwencai.com/gateway/aime/stream-query` 本环境两次超时
  （10–12 秒），不接入；tushare/neodata/wudao 无凭据，不接入。
  后续有凭据或接口恢复再评估，不预埋假数据
- 腾讯日K成交量单位归一（2026-12-03 实测）：科创板 688/689
  腾讯量已是股（sh688146 腾讯 25489580=新浪股数），其余板块
  是手（sh600601 腾讯 5164552 手 vs 新浪 516455229 股）。
  `parse_tencent` 按 6 位代码归一为股（688/689 保持、其余×100，
  含北交所/指数形态），与新浪日K股口径一致；trend 日K经
  `backtest.fetch_daily` 继承修复，分时量为新浪/同花顺非腾讯
- 出站代理策略：默认显式禁用系统/环境代理（httpx
  `trust_env=False`、urllib 回退 `ProxyHandler({})`），避免
  本机机场/Clash 等系统代理静默改道或打断国内数据源；
  数据源与可选 LLM 出口统一此策略。确需走代理的环境
  （如出口必须经代理的沙箱）启动前设 `GUANLAN_USE_PROXY=1`
  恢复环境代理（切换后连接池自动重建）
- 新闻（9 个公开渠道并行抓取，单源失败不影响其他源）：新浪 7×24、
  华尔街见闻 A 股频道、同花顺快讯（媒体）、上市公司公告（官方）、
  深交所互动易公司回复（只对回复打分，套话回复降权）、传闻/网传文章
  （标注「传闻·未证实」）、微博热搜（社交舆情）、央视新闻经济+国内频道
  （政策方向，economy/china JSONP 按文章 id 去重）、各地本地新闻
  （中新网 RSS 按省份/城市与政策产业相关词过滤）。每条带可信度标签
  official/policy/local_policy/company/media/rumor_unverified/social，
  按利好催化关键词打分过滤，利空词（减持、业绩下滑、处罚等）否决；
  央视与本地新闻只作政策/产业方向上下文，不单独等同买入信号
- 异动只报上升：新涨停；3 分钟涨 ≥3% 且成交增量 ≥1 亿；
  涨 ≥1.5% 且增量 ≥3 亿；上升趋势（主板当日 ≥5% / 创业板科创板 ≥10%
  且贴近日高放量上攻）；板块急涨（行业 ≥0.8pp / 概念 ≥1.2pp）与
  日内强势（行业 ≥3.5% / 概念 ≥5%）。同股同类 15 分钟冷却
- 交易时段门控：周一至周五 09:30–11:30、13:00–15:00（Asia/Shanghai），
  午休停抓；行情每 15 秒、新闻每 30 秒；数据源失败指数退避
- 存储：SQLite（WAL），schema 由 Alembic 迁移管理（启动自动 `upgrade head`）；
  存 1 分钟聚合、异动/新闻事件、数据源健康、代码表缓存、笔记、设置、
  快照摘要、异动冷却与自选；15 秒全市场全量快照只放内存，避免数据库爆炸

## 环境要求

- Windows 10/11（`scripts\dev.ps1`），或 macOS / Linux
  （`scripts/dev.sh`），或 Docker（见下「Docker 部署」）
- Python 3.11+（Windows 安装时勾选 Add to PATH）
- Node.js 20.19+ 或 22+（含 npm；jsdom/eslint 当前版本要求
  `^20.19.0 || ^22.13.0 || >=24`，脚本对低于 20.19 的 20.x 会提示）

## 启动

在项目根目录打开 PowerShell：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
```

脚本会先自检 Python 3.11+/Node 20.19+（或 22+）/8000 端口占用，再建虚拟环境、
按锁文件装依赖、构建前端并启动后端；任一步失败会明确报错并停止。
安装进度直通终端显示（不再静默）。依赖与前端源码未变时，按锁文件/
源码哈希跳过 `pip install`、npm 安装与前端 build，秒级启动；
强制重装/重建加 `-ForceInstall` / `-ForceBuild`。
然后浏览器打开 <http://127.0.0.1:8000>。

官方 PyPI 慢或超时时走国内镜像（清华源）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 -UseChinaMirror
# 或指定其它镜像：-PipIndexUrl <url>（也可设环境变量 GUANLAN_PIP_INDEX_URL）
# npm 慢时：-NpmRegistryUrl <url>（也可设 GUANLAN_NPM_REGISTRY）
```

非交易时段页面会显示“未采集”，这是门控的正常行为。
如需在非交易时段调试采集，启动前设置环境变量：

```powershell
$env:GUANLAN_FORCE_COLLECT = "1"
```

macOS / Linux 对应脚本（参数与 ps1 对齐，另有 `--hot` 热更新模式）：

```bash
./scripts/dev.sh            # --china-mirror / --force-install / --force-build
./scripts/check.sh          # 同上，另有 --skip-install
```

## Docker 部署

多阶段构建（node:22-alpine 构建前端 + python:3.11-slim 运行时，
非 root 用户 `guanlan`，uvicorn 监听 8000）：

```bash
cp .env.example .env        # 按需改端口/可选密钥，勿提交 .env
docker compose up -d --build
# 浏览器打开 http://127.0.0.1:8000
docker compose ps           # healthcheck 探就绪 /api/v1/system/ready
```

- 数据持久化在命名卷 `guanlan_data:/data`（SQLite db/wal/shm 与
  采集锁都在卷内；勿用 NFS/SMB 挂载 WAL 数据库）。
- `TZ=Asia/Shanghai`、`GUANLAN_USE_PROXY=0`（默认直连，不走系统
  代理；需代理时在 `.env` 改 1 并填 HTTP_PROXY/HTTPS_PROXY）。
- `stop_grace_period: 15s` 给 SQLite WAL checkpoint 留优雅停止时间。
- 构建加速：`PIP_INDEX_URL` / `NPM_REGISTRY` build-arg 可传国内镜像。
- healthcheck 探就绪 `/api/v1/system/ready`（数据库不可用返回
  503、容器标 unhealthy；休市行情陈旧不误报）。发布门禁
  `/api/v1/system/gate` 另判盘中行情新鲜度；存活探活
  `/api/v1/system/live` 不碰数据库。数据源健康细节看
  `/api/v1/system/selftest` 与「数据源状态」页。

### 云服务器生产部署（Caddy HTTPS + Basic Auth）

`docker-compose.prod.yml` + `deploy/Caddyfile`：8000 仅绑定
`127.0.0.1` 不裸露公网，公网入口走 Caddy 自动 HTTPS 证书 +
全站 Basic Auth，`/api/v1/stream` SSE 关闭代理缓冲
（`flush_interval -1`）保证实时事件不被卡住。需 Docker
Compose v2.24+（`!override` 标签）。

1. **域名与防火墙**：域名 A 记录指向服务器公网 IP；云安全组/
   防火墙仅放行 22（SSH）/80/443，确认 8000 未对外放行。
2. **生成密码哈希写入 `.env`**（勿提交 `.env`）：

   ```bash
   docker run --rm caddy:2-alpine caddy hash-password --plaintext '你的强密码'
   ```

   在 `.env` 填 `GUANLAN_DOMAIN`、`GUANLAN_AUTH_USER`（默认
   admin）、`GUANLAN_AUTH_HASH`；注意 Compose 把 `$` 当变量
   引用，bcrypt 哈希里的每个 `$` 须写成 `$$`
   （如 `$2a$14$xxxx` → `$$2a$$14$$xxxx`）。
3. **叠加启动并验证监听**：

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
   ss -tlnp | grep 8000   # 应仅监听 127.0.0.1:8000，无 0.0.0.0:8000
   ```
4. **验证 HTTPS/鉴权/SSE**：首次启动约 10–30 秒自动签发证书；
   浏览器打开 `https://你的域名` 应弹出 Basic Auth 登录框，
   登录后驾驶舱正常加载；开发者工具 Network 面板确认
   `/api/v1/stream` 为 200 且持续收到实时事件。

**无域名方案**：不启动 caddy，只保留 prod 覆盖段的
`127.0.0.1:8000` 绑定，本机用 SSH 隧道
`ssh -N -L 8000:127.0.0.1:8000 user@服务器IP` 后打开
`http://127.0.0.1:8000`，或装 Tailscale 走内网访问，
零公网暴露面。

## 质量门禁（lint + 测试 + 构建）

```powershell
powershell -ExecutionPolicy Bypass -File scripts\check.ps1
# 官方源慢时同样可加 -UseChinaMirror / -PipIndexUrl / -NpmRegistryUrl
```

依次跑：ruff（后端）→ pytest（后端）→ eslint（前端）→ tsc 类型检查
→ vitest（jsdom + Testing Library）→ 前端构建（源码未变时跳过
vite build，但 tsc 每次都跑；`-ForceBuild` 强制重建）。
当前后端全量测试为 355 项通过（2026-12-07 本地核对）；该数字会随
测试增删变化，以实际命令输出为准。

## 依赖锁文件与 CI

- 依赖声明三处一致：`backend/pyproject.toml`、`backend/requirements.txt`、
  `backend/requirements-dev.txt`（同一组 specifier）；实际安装走锁文件
  `backend/requirements.lock` / `backend/requirements-dev.lock`
  （`uv pip compile --universal --python-version 3.11` 生成的跨平台锁，
  含 Windows 必需的 `tzdata`；dev 锁在运行时锁约束下生成，版本一致）。
  改依赖时三处一起改并重新生成两份锁，勿只改一处。
- `.github/workflows/ci.yml` 三 job：backend（Ubuntu/Windows ×
  Python 3.11/3.12，ruff + pytest）、frontend（Ubuntu/Windows，
  eslint + tsc + vitest + build，Node 22）、docker-smoke（构建镜像
  并启动容器探活 selftest）。
- ruff/eslint 已锁定零警告（2026-12-04 lint 清理）：ruff
  select=[E9,F,I,B904,E402,E731] 无 ignore；eslint any/未用变量/
  exhaustive-deps 均为 error 且 lint 带 `--max-warnings 0`
  （5 处有意 exhaustive-deps disable 逐处注释保留；React Compiler
  系列规则暂不全开）。

## 手动启动（不用脚本）

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.lock
# 官方源慢时加镜像：-i https://pypi.tuna.tsinghua.edu.cn/simple
cd ..\frontend
npm install
npm run build
cd ..\backend
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

开发模式（前端热更新）：后端照常启动，另开终端 `cd frontend; npm run dev`，
打开 <http://127.0.0.1:5173>（已配置 /api 代理）。

## 目录结构

```text
a-share-workbench/
├── backend/
│   ├── app/
│   │   ├── main.py          # FastAPI 入口与路由
│   │   ├── collector.py     # 15秒行情 / 30秒新闻采集、交易时段门控、退避
│   │   ├── database.py      # SQLite WAL：分钟聚合/异动/新闻/健康/代码表
│   │   ├── sources/
│   │   │   ├── sina.py      # 新浪行情：批量报价、分页回退、板块表、指数
│   │   │   └── news.py      # 9源新闻（媒体/公告/互动易/传闻/热搜/央视政策/各地本地）、可信度、利好打分
│   │   └── services/
│   │       ├── anomaly.py   # 上升异动规则与冷却
│   │       └── market.py    # 内存行情状态与市场汇总
│   └── tests/               # 解析器、异动规则、新闻打分、API 测试
├── frontend/                # React + TypeScript + Vite
├── scripts/
│   ├── dev.ps1              # 一键安装并启动
│   ├── check.ps1            # lint + 测试 + 构建检查
│   └── Guanlan.Common.psm1  # 两脚本共用：自检/进度/哈希跳过/镜像参数
└── README.md
```

## API

- `GET /api/v1/market/overview` 市场总览（指数、涨跌家数、成交额）
- `GET /api/v1/quotes?sort=pct&q=600519` 个股列表/搜索
- `GET /api/v1/stocks/{symbol}` 个股详情（如 sh600519）
- `GET /api/v1/boards?kind=industry|concept` 板块列表
- `GET /api/v1/boards/{code}/constituents` 板块成分股下钻（code 如
  new_blhy/gn_hwqc；含 source/fetched_at/stale/error 标注）
- `GET /api/v1/anomalies` 上升异动
- `GET /api/v1/events` 利好新闻
- `GET /api/v1/system/sources` 数据源健康
- `GET /api/v1/capital/signals` 机构与主力信号（龙虎榜机构净买/净卖、大宗折价、北向披露口径说明、`fund_flow` 东财H5四档净额主力净流入/流出榜、量价进场/低吸/撤离推断）
- `GET /api/v1/capital/fund-flow/{code}` 单股东财H5四档/主力净额（全市场缓存映射查询，含来源/口径/stale/complete 标注）
- `GET /api/v1/analysis/picks` AI自动分析四维融合双榜
- `GET /api/v1/stock/{code}/financial-check` 单股财报核查
- `GET /api/v1/knowledge` / `GET /api/v1/knowledge/{id}` 知识库
- `GET /api/v1/events/analysis` 事件标签与关联知识
- `GET/POST/DELETE /api/v1/notes` 研究笔记
- `GET /api/v1/backtest?symbol=600519&strategy=ma_breakout` 策略回测
- `GET /api/v1/stream` SSE 实时推送（market/anomaly/news 事件，心跳保活）
- `GET/PUT /api/v1/settings` 设置（下跌异动开关，默认关）
- `GET/POST/DELETE /api/v1/watchlist` 自选股
- `GET/POST/DELETE /api/v1/alerts` 价格预警（`POST /api/v1/alerts/evaluate`
  手动评估；只提醒不下单）
- `GET /api/v1/system/selftest` 系统自检（数据库/行情新鲜度/采集器/数据源）
- `GET /api/v1/push/digest?minutes=30&limit=10` 自选推送摘要（只含自选）
- `GET /api/v1/system/backup` 下载在线备份；`POST /api/v1/system/restore` 上传恢复（校验后执行）
- `GET /api/v1/briefings` / `GET /api/v1/briefings/{id}` 锁定简报（哈希验证）
- `GET /api/v1/market/history` 涨跌家数分钟聚合；`GET /api/v1/stock/{code}/kline` 日K
- `GET /api/v1/market/limit-review` 涨停复盘；`GET /api/v1/anomalies/reason-cards` 异动原因卡
- `POST /api/v1/screener/parse` / `POST /api/v1/screener/run` 一句话选股与条件筛选
- `GET /api/v1/events/calendar?scope=watchlist|market&days=30` 事件风险日历
- `GET /api/v1/valuation/coordinate?symbol=600519` 估值相对坐标
- `POST /api/v1/backtest/portfolio` 多股组合回测；`GET /api/v1/backtest` 支持
  `real_costs/min_commission_on/slippage/timing_mode` 参数
- `POST /api/v1/positions/{id}/close` 平仓归因；`GET /api/v1/positions/closed` 已平仓

## 数据库迁移（Alembic）

启动时自动执行 `alembic upgrade head`（含旧版无迁移记录的库，初始迁移
用 `IF NOT EXISTS` 建表，不丢数据）。加列/改表流程：

```powershell
cd backend
.venv\Scripts\alembic revision -m "add xxx column"
# 编辑 migrations\versions\<新文件>.py 的 upgrade()/downgrade()
.venv\Scripts\alembic upgrade head
```

## 部署边界（多 worker：单采集者 + 只读 worker）

默认单 worker 即可。手动加 `--workers N` 时，文件锁
（默认 DB 同目录 `guanlan.db.collector.lock`，可用
`GUANLAN_COLLECTOR_LOCK` 指定）保证**只有一个 worker 采集**，其余为
只读 worker：每 5 秒从 SQLite 重载市场摘要/异动/新闻，SSE 只发
hello/心跳/周期市场摘要，前端轮询兜底；`/api/v1/health` 的
`collector_role` 显示 collector/readonly/disabled；DB 初始化/迁移
同样用文件锁串行化，避免多 worker 在新库上竞态。限制（不假装全支持）：
全市场报价与板块快照只在采集 worker 内存中，只读 worker 的板块列表/
报价列表为空（成分股下钻、个股搜索、财报等按需接口不受影响）；
采集 worker 退出后锁自动释放，但已运行的只读 worker 不会自动接管
采集，需重启。个人单机仍推荐单 worker。

## LLM 研报（可选，默认关）

个股研报默认是本地规则引擎，不外发任何数据。可选接入
OpenAI 兼容接口（环境变量，**不要把真实 key 写进代码/README**）：

```powershell
$env:GUANLAN_LLM_ENABLED = "1"          # 默认 0（关）
$env:GUANLAN_LLM_API_KEY = "<你的key>"  # 只放环境变量
$env:GUANLAN_LLM_MODEL = "<模型名>"
$env:GUANLAN_LLM_BASE_URL = "https://api.openai.com/v1"  # 默认值；远程必须 https，http 只允许 localhost 本地模型
# $env:GUANLAN_LLM_TIMEOUT = "30"       # 可选，秒
```

启用且 key/model 齐全时，**外发范围仅限**该次研报的单股分析卡摘要：
代码/名称、行情、财报核查状态、关联新闻文本及可信度标签、异动、
风险与编号证据。笔记、自选、设置、备份、本地路径永不外发。
未启用/缺 key/缺 model/调用失败时自动回退规则研报并在报告中注明；
传闻标注未证实、澄清不作利好的规则在提示词中同样强制，提示词同样
要求五维之后、风控提醒之前加「大白话总结」段（价位只用证据卡真实
数据）。响应 `plain_summary` 始终是规则版大白话总结；LLM 正文已含
其大白话段时前端不重复展示规则版，正文缺失时才回退展示。

## 前端结构与测试

`frontend/src/`：`App.tsx` 页面组装，`lib/`（format/labels/watchlist
纯函数）、`hooks/usePoll.ts`、`components/`（板块表/成分股下钻/自选表）。
前端测试 vitest + jsdom + @testing-library/react（格式化/标签/自选/
组件与页面冒烟，交互测试可直接用 Testing Library `render`；
`frontend/test-setup.ts` 注册 jest-dom 断言与自动 cleanup）：
`cd frontend; npm test`。前端 lint/类型检查：`npm run lint`（eslint
flat config）、`npm run typecheck`（tsc）。后端契约测试（固定样本、
不访问网络）在 `backend/tests/test_contracts.py`。
`scripts/check.ps1` 一并跑全部检查。

## 数据源韧性与可选 Tushare（2026-12-04）

设计文档：`docs/data-source-resilience-design.md`。已落地：

- `http_client` 仅幂等 GET 有界短重试：超时 / RemoteProtocolError /
  502/503/504 最多重试 2 次（0.3s/0.8s + 抖动）；401/403/404/429
  与非 GET 永不重试。
- 契约校验（`backend/app/resilience.py`）：新浪批量（sh/sz/bj 前缀、
  字段 ≥32、有效价 ≥95%）、腾讯日 K 结构、东财 H5 降级判定。
  漂移抛 `ContractDriftError` 并附截断样本头，不解析垃圾数据。
- 每数据源独立熔断器 CLOSED/OPEN/HALF_OPEN：连续 3 次失败或单次
  漂移/403/429 开路，冷却 60→180→600s（漂移 1800s），半开单探针。
  新浪批量熔断时自动走分页列表，新闻单渠道熔断不拖死其余渠道，
  东财 H5 熔断时降级 stale/空态标注。健康输出
  （`/api/v1/system/sources`、selftest）带 `error_type` /
  `breaker_state` / `sample_payload_head`。
- 可选 Tushare 风险因子（质押/30 天解禁/研发资本化，
  `backend/app/services/risk_factors.py`）：`GUANLAN_TUSHARE_TOKEN`
  默认空 = 零密钥静默跳过、不发请求、检查保持「无数据」降级锁；
  配置后按 `GUANLAN_TUSHARE_QPS`（默认 2.0）限流 + 24h 缓存接入
  排雷红黄线，缺字段绝不编造。质押为全公司口径（非控股股东口径），
  详情中已注明。

## 本地 MCP 底座 + Webhook 简报（2026-12-04）

### MCP Server（只读，stdio）

把观澜的本地投研数据暴露给任意 MCP 客户端（Claude Desktop/Code、
Cursor 等），数据不出本机。手写 JSON-RPC 2.0 stdio 协议
（`initialize`/`tools/list`/`tools/call`），零新依赖。
只读工具：`market_snapshot`、`stock_quote`、`stock_card`
（排雷核查+证据编号+降级锁）、`financial_check`、`watchlist`、
`news_events`（带可信度、传闻标注未证实）、`knowledge_search`
（带引用）、`picks`、`institution_signals`（量价推断非真实账户）。
**不暴露任何写操作**：无自选/预警/笔记写入、无备份恢复、无下单。
缺数据明示无数据，不编造。

客户端配置示例（路径按本机仓库位置改）：

```json
{
  "mcpServers": {
    "guanlan": {
      "command": "bash",
      "args": ["/path/to/guanlan-a-share-workbench/scripts/guanlan-mcp.sh"],
      "env": { "GUANLAN_DB": "/path/to/guanlan.db" }
    }
  }
}
```

Windows 把 command 换成 `powershell`、args 换成
`["-File", "C:\\path\\to\\scripts\\guanlan-mcp.ps1"]`。
也可直接在 `backend/` 下跑 `python -m app.mcp_server`。
进程启动时以与主服务相同的 `.init.lock` 串行化数据库初始化/迁移，
再从 SQLite 载入采集器落库的市场摘要/异动/新闻；工具调用时按
TTL 热刷新（默认 5 秒，可用 `GUANLAN_MCP_REFRESH_INTERVAL` 调整）。
全市场实时报价以采集器快照为准，个股/财报/机构按需取数
与 Web API 同口径。

### Webhook 简报（飞书/企微，可选，默认关）

```bash
GUANLAN_WEBHOOK_URL=          # 默认空 = 关闭、零外发请求
GUANLAN_WEBHOOK_TYPE=feishu   # feishu | wecom
GUANLAN_WEBHOOK_TIMEOUT=5
```

配置后：价格预警触发即推送（只提醒不下单）；交易日 09:10
盘前、15:10 盘后自动生成简报（指数/宽度/成交额、自选涨跌、
快讯催化、排雷提示）并推送。发送走统一 HTTP 出口 + 独立熔断器
（连续失败开路冷却、推送丢弃），失败不拖垮采集。webhook 地址
即凭证，切勿提交进仓库。

**复盘锁定**：简报生成时快照落库（`briefings` 表，
`UNIQUE(date, kind)` 幂等）并存 canonical JSON 的 SHA-256；
`GET /api/v1/briefings/{id}` 回读时重算哈希返回
`hash_verified`，事后改内容即验不过——盘前判断不能事后
改口。未配 webhook 时简报照常生成锁定、只是不外发。

## 已知限制

- 免费非官方接口，可能限流或改版；已做失败退避与分页回退，但不保证长期可用
- 新浪概念分类（172 个）可能滞后于最新热点概念
- 15 秒轮询不是逐笔 tick，极短脉冲可能漏抓
- 新闻靠关键词打分，个别利好可能漏报/误报；传闻类为未证实消息，
  界面已标注，勿当事实；公告接口只有日期，显示时间为首次发现时间
- 仅监听本机 127.0.0.1，无账号系统；云端部署须走生产配置的
  HTTPS + Basic Auth 或内网/隧道，不要把 8000 端口直接暴露公网
- 北向资金每日净买披露已暂停，现为原始序列/替代口径并标注，
  原始序列口径仍待核实
- Windows 真机与全天连续采集验收未完成；CI Windows 矩阵通过
  不等同于用户真机或完整交易日验收
- 竞价分析使用公开行情指示价与已匹配量额，不是交易所官方
  竞价盘口，未匹配委托不可得；情绪温度的炸板为快照近似口径

## M2 / M3（知识库 / 事件分析 / 笔记 / 策略实验室）

- 知识库：`knowledge/guanlan-knowledge-base.json`（110 条、13 类，原创提炼），前端「知识库」页分类浏览+搜索；可用环境变量 `GUANLAN_KB` 指向自定义 JSON。
- 事件分析：新闻/异动按关键词自动打标签并关联知识条目（`GET /api/v1/events/analysis`）。
- 研究笔记：本地 SQLite 保存（`GET/POST/DELETE /api/v1/notes`）。
- 策略实验室：日K回测（腾讯前复权日K，失败回退新浪日K），策略含均线突破、CANSLIM-lite强势、涨停次日、放量突破；信号收盘确认、次日开盘执行，单边成本 0.15%，输出胜率/总收益/最大回撤/夏普/净值曲线。**回测不代表未来收益，未完全模拟涨跌停无法成交；本工具不自动下单。**
- AI自动分析：前端「AI自动分析」页，`GET /api/v1/analysis/picks`（60 秒缓存，`?force=true` 强制刷新）。总分=行情分+新闻催化分+机构动向分+量价信号分+短线板块共振分（同板块涨停≥2家，封顶8），每只返回 `breakdown` 拆解与关键证据，权重写死在后端 `WEIGHTS` 并随接口返回、页面明示。行情分：短线=动量（涨 3–9.5% 计分、涨停梯队加分）+成交额分档+换手 3–15% 健康加分+贴近日高加分，换手 >25% 分歧与 20cm 追高扣分，ST 剔除；长线=市值规模+流动性+PE（<15 低估加分、>60/负 PE 剔除）+PB（<2 加分、>8 剔除）+温和上涨+换手适中，ST 与 300 亿以下剔除。新闻催化分：近 24h 关联该股的 9 源新闻/公告/互动易，催化分×0.5×可信度（公告 1.0/央视政策 0.85/地方政策 0.8/互动易 0.9/媒体 0.7/舆情 0.3/传闻 0.25），单条封顶 6、总封顶 12，同股多条边际递减 ×0.6^n，传闻未证实只展示标注、不加机会分，澄清否认每条 -6（下限 -8）。机构动向分：龙虎榜机构席位净额（亿）×3 封顶 ±10 + 股通席位净额×2 封顶 ±4 − 大宗折价罚分（≥10%:-4/≥5%:-3/≥2%:-1.5/>0:-0.5），合计封顶 ±12（盘后披露）。量价信号分：主力进场 +5/低吸 +3/主力撤离 -7（快照推断，非真实账户数据）。任一数据源失败只缺该部分（计 0 并标注缺失），不拖垮整榜。每只输出理由、关联知识条目与风险提示，附板块强度。**非投资建议，不自动下单；长线榜仅单日估值粗筛，未核查财报趋势。**

- 机构与主力信号：前端「机构与主力信号」页，`GET /api/v1/capital/signals`（300 秒缓存，`?force=true` 强制刷新）。龙虎榜机构席位（东方财富 datacenter，盘后数据，默认最近交易日、无数据往前推）按股聚合机构净买/净卖与席位数；大宗交易折价榜；北向每日净买官方自2024-08-19起停止披露（盘后只披露成交总额/总笔数/ETF成交总额/前十大活跃证券，持股季度披露），原始序列已下线、不换算净流入；资金流 `fund_flow` 段为东财H5四档净额（分档统计非真实账户、只展示不进AI评分，见「数据与规则」）；量价三信号（主力进场=涨2-7%放量贴近日高、低吸=强势回踩企稳/探底回升、主力撤离=放量冲高回落/长上影放量滞涨）为全市场快照推断，非真实账户数据。**非投资建议，不自动下单。**

## 分析依据与研究时点（2026-12-03）

- 财报接线：财报核查统一返回 `checks==items` 规范化条目
  （name/label/detail/status/value/kb/report_period）与 counts；
  现金流/资产负债表须与主表同报告期，跨期标「无数据·口径不一致」，
  不跨期计算现金流含金量。个股卡完整读入条目计分并引用。
- 统一研究时点：榜单优先用 collector 已校验快照（不再另拉分页），
  榜单/个股卡/研报共用 `snapshot_id` 与 `research_as_of`
  （`?as_of=` 回放）；证据可用时间=max(发布时间, 首次见到时间)，
  迟到消息不进早于其可用时间的回放。批量报价缺换手/PE/PB/市值时
  从分页源补齐并保留 `field_provenance`（来源/观测时间/快照ID）。
- 历史回放行情：校验快照按分钟落库 `market_snapshots`（保留7天），
  `?as_of=` 时榜单/个股卡/研报行情取截点前最近一份快照，
  collector 当前快照 quote_time 晚于截点时不参与；无截点前快照
  明示 `insufficient_data`，不拿当前行情冒充。回放不抓截点后
  supplement 补齐字段（标注 missing）。
- 研报证据校验：LLM（默认关）输出后由后端逐句核对引用 ID 与
  所引证据的结构化 facts（指标/数值/单位/方向须一致，如营收
  写成订单、上涨写成下跌均拦截）、金额/百分比/日期与关键结论
  绑定引用；核对失败回退规则版并注明。
- 量价与长线：榜单入口自动加载历史同时间成交额基线，进场分
  须量比≥1.2 倍，无基线或量比不足不加进场分并明示；输出相对
  板块强弱与贴近日高/冲高回落可核对字段。长线 PE<15 只标
  「估值初筛（未核查现金流/盈利质量）」，同业/历史分位不可得明示。
- 走势对照：生成个股分析卡/研报前读取近20-60交易日日K、今日
  分时、所属板块与基准指数，计算5/20日涨跌、
  近20日区间位置、同时间量比、相对板块/大盘强弱，作为结构化
  证据（facts）供规则与模型引用并参与引用校验；连续下跌后反弹
  与放量突破近20日区间给出不同判断并指出所用行情段。历史回放
  按研究时点截取（当日未收盘K线与截点后分时不入），数据源
  不可得明示缺失不编造。分时数据源链：落库快照 →
  同花顺公开分时接口（`d.10jqka.com.cn/v6/time/hs_<代码>/last.js`，
  1分钟点、仅最新交易日，来源标 `ths_time`；这是公开网页接口，
  不是 iFind 官方连接器、无账号 key）→ 新浪15分钟bar
  （约8个交易日，覆盖近期回放，来源标 `sina_15min`），
  每级失败独立降级到下一级。同花顺分时逐股单请求、无批量
  接口，2026-12-03 实测单股约1.7-2.3秒；自选股并行轮询
  建议周期≥15-30秒（本包内同花顺分时缓存30秒），全市场
  逐股轮询不可行，不承诺秒级全市场刷新——全市场仍走
  新浪批量报价15秒一轮。
- 研究假设与榜单表现：`POST/GET/PATCH/DELETE
  /api/v1/research/hypotheses` 保存假设、确认/反证条件与后续结果；
  榜单快照记录 `score_version/snapshot_id/research_as_of`，
  `GET/POST /api/v1/research/picks/performance` 计算入榜后
  1/5/20 交易日相对基准表现：按交易日历（工作日+已知节假日，
  节假日覆盖限制在响应 calendar 字段明示）与独立日线取价，
  掉出榜单股票继续跟踪；日线不可得时回退按日历对齐的落库
  榜单，漏存日占位标 gap、绝不顺移。数据不足标
  `insufficient_data`；基准未提供时用指数日线（注明来源），
  提供时按调用方口径。
- 交易日历：统一用 exchange_calendars 的 XSHG（上交所）日历判断
  交易日，覆盖盘中调度、快照 trading_phase（新增 holiday）、
  历史回放与榜单 1/5/20 日收益目标日；验收样本 2026-09-30 后
  首个交易日为 2026-10-08（国庆休市），不再误算 10-01。
  依赖 `exchange-calendars>=4.13,<5`（含 pandas，较重）；包未装
  时回退内置节假日表（由 exchange_calendars 4.13.4 XSHG 生成，
  覆盖 2024-2026，即该日历边界；超界后收益目标日显示
  「日历未覆盖」并暂停该期限收益计算（insufficient_data /
  calendar_uncovered），不再按周一至周五推算；盘中调度保留
  工作日兜底以免采集停摆）。
  深交所无 XSHE 日历、北交所 XBSE 日历与统一休市安排不一致
  （把 2026-10-01 标为交易日），沪深北休市安排一致，故 XSHG
  统一 governing 三市。
- 榜单同日多版：同一天多次保存榜单各自成版（version 序号+
  version_id，不覆盖前版），`GET /api/v1/analysis/picks/history`
  带 `version` 取指定版并返回全部版本列表，compare 带
  `version_from/version_to` 可做盘中排名前后对照；收益接口
  `GET/POST /api/v1/research/picks/performance` 同样带 `version`
  绑定具体版计算（响应注明 version/version_id），不传为最新版。
- 导入资料进研报：个股新闻关键词命中导入文档章节时（倒排索引
  词项重叠≥3，按研究时点过滤新闻后匹配），分析卡与研报引用
  该章节并带章节/页码/文档版本/索引版本；知识库为辅，不加分。
- 评分样本外对照：`GET /api/v1/research/picks/score-validation`
  用同一榜单池比较现有评分排序 vs 只按涨幅排序 vs 基准指数的
  1/5/20 日表现（覆盖率、往返成本 bps 可调）；可用样本
  （cohort）不足 20 个交易日期限标 insufficient_data、不下结论；样本进度明示。
  池子是已入榜股票，只验证榜内排序、不验证全市场选股。
- 完整盘中验收：采集器每轮尝试落 `collector_rounds`
  （完整率 received/expected、报价滞后 collected-quote、耗时、
  batch/分页回退及原因、拒绝/错误）；`GET
  /api/v1/system/acceptance?date=YYYY-MM-DD` 或
  `python -m app.acceptance_cli --date YYYY-MM-DD`（backend 目录）
  汇总轮次完整率（期望=240 分钟/15 秒=960 轮）、报价滞后
  p50/p95、分页回退次数、午休恢复（13:00 后首轮延迟）、
  上午末轮与收盘最后一轮（含 15:00-15:02 补抓）。跑法：交易日
  09:30 前启动工作台保持采集整日（含午休不关），15:02 后跑
  汇总命令；每小时自检与聊天监控 15 秒 hook 日志只能旁证
  进程存活，验收数字以 collector_rounds 为准。无记录的日期
  返回 insufficient_data，不声称已跑完整交易日。交易日 15:10 后
  自动生成验收日报落 `acceptance_reports`（含成功率、延迟 p50/p95、
  熔断/回退/失败连串/自愈恢复与样本积累进度）；未跑满完整交易日
  结论为 partial_day/insufficient_data，不宣称通过。选股快照同
  时点自动沉淀（当日已有快照不覆盖），情绪温度盘中自动记录。
- 行情来源记录：走势对照每段行情输出 `source_records`
  （segment/source/granularity/status/fallback_reason），
  个股卡页面可见每段来自哪家、什么粒度、为何切备用源
  （如落库快照为空、同花顺日期不一致、腾讯未复权腿失败
  新浪补 raw 腿）。
- 研究证据留档：研报生成自动写入 `evidence_archive`
  （策略/评分版本、配置版本 `guanlan-config-v1-20261203`、
  行情快照 ID、研究时点、证据 sha256 哈希与完整证据载荷），
  榜单快照同步记录 config_version/evidence_hash；
  `GET /api/v1/research/archive` 查索引、
  `GET /api/v1/research/archive/{id}` 重开旧研报并回
  `hash_verified` 核对当时证据未被改动。
- 候选未接（依赖重/待验证）：Microsoft Qlib（滚动验证评分
  有效性，方法可借、框架不引入）、AKShare（历史/复权补缺，
  须先测除权日/停牌/北交所样本且注意上游同源封装不算
  独立来源）、Docling（PDF 章节/表格/页码入库，依赖重）。
