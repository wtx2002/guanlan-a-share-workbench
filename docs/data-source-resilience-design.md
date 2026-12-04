# 观澜工作台：免费数据源契约监控、熔断降级与 Tushare 扩展架构设计

## 1. 背景与现状约束

基于当前仓库结构（`backend/app/http_client.py`、`backend/app/collector.py`、`backend/app/sources/`）：
- **已有基础**：
  - `http_client.py` 已收敛对外 HTTP 出口（进程级 `httpx.Client` 连接池 + 默认 `trust_env=False` 禁代理）。
  - `collector.py` 已具备 `database.save_health(...)` 健康记录、`database.save_collector_round(...)` 采集验收落库、指数退避等待以及新浪个股列表校验失败时的分页降级。
- **核心风险**：
  1. 新浪（`hq.sinajs.cn`）、东财 H5、腾讯日 K 等均为非官方公开接口，字段顺序、编码、限流策略可能随时静默变更。
  2. `http_client.py` 当前不做瞬时故障重试，单次抖动容易直接触发上层整轮退避。
  3. 排雷关键字段（质押、解禁、研发资本化等）在免费源缺失，需要可插拔的凭据型数据源（如 Tushare）在不破坏“零密钥开箱即用”原则的前提下按需增强。

---

## 2. 分层弹性架构

```text
Collector / Services
        │
        ▼
┌──────────────────────────────────────────────────────────┐
│  SourceRouter（按能力域路由 + 优先级降级 + 字段合并）       │
│  ├─ quote_realtime : sina_batch -> sina_paged -> cache   │
│  ├─ daily_kline    : tencent_kline -> tushare_daily      │
│  ├─ fund_flow      : eastmoney_h5 -> degraded_empty      │
│  └─ risk_factors   : tushare_pro (可选) -> null_tagged   │
└──────────────────────────────────────────────────────────┘
        │
        ▼
┌──────────────────────────────────────────────────────────┐
│  CircuitBreaker + ContractValidator（每数据源独立实例）    │
│  - 状态机：CLOSED -> OPEN -> HALF_OPEN                   │
│  - 契约检查：HTTP 状态、编码、字段数、非空率、极值范围     │
│  - 指标落库：复用 database.save_health & collector_round  │
└──────────────────────────────────────────────────────────┘
        │
        ▼
┌──────────────────────────────────────────────────────────┐
│  http_client.py（轻度增强：仅对幂等 GET 做有界短重试）     │
└──────────────────────────────────────────────────────────┘
```

---

## 3. 核心模块设计

### 3.1 契约监控（ContractValidator）

为每个免费接口定义轻量级契约断言，区分**网络瞬断（transient）**与**接口改版/契约漂移（contract_drift）**：

| 数据源 | 契约检查项 | 异常分级 | 触发动作 |
| :--- | :--- | :--- | :--- |
| 新浪批量报价 (`sina_quote`) | 返回行含 `var hq_str_`、逗号切分字段数 >= 32、有效价格比例 >= 95% | `contract_drift` | 标记契约告警，回退 `fetch_symbol_list_checked` |
| 腾讯日 K (`tencent_kline`) | JSON 含 `data.<symbol>.qfqday/day`、每根 K 线长度 >= 6、成交量非负 | `contract_drift` | 记录漂移样本，切换 Tushare（若配置）或保留缓存 |
| 东财 H5 资金流 (`eastmoney_flow`) | 返回 JSON 含预期数组键、净额字段可解析为 float、行数 > 0 | `contract_drift` | 降级为空态标注，不阻塞主行情与 AI 评分 |
| 7 渠道新闻 (`news_*`) | 单渠道 3 轮连续解析 0 条或结构缺失 | `channel_degraded` | 隔离单渠道并熔断，其余 6 渠道继续采集 |

在 `database.save_health(source, status, detail)` 中扩展结构化字段（兼容现有表结构，可先序列化写入 `detail` JSON 或新增 Alembic 迁移 `0011_source_contract_health`）：
- `error_type`: `network_timeout` | `rate_limited` | `contract_drift` | `auth_error`
- `breaker_state`: `CLOSED` | `OPEN` | `HALF_OPEN`
- `sample_payload_head`: 截断前 200 字符的异常响应预览，便于在 `/api/v1/system/selftest` 一眼定位上游是否改版。

