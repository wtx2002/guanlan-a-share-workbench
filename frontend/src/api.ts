export interface Quote {
  symbol: string; code: string; name: string; price: number;
  pct: number; amount: number; high: number; low: number;
  open: number; prev_close: number;
}
export interface Board {
  code: string; kind: string; name: string; count: number; pct: number;
  amount: number; leader: string; leader_pct: number; leader_symbol: string;
}
export interface BoardConstituents {
  code: string; name: string; kind: string; source: string;
  source_note: string; fetched_at: string; stale: boolean;
  cached: boolean; error: string | null; total: number; items: Quote[];
}
export interface Anomaly {
  kind: string; code: string; name: string; pct: number;
  move_pct?: number; move_pp?: number; amount_inc?: number;
  leader?: string; leader_pct?: number; ts: number;
}
export interface NewsItem {
  hash?: string;
  source: string; credibility?: string; time: string; text: string;
  score: number; keywords: string[];
  stocks: { symbol: string; name: string }[];
}
export interface Overview {
  updated_at: string | null; collecting: boolean; indices: Quote[];
  stock_count: number; up: number; down: number; flat: number;
  total_amount: number; median_pct: number; limit_up: number;
}

export const GET_TIMEOUT_MS = 20000;

async function get<T>(path: string): Promise<T> {
  // 读取请求带可取消超时：长时间无响应不能拖住轮询订阅，
  // 超时后由 usePoll 排下一轮重试，不并发叠发。
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), GET_TIMEOUT_MS);
  try {
    const r = await fetch(path, { signal: ctrl.signal });
    if (!r.ok) throw new Error(`${path} -> ${r.status}`);
    return await r.json() as T;
  } catch (e) {
    if (ctrl.signal.aborted) {
      throw new Error(`${path} -> 超时（${GET_TIMEOUT_MS / 1000}秒无响应）`,
        { cause: e });
    }
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

export const api = {
  overview: () => get<Overview>("/api/v1/market/overview"),
  boards: (kind: string) =>
    get<{ items: Board[] }>(`/api/v1/boards?kind=${kind}`),
  boardConstituents: (code: string) =>
    get<BoardConstituents>(`/api/v1/boards/${code}/constituents`),
  anomalies: () => get<{ items: Anomaly[] }>("/api/v1/anomalies?limit=50"),
  events: () =>
    get<{ updated_at: string | null; items: NewsItem[] }>(
      "/api/v1/events?limit=50"),
  sources: () => get<Sources>("/api/v1/system/sources"),
  quotes: (q: string) =>
    get<{ total: number; items: Quote[] }>(
      `/api/v1/quotes?page_size=20&q=${encodeURIComponent(q)}`),
  stock: (symbol: string) =>
    get<{ quote: Quote; anomalies: Anomaly[]; news: NewsItem[] }>(
      `/api/v1/stocks/${symbol}`),
};

export interface SourceHealth {
  source: string; ok: boolean; last_success: string | null;
  last_error: string | null; latency_ms: number | null;
}
export interface Sources {
  items: SourceHealth[]; collecting: boolean;
  collector_role?: string;
  market_updated_at: string | null; news_updated_at: string | null;
}
export interface KbEntry {
  id: string; category: string; title: string; subject: string;
  core: string; rules: string[]; scenarios: string; pitfalls: string;
  system_mapping: string; tags: string[];
  version?: string | number; index_version?: number;
  citation?: { document: string; page: number | null;
    chapter: string; chunk_id: string | number };
}
export interface Note {
  id: number; ts: number; title: string; body: string; tags: string[];
  symbol?: string;
}
export interface BacktestResult {
  symbol: string; source: string; strategy: string; strategy_label: string;
  bars: number; start: string; end: string; trades: number;
  win_rate: number; total_return_pct: number; max_drawdown_pct: number;
  sharpe: number; final_equity: number;
  equity_curve: { date: string; equity: number }[];
  trade_list: { date: string; price: number; exit_date: string;
    exit_price: number; return_pct: number;
    gross_return_pct?: number; commission?: number;
    stamp_tax?: number; entry_fees?: number; exit_fees?: number }[];
  total_fees?: number; timing_blocked_count?: number;
  // Backend has no benchmark curve field; the lab fetches the index
  // kline separately and states it missing when that fails.
  signals?: { date: string; side: string }[];
  orders?: { side: string; signal_date: string; status: string;
    reason?: string }[];
  open_position?: { mark_date: string; unrealized_pct: number;
    note: string } | null;
  data_limitations?: string;
  disclaimer: string;
}
export interface ScoreEvidence {
  kind?: string; title?: string; source?: string; credibility?: string;
  label?: string; catalyst_score?: number; points?: number; time?: string;
  net_yi?: number; seats?: number; discount_pct?: number;
  amount_yi?: number; trade_date?: string; signal?: string; reason?: string;
}
export interface ScorePart {
  score: number; missing: boolean; evidence: ScoreEvidence[];
}
export interface Pick {
  symbol: string; code: string; name: string; price: number; pct: number;
  amount: number; turnover: number; per: number; pb: number;
  mktcap_yi: number; score: number; reasons: string[]; risks: string[];
  breakdown: { market: ScorePart; news: ScorePart;
    institution: ScorePart; volume: ScorePart; resonance?: ScorePart };
  risk_screen?: { verdict: string; penalty: number; reasons: string[];
    report_name?: string; notice_date?: string };
  valuation_coordinate?: Record<string, unknown>;
  knowledge: { id: string; title: string; category: string; core: string }[];
}
export interface Picks {
  updated_at: string; stale: boolean; stock_count: number;
  short: Pick[]; long: Pick[];
  sector_strength: Record<string, { name: string; pct: number;
    leader: string; leader_pct: number }[]>;
  weights: Record<string, { label: string }>;
  source_status: Record<string, { ok: boolean; count?: number;
    trade_date?: string; errors: Record<string, string> }>;
  model: string; disclaimer: string;
  long_excluded?: { code: string; name: string; reasons: string[] }[];
  long_risk_screen?: { pool: number; excluded: number;
    financial_found: number; note: string };
  sentiment_gate?: { temperature: number | null; date?: string;
    threshold: number | null; filtered: number; note: string };
}
export interface AnalyzedNews extends NewsItem {
  tags: string[];
  related_knowledge: { id: string; title: string; category: string;
    core: string }[];
}

async function send<T>(path: string, method: string, body?: unknown): Promise<T> {
  const r = await fetch(path, {
    method, headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) throw new Error(`${path} -> ${r.status}`);
  return r.json() as Promise<T>;
}

export const api2 = {
  knowledge: (category = "", q = "") =>
    get<{ categories: Record<string, string>; items: KbEntry[];
      kb_version?: string; index_version?: number;
      documents?: KbDocument[] }>(
      `/api/v1/knowledge?category=${category}&q=${encodeURIComponent(q)}`),
  importKnowledge: (filename: string, contentText?: string,
    contentBase64?: string) =>
    send<{ id: number; version: number; chunk_count: number;
      index_version: number }>("/api/v1/knowledge/import", "POST",
      { filename, content_text: contentText,
        content_base64: contentBase64 }),
  picks: (force = false, asOf = "") =>
    get<Picks>("/api/v1/analysis/picks?" +
      [force ? "force=true" : "",
       asOf ? `as_of=${encodeURIComponent(asOf)}` : ""]
        .filter(Boolean).join("&")),
  capital: (force = false) =>
    get<CapitalSignals>(`/api/v1/capital/signals${force ? "?force=true" : ""}`),
  analysis: () =>
    get<{ news: AnalyzedNews[]; anomalies: (Anomaly & AnalyzedNews)[] }>(
      "/api/v1/events/analysis?limit=50"),
  notes: (symbol = "") =>
    get<{ items: Note[] }>(`/api/v1/notes?symbol=${encodeURIComponent(symbol)}`),
  addNote: (title: string, body: string, tags: string[], symbol = "") =>
    send<{ id: number }>("/api/v1/notes", "POST",
      { title, body, tags, symbol }),
  patchNote: (id: number, patch: { title?: string; body?: string;
      tags?: string[]; symbol?: string }) =>
    send<{ ok: boolean }>(`/api/v1/notes/${id}`, "PATCH", patch),
  deleteNote: (id: number) => send(`/api/v1/notes/${id}`, "DELETE"),
  strategies: () =>
    get<{ items: { id: string; label: string }[] }>(
      "/api/v1/backtest/strategies"),
  financialCheck: (code: string) =>
    get<FinancialCheck>(`/api/v1/stock/${code}/financial-check`),
  backtest: (symbol: string, strategy: string, extra = "") =>
    get<BacktestResult>(
      `/api/v1/backtest?symbol=${encodeURIComponent(symbol)}` +
      `&strategy=${strategy}${extra}`),
};

export interface InstitutionRow {
  code: string; name: string; net_yi: number; buy_yi: number;
  sell_yi: number; seats: number; change_rate: number; close_price: number;
}
export interface BlockTrade {
  code: string; symbol?: string; name: string; deal_price: number;
  close_price: number; premium_pct: number; discount_pct: number;
  amount?: number; amount_yi: number;
  buyer: string; seller: string; change_rate: number;
}
export interface VolumeSignal {
  code: string; name: string; price: number; pct: number;
  amount_yi: number; signal: string; reason: string;
}
export interface FundFlowRow {
  code: string; name: string; price: number | null; pct: number | null;
  main_net_yi: number | null; main_pct: number | null;
  super_large_yi: number | null; large_yi: number | null;
  medium_yi: number | null; small_yi: number | null;
}
export interface FundFlowSection {
  source: string; basis: string; updated_at: string; stale: boolean;
  cached?: boolean;
  total: number; fetched: number; complete: boolean;
  missing_pages: number[]; errors: Record<string, string>;
  error?: string;
  main_inflow_top: FundFlowRow[]; main_outflow_top: FundFlowRow[];
  by_code_count: number;
}
export interface CapitalSignals {
  today?: string; is_trading_day_today?: boolean;
  trade_date: string; updated_at: string; stale: boolean;
  cached?: boolean; complete?: boolean; missing_parts?: string[];
  data_notes?: string[];
  sources?: { billboard?: string; block_trade?: string;
    fund_flow?: string; volume_signals?: string };
  institution_net_buy: InstitutionRow[];
  institution_net_sell: InstitutionRow[];
  institution_net_buy_total?: number;
  institution_net_sell_total?: number;
  block_trade_date?: string;
  block_trade_count?: number;
  block_trade_amount?: number;
  block_trade_discounts: BlockTrade[];
  northbound: { status?: string; note: string };
  fund_flow?: FundFlowSection;
  volume_signals: { main_entry: VolumeSignal[]; dip_buy: VolumeSignal[];
    main_exit: VolumeSignal[] };
  stock_count: number; errors: Record<string, string>; disclaimer: string;
}

// Canonical financial entry: checks and items are the same list.
// label is 健康/关注/异常/无数据, status ok/warn/bad/missing, value
// mirrors label (legacy items carried {label: name, value: 健康}).
export interface FinancialCheckItem {
  name: string; label: string; detail: string;
  status: "ok" | "warn" | "bad" | "missing" | string;
  value: string; kb: string; report_period: string | null;
}
export interface FinancialCounts {
  ok: number; warn: number; bad: number; missing: number;
}
export interface FinancialCheck {
  code: string; name: string; report_period: string;
  reportName: string; report?: string;
  report_date: string; notice_date: string;
  summary: Record<string, number | null>;
  checks: FinancialCheckItem[];
  items: FinancialCheckItem[];
  counts: FinancialCounts;
  errors: Record<string, string>;
  source: string; updated_at: string; disclaimer: string;
}

export interface Settings { downside_anomaly: boolean }
export interface WatchItem {
  symbol: string; code: string; name: string; added_at: number;
  quote: Quote | null;
}
export interface MinutePoint {
  minute: string; up: number; down: number; flat: number;
  total_amount: number; median_pct: number; stock_count: number;
}
export interface KBar {
  date: string; open: number; close: number; high: number; low: number;
  volume: number;
  adjusted?: boolean; raw_open?: number; raw_close?: number;
  raw_high?: number; raw_low?: number; raw_source?: string;
}

export const api3 = {
  settings: () => get<Settings>("/api/v1/settings"),
  putSettings: (s: Settings) => send<Settings>("/api/v1/settings", "PUT", s),
  watchlist: () => get<{ items: WatchItem[] }>("/api/v1/watchlist"),
  addWatch: (symbol: string, name: string) =>
    send("/api/v1/watchlist", "POST", { symbol, name }),
  removeWatch: (symbol: string) =>
    send(`/api/v1/watchlist/${symbol}`, "DELETE"),
  history: () => get<{ items: MinutePoint[] }>("/api/v1/market/history"),
  kline: (code: string, count = 120) =>
    get<{ symbol: string; source: string; bars: KBar[] }>(
      `/api/v1/stock/${code}/kline?count=${count}`),
  restore: async (file: File) => {
    const r = await fetch("/api/v1/system/restore", {
      // 直接传 File，不先 arrayBuffer() 整文件进浏览器内存。
      method: "POST", body: file,
      headers: { "Content-Type": "application/octet-stream" },
    });
    if (!r.ok) throw new Error(`restore -> ${r.status}: ${await r.text()}`);
    return r.json() as Promise<{ ok: boolean; settings: Settings }>;
  },
};

// Turn21 merge: anomaly history/stats, picks snapshots, analysis card.
export interface AnomalyStats {
  date: string | null; total: number; by_kind: Record<string, number>;
  top_stocks: { code: string; name: string; count: number;
    max_pct: number | null }[];
  top_sectors: { code: string; name: string; count: number;
    max_pct: number | null }[];
}
export interface EvidenceItem {
  id: string; kind: string; text: string;
  citation?: { document?: string; chapter?: string;
    page?: number | null; chunk_id?: string | number;
    doc_version?: string | number; index_version?: number };
  facts?: { metric: string; value: number; unit?: string }[];
}
export interface AnalysisCard {
  symbol: string; code: string; name: string; score: number;
  verdict: string; risks: string[];
  // 大白话操作总结（规则版）；旧后端可能缺失，故可选。
  plain_summary?: string;
  evidence: EvidenceItem[];
  research_as_of?: string; as_of?: string | null;
  snapshot_id?: string | null; insufficient_data?: boolean;
  as_of_note?: string; message?: string;
  knowledge: { tags: string[];
    related: { id: string; title: string; category: string;
      core: string }[] };
  sections: { financial: { status: string; state?: string;
      counts?: FinancialCounts; report?: string | null;
      reportName?: string | null; report_period?: string | null;
      items?: FinancialCheckItem[]; checks?: FinancialCheckItem[];
      summary?: Record<string, number | null> | null };
    news: (NewsItem & { label: string })[];
    capital: { status: string; institution_net_yi?: number };
    trend?: { label?: string; status?: string; text?: string;
      judgment?: string; missing?: string[];
      intraday?: { points: { time: string; price: number;
          volume?: number | null; amount?: number | null }[];
        source?: string; interval_minutes?: number | null;
        status?: string };
      source_records?: {
      segment: string; source: string; granularity?: string;
      status: string; fallback_reason?: string | null }[] } };
  archive?: { archive_id: number; evidence_hash: string;
    score_version: string; config_version: string };
}
export interface ResearchReport {
  engine: string; engine_note: string; score: number; verdict: string;
  // 大白话操作总结（规则版，与研报「大白话总结」段同文）；可选兼容旧后端。
  plain_summary?: string;
  sections: { title: string; body: string }[];
  evidence: EvidenceItem[];
  research_as_of?: string; as_of?: string | null;
  insufficient_data?: boolean; as_of_note?: string;
  disclaimer: string;
  archive?: { archive_id: number; evidence_hash: string;
    score_version: string; config_version: string };
}
export const api4 = {
  anomalyDays: () =>
    get<{ items: { date: string; count: number }[] }>(
      "/api/v1/anomalies/days"),
  anomalyStats: (date = "") =>
    get<AnomalyStats>(`/api/v1/anomalies/stats?date=${date}`),
  anomalyHistory: (date = "", kind = "") =>
    get<{ items: Anomaly[] }>(
      `/api/v1/anomalies/history?date=${date}&kind=${kind}&limit=100`),
  picksDates: () => get<{ items: string[] }>("/api/v1/analysis/picks/dates"),
  picksDaily: () =>
    send<{ date: string; text: string }>("/api/v1/analysis/picks/daily",
      "POST"),
  picksBulletin: () =>
    get<{ date: string; text: string }>("/api/v1/analysis/picks/bulletin"),
  analysisCard: (symbol: string, asOf = "") =>
    get<AnalysisCard>(`/api/v1/stocks/${symbol}/analysis-card` +
      (asOf ? `?as_of=${encodeURIComponent(asOf)}` : "")),
  researchReport: (symbol: string, asOf = "") =>
    get<ResearchReport>(`/api/v1/stocks/${symbol}/research-report` +
      (asOf ? `?as_of=${encodeURIComponent(asOf)}` : "")),
};

// Turn32 merge: price alerts (remind only, never place orders).
export interface PriceAlert {
  id: number; symbol: string; code: string; name: string;
  direction: "up" | "down"; direction_label: string; price: number;
  note: string; active: boolean; current_price: number | null;
  triggered: boolean; triggered_at: string;
  triggered_price: number | null; created_at: string;
}
export const api5 = {
  alerts: () => get<{ items: PriceAlert[]; disclaimer: string }>(
    "/api/v1/alerts"),
  createAlert: (symbol: string, name: string,
    direction: "up" | "down", price: number, note: string) =>
    send<PriceAlert>("/api/v1/alerts", "POST",
      { symbol, name, direction, price, note }),
  deleteAlert: (id: number) => send(`/api/v1/alerts/${id}`, "DELETE"),
};

// Phase2: wire the previously orphaned backend endpoints into UI.
export interface KbDocument {
  id: number; title: string; filename: string; format: string;
  version: number; index_version: number; chunk_count: number;
  imported_at: number | string;
}
export interface Hypothesis {
  id: number; symbol: string; code: string; hypothesis: string;
  confirm_conditions: string; refute_conditions: string;
  outcome: string; status: string; evidence_refs: unknown[];
  created_at: number; updated_at: number;
}
export interface PicksVersionMeta {
  version: number; version_id?: number; count?: number;
  created_at?: number | string; research_as_of?: string;
  snapshot_id?: string; score_version?: string;
}
export interface PicksHistory {
  date: string; board: string; items: Pick[];
  version: number; version_id: number; versions: PicksVersionMeta[];
}
export interface PicksCompareRow {
  code: string; name?: string; rank?: number; score?: number;
  from_rank?: number; to_rank?: number; score_delta?: number;
}
export interface PicksCompare {
  board: string; from: string; to: string;
  version_from: number; version_to: number;
  new: PicksCompareRow[]; dropped: PicksCompareRow[];
  moved: PicksCompareRow[];
}
export interface HorizonPerf {
  status: string; return_pct: number | null;
  benchmark_return_pct: number | null;
  relative_return_pct: number | null;
  target_date?: string | null; reason?: string | null;
  price_basis?: string | null;
}
export interface PicksPerformance {
  date: string; board: string; version?: number;
  price_source: string; benchmark_source: string;
  benchmark_symbol?: string | null; benchmark_available?: boolean;
  calendar?: { status?: string; coverage_end?: string;
    limitation?: string; target_dates?: Record<string, string> };
  method?: string;
  items: { rank: number; code: string; symbol: string; name: string;
    score?: number; entry_price: number | null;
    price_source?: string; fallback_reason?: string | null;
    horizons: Record<string, HorizonPerf> }[];
  summary: Record<string, { horizon_days: number; status: string;
    count_ok: number; count_total: number;
    avg_return_pct: number | null;
    avg_relative_return_pct: number | null }>;
}
export interface ScoreValidationSide {
  cohorts: number; coverage: number | null;
  count_ok: number; count_total: number;
  avg_return_pct: number | null; avg_net_return_pct: number | null;
  avg_relative_return_pct: number | null;
  avg_net_relative_return_pct: number | null;
  benchmark_return_pct: number | null;
}
export interface ScoreValidation {
  board: string; date_from: string | null; date_to: string | null;
  board_dates: string[]; cohorts_total: number; top_n: number;
  cost_bps_per_side: number; round_trip_cost_pp: number;
  min_cohorts: number; benchmark_symbol: string;
  status: string; conclusion: string | null; method: string;
  limitations: string[];
  horizons: Record<string, { horizon_days: number; status: string;
    score: ScoreValidationSide; pct_only: ScoreValidationSide;
    paired_cohorts?: { days: number; dates: string[];
      score_avg_net_relative_return_pct: number | null;
      pct_only_avg_net_relative_return_pct: number | null;
      score_minus_pct_net_relative_pp: number | null };
    score_minus_pct_net_relative_pp: number | null }>;
}
export interface Selftest {
  ok: boolean; checked_at: string;
  checks: { name: string; ok: boolean; detail: string }[];
}
export interface Acceptance {
  date: string; is_trading_day: boolean; status: string;
  interval_secs: number; expected_rounds: number;
  rounds_attempted: number; rounds_ok: number; rounds_failed: number;
  success_rate: number | null; completeness_rate: number | null;
  paginated_fallback_count: number; fallback_reasons: string[];
  quote_lag_secs: { p50: number | null; p95: number | null;
    max: number | null; samples: number };
  duration_ms: { p50: number | null; p95: number | null;
    max: number | null };
  max_gap_secs_same_session: number | null; gaps_over_60s: number;
  lunch_resume: { first_ok_at: string | null;
    delay_secs_after_1300: number | null };
  resilience?: { circuit_open_rounds: number;
    fallback_rounds: number; longest_failure_streak: number;
    recovery_count: number; unrecovered_at_day_end: boolean;
    note: string };
  verdict?: string;
  sample_progress?: { picks_snapshot_days: number;
    sentiment_days: number; overlap_days?: number;
    closed_positions: number;
    target_days: number; accumulated_days: number;
    remaining_days: number; ready_for_weight_review: boolean;
    note: string };
  errors: string[]; method: string;
}
export interface ArchiveRow {
  archive_id: number; kind: string; symbol: string;
  research_as_of: string; snapshot_id: string;
  score_version: string; config_version: string;
  evidence_hash: string; created_at: number | string;
  hash_verified?: boolean; payload?: unknown;
}

export const api6 = {
  stockDetail: (symbol: string) => api.stock(symbol),
  hypotheses: (symbol: string) =>
    get<{ items: Hypothesis[]; statuses: string[] }>(
      `/api/v1/research/hypotheses?symbol=${encodeURIComponent(symbol)}`),
  createHypothesis: (body: Record<string, unknown>) =>
    send<Hypothesis>("/api/v1/research/hypotheses", "POST", body),
  patchHypothesis: (id: number, body: Record<string, unknown>) =>
    send<Hypothesis>(`/api/v1/research/hypotheses/${id}`, "PATCH", body),
  deleteHypothesis: (id: number) =>
    send<{ ok: boolean }>(`/api/v1/research/hypotheses/${id}`, "DELETE"),
  picksDates: () => api4.picksDates(),
  picksHistory: (date: string, board: string, version?: number) =>
    get<PicksHistory>("/api/v1/analysis/picks/history?" +
      `date=${date}&board=${board}` +
      (version != null ? `&version=${version}` : "")),
  picksCompare: (board: string, dateFrom: string, dateTo: string,
                 versionFrom?: number, versionTo?: number) =>
    get<PicksCompare>("/api/v1/analysis/picks/compare?" +
      `board=${board}&date_from=${dateFrom}&date_to=${dateTo}` +
      (versionFrom != null ? `&version_from=${versionFrom}` : "") +
      (versionTo != null ? `&version_to=${versionTo}` : "")),
  picksPerformance: (board: string, date: string, version?: number) =>
    get<PicksPerformance>("/api/v1/research/picks/performance?" +
      `board=${board}&date=${date}` +
      (version != null ? `&version=${version}` : "")),
  scoreValidation: (board: string) =>
    get<ScoreValidation>(
      `/api/v1/research/picks/score-validation?board=${board}`),
  kbDocuments: () =>
    get<{ items: KbDocument[]; index_version: number }>(
      "/api/v1/knowledge/documents"),
  kbReindex: () =>
    send<{ index_version: number; chunks: number }>("/api/v1/knowledge/reindex", "POST"),
  selftest: () => get<Selftest>("/api/v1/system/selftest"),
  acceptance: (date = "") =>
    get<Acceptance>(`/api/v1/system/acceptance?date=${date}`),
  archiveList: (symbol = "", kind = "") =>
    get<{ items: ArchiveRow[] }>("/api/v1/research/archive?" +
      `symbol=${encodeURIComponent(symbol)}&kind=${kind}&limit=50`),
  archiveGet: (id: number) =>
    get<ArchiveRow>(`/api/v1/research/archive/${id}`),
};

// ---- 2026-12-05 features: discipline/calibration/auction/sentiment/pdf ----
export interface PositionAlert { kind: string; level: string; text: string;
  position_id?: number; code?: string; name?: string }
export interface PositionItem {
  id: number; symbol: string; code: string; name: string;
  shares: number; cost: number; stop_loss: number | null; note: string;
  price: number | null; quote_missing: boolean; cost_value: number;
  market_value: number | null; pnl: number | null;
  pnl_pct: number | null; weight_pct: number | null;
  stop_distance_pct: number | null; alerts: PositionAlert[];
  industry?: string | null; take_profit_pct?: number | null;
  trailing_activate_pct?: number | null;
  trailing_drawdown_pct?: number | null; peak_price?: number;
  trailing_trigger?: number | null; plan_reason?: string;
  plan_source?: string; plan_score?: number | null;
}
export interface PositionsReport {
  total_assets: number | null; total_assets_missing: boolean;
  market_value_total: number; position_weight_pct: number | null;
  items: PositionItem[]; alerts: PositionAlert[]; disclaimer: string;
  industry_concentration?: { industry: string;
    share_of_holdings_pct: number | null; warn: boolean }[];
  sentiment_cap?: { temperature: number | null; cap_pct: number | null;
    over_cap: boolean; note: string };
  attribution?: { closed_count: number; note: string;
    by_close_reason?: { group: string; count: number; status: string;
      win_rate_pct: number; avg_realized_pct: number }[] };
}
export const api7 = {
  positions: () => get<PositionsReport>("/api/v1/positions"),
  addPosition: (body: Record<string, unknown>) =>
    send<PositionsReport>("/api/v1/positions", "POST", body),
  deletePosition: (id: number) =>
    send<PositionsReport>(`/api/v1/positions/${id}`, "DELETE"),
  auction: () => get<AuctionReport>("/api/v1/auction/latest"),
  announcementPdf: (code: string) =>
    get<AnnouncementPdfReport>(
      `/api/v1/stock/${code}/announcements/pdf?limit=3`),
  sentiment: (days = 60) =>
    get<SentimentHistory>(`/api/v1/sentiment/history?days=${days}`),
  calibration: (board = "short") =>
    get<Calibration>(`/api/v1/research/picks/calibration?board=${board}`),
  positionSettings: (totalAssets: number) =>
    send<PositionsReport>("/api/v1/positions/settings", "PUT",
      { total_assets: totalAssets }),
};
export interface CalibrationBucket {
  count: number; status: string; win_rate_pct: number | null;
  avg_return_pct: number | null;
  avg_relative_return_pct: number | null;
}
export interface Calibration {
  board: string; cohorts: number; dates: string[];
  min_sample: number; bucket_rule: string; status: string;
  overall: Record<string, CalibrationBucket>;
  dimensions: Record<string, { label: string;
    horizons: Record<string, Record<string, CalibrationBucket>>;
    bucket_labels?: Record<string, string>; missing_count?: number;
    thresholds?: { p33: number; p66: number } | null;
    bucket_rule?: string }>;
  sample_progress?: { cohort_days: number; target_days: number;
    remaining_days: number; ready_for_weight_review: boolean;
    note: string };
  discipline_attribution?: { closed_count: number; note: string };
  suggestions: { dimension: string; action: string; text: string }[];
  limitations: string[];
}
export interface AuctionRow {
  code: string; symbol: string; name: string;
  auction_price: number; prev_close: number; auction_pct: number;
  auction_volume: number; auction_amount: number;
  volume_ratio_pct: number | null;
}
export interface AuctionReport {
  date?: string; captured_at?: string; phase?: string;
  source: string; basis: string; stock_count: number;
  stored?: boolean; degraded?: boolean;
  top_pct: AuctionRow[]; top_amount: AuctionRow[];
  top_volume_ratio: AuctionRow[]; watchlist: AuctionRow[];
}
export interface SentimentDay {
  date: string; limit_up: number; limit_down: number;
  broken_board: number; broken_rate_pct: number | null;
  max_consecutive: number; up: number; down: number; flat: number;
  total_amount: number; median_pct: number | null;
  temperature: number; label: string; updated_at: string;
}
export interface SentimentHistory {
  items: SentimentDay[]; basis: string;
  current_percentile: number | null; percentile_note: string;
  temperature_formula: string;
}
export interface AnnouncementPdfItem {
  title: string; time: number | null; pdf_url: string;
  status: string; error: string; text_chars?: number;
  facts: { kind: string; label: string; value: string;
    context: string }[];
}
export interface AnnouncementPdfReport {
  code: string; status: string; error: string; basis?: string;
  items: AnnouncementPdfItem[];
}

// ---- competitor gaps: limit review / reason cards / screener /
// event calendar / valuation coordinate / portfolio backtest ----
export type GapRecord = Record<string, unknown>;
export interface ScreenerCondition {
  field: string; op: string; value: number | string | boolean;
  value2?: number; raw?: string; label?: string; unit?: string;
  source?: string;
}
export const api8 = {
  limitReview: () => get<GapRecord>("/api/v1/market/limit-review"),
  reasonCards: () => get<GapRecord>("/api/v1/anomalies/reason-cards"),
  screenerParse: (text: string) =>
    send<{ text: string; conditions: ScreenerCondition[];
      unparsed: string[]; note: string }>(
      "/api/v1/screener/parse", "POST", { text }),
  screenerRun: (body: Record<string, unknown>) =>
    send<GapRecord>("/api/v1/screener/run", "POST", body),
  eventCalendar: (scope: string, days = 30) =>
    get<GapRecord>(`/api/v1/events/calendar?scope=${scope}&days=${days}`),
  valuation: (symbol: string) =>
    get<GapRecord>(
      `/api/v1/valuation/coordinate?symbol=${encodeURIComponent(symbol)}`),
  portfolioBacktest: (body: Record<string, unknown>) =>
    send<GapRecord>("/api/v1/backtest/portfolio", "POST", body),
  closePosition: (id: number, body: Record<string, unknown>) =>
    send<PositionsReport>(`/api/v1/positions/${id}/close`, "POST", body),
  closedPositions: () =>
    get<{ items: GapRecord[] }>("/api/v1/positions/closed"),
};

// 股东户数 + 券商研报 (display only, not in scoring/guardrails).
export interface HolderSection {
  status: string; source: string; cached: boolean; stale: boolean;
  fetched_at: string; error: string | null;
  latest: { report_date: string | null; notice_date: string | null;
    holder_num: number | null } | null;
  previous: { report_date: string | null; notice_date: string | null;
    holder_num: number | null } | null;
  change: number | null; change_pct: number | null;
  periods: number; note: string;
}
export interface BrokerReportSection {
  status: string; source: string; cached: boolean; stale: boolean;
  fetched_at: string; error: string | null;
  total: number | null; shown: number;
  items: { publish_date: string | null; org_name: string;
    rating: string; title: string;
    forecast_eps: { this_year: number | null;
      next_year: number | null; next_two_year: number | null } }[];
  note: string;
}
export interface StockEvidence {
  code: string; holder: HolderSection;
  broker_reports: BrokerReportSection; disclaimer: string;
}
export const api9 = {
  holderReports: (code: string) =>
    get<StockEvidence>(`/api/v1/stock/${code}/holder-reports`),
};
