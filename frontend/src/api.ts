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

async function get<T>(path: string): Promise<T> {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path} -> ${r.status}`);
  return r.json() as Promise<T>;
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

export interface Sources {
  items: unknown[]; collecting: boolean;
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
}
export interface BacktestResult {
  symbol: string; source: string; strategy: string; strategy_label: string;
  bars: number; start: string; end: string; trades: number;
  win_rate: number; total_return_pct: number; max_drawdown_pct: number;
  sharpe: number; final_equity: number;
  equity_curve: { date: string; equity: number }[];
  trade_list: { date: string; price: number; exit_date: string;
    exit_price: number; return_pct: number }[];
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
    institution: ScorePart; volume: ScorePart };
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
      kb_version?: string; index_version?: number }>(
      `/api/v1/knowledge?category=${category}&q=${encodeURIComponent(q)}`),
  importKnowledge: (filename: string, contentText?: string,
    contentBase64?: string) =>
    send<{ id: number; version: number; chunk_count: number;
      index_version: number }>("/api/v1/knowledge/import", "POST",
      { filename, content_text: contentText,
        content_base64: contentBase64 }),
  picks: (force = false) =>
    get<Picks>(`/api/v1/analysis/picks${force ? "?force=true" : ""}`),
  capital: (force = false) =>
    get<CapitalSignals>(`/api/v1/capital/signals${force ? "?force=true" : ""}`),
  analysis: () =>
    get<{ news: AnalyzedNews[]; anomalies: (Anomaly & AnalyzedNews)[] }>(
      "/api/v1/events/analysis?limit=50"),
  notes: () => get<{ items: Note[] }>("/api/v1/notes"),
  addNote: (title: string, body: string, tags: string[]) =>
    send<{ id: number }>("/api/v1/notes", "POST", { title, body, tags }),
  deleteNote: (id: number) => send(`/api/v1/notes/${id}`, "DELETE"),
  strategies: () =>
    get<{ items: { id: string; label: string }[] }>(
      "/api/v1/backtest/strategies"),
  financialCheck: (code: string) =>
    get<FinancialCheck>(`/api/v1/stock/${code}/financial-check`),
  backtest: (symbol: string, strategy: string) =>
    get<BacktestResult>(
      `/api/v1/backtest?symbol=${encodeURIComponent(symbol)}&strategy=${strategy}`),
};

export interface InstitutionRow {
  code: string; name: string; net_yi: number; buy_yi: number;
  sell_yi: number; seats: number; change_rate: number; close_price: number;
}
export interface BlockTrade {
  code: string; name: string; deal_price: number; close_price: number;
  premium_pct: number; discount_pct: number; amount_yi: number;
  buyer: string; seller: string; change_rate: number;
}
export interface VolumeSignal {
  code: string; name: string; price: number; pct: number;
  amount_yi: number; signal: string; reason: string;
}
export interface CapitalSignals {
  trade_date: string; updated_at: string; stale: boolean;
  institution_net_buy: InstitutionRow[];
  institution_net_sell: InstitutionRow[];
  block_trade_discounts: BlockTrade[];
  northbound: { note: string } & Record<string, {
    label: string; date: string; points: number;
    first_raw: string; last_raw: string } | string>;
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
  kline: (code: string) =>
    get<{ symbol: string; source: string; bars: KBar[] }>(
      `/api/v1/stock/${code}/kline?count=120`),
  restore: async (file: File) => {
    const r = await fetch("/api/v1/system/restore", {
      method: "POST", body: await file.arrayBuffer(),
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
export interface AnalysisCard {
  symbol: string; code: string; name: string; score: number;
  verdict: string; risks: string[];
  // 大白话操作总结（规则版）；旧后端可能缺失，故可选。
  plain_summary?: string;
  evidence: { id: string; kind: string; text: string }[];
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
    trend?: { label?: string; source_records?: {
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
  evidence: { id: string; kind: string; text: string }[];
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
  analysisCard: (symbol: string) =>
    get<AnalysisCard>(`/api/v1/stocks/${symbol}/analysis-card`),
  researchReport: (symbol: string) =>
    get<ResearchReport>(`/api/v1/stocks/${symbol}/research-report`),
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