### 3.2 熔断器状态机（CircuitBreaker）

每个数据源（而非全局）维护独立内存状态机（建议放 `backend/app/sources/resilience.py`）：
- **CLOSED（正常）**：连续失败次数 `consecutive_failures < 3`（或 5 分钟窗口失败率 < 50%）。
- **OPEN（熔断）**：
  - 触发条件：连续 3 次网络/限流失败，或 **1 次明确 `contract_drift` / `403` / `429`**。
  - 冷却时间：网络限流 `60s -> 180s -> 600s` 阶梯退避；`contract_drift` 直接冷却 `1800s` 避免无效高频请求。
  - 行为：直接跳过上游请求，立刻返回缓存快照并附带 `stale: true, source_status: "degraded"`，避免拖慢整个 `_market_loop`。
- **HALF_OPEN（半开探测）**：冷却期结束后仅放行 **1 次探针请求**（例如只查 1 只基准标的 `sh600519` 或单页接口）；成功则重置为 `CLOSED`，失败则立刻回到 `OPEN` 并加倍冷却。

### 3.3 `http_client.py` 轻度重试策略

仅对**幂等 GET 请求**增加轻量重试（不改变现有 `trust_env=False` 代理策略）：
- 重试条件：`httpx.ConnectTimeout`、`httpx.ReadTimeout`、`httpx.RemoteProtocolError` 或 HTTP `502 / 503 / 504`。
- 禁止重试：HTTP `400 / 401 / 403 / 404`（防止触发更严封禁）及 `429`（直接交给上层熔断器进入冷却）。
- 参数：最多重试 2 次，退避 `0.3s`、`0.8s` + 随机抖动（jitter）。

### 3.4 可插拔 Tushare 扩展接口（Provider Protocol）

遵循现有“无密钥也能完整运行”的原则，将 Tushare 设计为**可选增强层**：

```python
from typing import Protocol, Any

class RiskFactorProvider(Protocol):
    name: str
    def is_configured(self) -> bool: ...
    def fetch_pledge_ratio(self, symbol: str) -> dict[str, Any] | None: ...
    def fetch_unlock_schedule(self, symbol: str) -> list[dict[str, Any]] | None: ...
    def fetch_rd_capitalization(self, symbol: str) -> dict[str, Any] | None: ...
```

- **配置项（`backend/app/config.py`）**：
  - `GUANLAN_TUSHARE_TOKEN`: 默认空字符串；为空时 `TushareProvider.is_configured()` 返回 `False`，系统自动走现有“无数据标注”降级锁，不报错、不发外部请求。
  - `GUANLAN_TUSHARE_QPS`: 默认 `2.0`（令牌桶限流，适配不同积分等级的频次上限）。
- **缓存优先**：质押比例、限售解禁、研发资本化均为低频基本面数据，落库 SQLite 并设置 **24 小时 ~ 7 天 TTL**，避免重复消耗 Tushare 积分。
- **排雷引擎集成**：在分析卡/研报的排雷红黄线规则中，优先读取 `RiskFactorProvider` 缓存值；若返回 `None`，保持现有“数据缺失降级锁”，确保确定性研报的证据引用（`f1..fn`）始终标注数据来源与更新时间。

---

## 4. 渐进式落地建议

1. **第一步（零表结构改动）**：新增 `backend/app/sources/resilience.py`（熔断器 + 契约校验），接入 `collector.py` 与 `/api/v1/system/selftest` 输出。
2. **第二步（防单渠道拖死）**：在 `sources/news.py` 按 7 个渠道拆分独立熔断器，单渠道异常时隔离告警。
3. **第三步（可选增强源）**：新增 `backend/app/sources/tushare_provider.py` 与 `GUANLAN_TUSHARE_TOKEN` 配置，优先补齐质押/解禁/研发资本化三项排雷字段，并用 mock 单测覆盖“未配置降级 / 已配置命中缓存 / 限流熔断”三种路径。
