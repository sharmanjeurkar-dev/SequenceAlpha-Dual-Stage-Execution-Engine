export type AccountMode = '1' | '2' | 'compare';

export type ViewId =
  | 'portfolio'
  | 'stock'
  | 'multichart'
  | 'search'
  | 'ledger'
  | 'logs';

export interface PortfolioSlot {
  slot_id: number;
  symbol: string | null;
  entry_date: string | null;
  entry_price: number | null;
  current_shares: number;
  original_shares: number;
  peak_price: number | null;
  peak_gain: number;
  target_hit: boolean;
  stop_price: number | null;
  holding_bar: number;
  expiry_bar: number;
  volatility_20d: number;
  ltp: number | null;
  prev_close?: number | null;
  pnl_pct: number;
  day_change_pct: number;
  day_pnl?: number;
}

export interface PriceBar {
  time: string;
  shortTime?: string;
  price: number;
  open?: number;
  high?: number;
  low?: number;
  volume?: number;
  ema?: number;
  isUp?: boolean;
}

export interface PaperOrder {
  order_id: string | number;
  timestamp: string;
  account: string;
  symbol: string;
  action: string;
  shares: number;
  price: number;
  turnover: number;
  commission: number;
  slippage: number;
  reason: string;
  pnl?: number | string;
  pnl_pct?: number | string;
}

export interface PaperTrade {
  trade_id: string | number;
  account: string;
  symbol: string;
  entry_date: string;
  exit_date: string;
  holding_days: number;
  shares: number;
  entry_price: number;
  exit_price: number;
  cost_basis: number;
  exit_value: number;
  gross_pnl: number;
  total_commission: number;
  net_pnl: number;
  net_return_pct: number;
  outcome: string;
  exit_reason: string;
}

export interface DailySummaryPoint {
  date: string;
  portfolio_value?: number;
  cash_balance?: number;
  invested_value?: number;
  day_pnl?: number;
  cumulative_return_pct?: number;
  active_slots?: number;
  win_rate_pct?: number;
}

export interface PaperDualDailyRow {
  date: string;
  acc1_pv: number;
  acc1_cash: number;
  acc1_day_pnl: number;
  acc1_cum_ret: number;
  acc1_slots: number;
  acc1_win_rate: number;
  acc2_pv: number;
  acc2_cash: number;
  acc2_day_pnl: number;
  acc2_cum_ret: number;
  acc2_slots: number;
  acc2_win_rate: number;
  alpha_spread_pct: number;
  macro_regime: string;
}

export interface TftCandidateSummary {
  symbol: string;
  as_of_date: string;
  p10_bearish: number;
  p50_median_alpha: number;
  p90_bullish_breakout: number;
  upside_skew: number;
  conviction_score: number;
  directional_loss: number;
  decile_rank: number;
}

export interface PendingMcEntry {
  symbol: string;
  slot_id: number;
  shortlisted_date: string;
  shortlist_price: number;
  allocated_cash: number;
  volatility_20d: number;
  tft_p50: number;
  upside_skew: number;
  streak: number;
  last_signal: string;
  last_p_wait: number | null;
  last_eval_time: string | null;
  status: string;
}

export interface AccountBundle {
  account_id: number;
  title: string;
  model_name: string;
  gating_name: string;
  portfolio: {
    last_updated?: string;
    cash_balance?: number;
    portfolio_value?: number;
    slots?: PortfolioSlot[];
    quarantine?: Record<string, number>;
    macro_regime?: Record<string, unknown>;
  };
  portfolio_value: number;
  cash_balance: number;
  day_pnl?: number;
  day_pnl_pct?: number;
  slots: PortfolioSlot[];
  pending_mc_entries?: PendingMcEntry[];
  symbol_charts: Record<string, PriceBar[]>;
  quarantine: Record<string, number>;
  daily_summary: DailySummaryPoint[];
  orders: PaperOrder[];
  trades: PaperTrade[];
  tft_candidates: TftCandidateSummary[];
}

export interface CandidateFunnelRow {
  rank: number;
  symbol: string;
  as_of_date: string;
  close: number | null;
  turnover_20d_cr: number | null;
  p10: number;
  p50: number;
  p90: number;
  upside_skew: number;
  p50_passed: boolean;
  skew_passed: boolean;
  hygiene_passed: boolean;
  quarantine_passed: boolean;
  mc_available: boolean;
  status: string;
}

export interface FeaturePoint {
  time: string;
  value: number;
}

export interface FeatureMetric {
  key: string;
  label: string;
  subtitle?: string;
  group?: string;
  format: 'pct' | 'num' | 'z' | 'inr' | 'x' | 'bps' | string;
  latest: number | null;
  prev?: number | null;
  min_60d?: number | null;
  max_60d?: number | null;
  series: FeaturePoint[];
}

export interface GateEvaluation {
  key: string;
  label: string;
  rule: string;
  value: string;
  passed: boolean;
}

export interface ChartReferenceMarker {
  type: 'ENTRY' | 'EXIT' | 'STOP' | 'TARGET_1';
  date: string;
  price: number;
  label: string;
}

export interface MonteCarloPayload {
  available: boolean;
  mode: 'entry' | 'exit';
  reason?: string;
  is_live_queue?: boolean;
  session_date?: string;
  n_simulations?: number;
  alpha?: number;
  weight?: number;
  steps?: number;
  anchor_time?: string;
  decision_time?: string;
  holding_bar?: number;
  expiry_bar?: number;
  entry_price?: number;
  stop_price?: number;
  target_1_price?: number;
  start_price?: number;
  day_open?: number;
  fill_price?: number;
  is_bps?: number;
  mu?: number;
  sigma?: number;
  f_mean?: number;
  p_wait?: number;
  cvar?: number;
  signal?: string;
  streak?: number;
  step_labels?: string[];
  realized_path?: number[];
  chosen_offset?: number;
}

export interface SymbolAnalysisPayload {
  found: boolean;
  symbol: string;
  resolved_parquet_symbol?: string;
  error?: string;
  as_of_date: string;
  data_basis: 'DAILY_ONLY' | 'LIVE_AND_DAILY';
  data_basis_notice?: string;
  is_live_feed?: boolean;
  latest_close: number;
  prev_close: number;
  ltp?: number;
  change_1d_pct: number;
  avg_turnover_20d: number;
  volatility_20d: number;
  series_code: string;
  daily_bars: PriceBar[];
  intraday_bars?: PriceBar[];
  features: FeatureMetric[];
  tft: {
    symbol: string;
    rank: number;
    total_ranked: number;
    decile: number;
    as_of_date: string;
    p10: number;
    p50: number;
    p90: number;
    upside_skew: number;
    uncertainty_spread: number;
  } | null;
  gates: GateEvaluation[];
  all_gates_passed: boolean;
  macro_regime: {
    status: string;
    is_bear: boolean;
    target_cohort_size: number;
    cash_buffer_pct: number;
  };
  slot?: PortfolioSlot | null;
  markers?: ChartReferenceMarker[];
  intraday?: {
    available: boolean;
    reason: string | null;
    as_of_session: string | null;
    features: FeatureMetric[];
  };
  mc_entry?: MonteCarloPayload;
  mc_exit?: MonteCarloPayload;
}

export interface UniverseSearchItem {
  symbol: string;
  ticker: string;
  series: string;
  last_date: string;
  close: number;
  change_1d_pct: number;
  turnover_20d: number;
  has_intraday: boolean;
  p50_5y: number | null;
  rank_5y: number | null;
}

export interface ActionLogEvent {
  id: string;
  timestamp: string;
  account: string;
  category: 'FILL' | 'EXIT' | 'GATE' | 'SYSTEM' | 'STREAM' | string;
  symbol: string;
  summary: string;
  detail: string;
  payload: Record<string, unknown>;
}

export interface ActionLogsPayload {
  diagnostics: {
    server_time_ist: string;
    market_session: string;
    ws_active_clients: number;
    fyers_token: {
      present: boolean;
      last_refreshed: string;
      age_hours: number | null;
      healthy: boolean;
    };
    state_sync: {
      account_1_5y_updated: string;
      account_2_10y_updated: string;
      daily_parquets_indexed: number;
      intraday_5m_parquets_available: number;
    };
    macro_regime: {
      regime_status: string;
      is_bear_regime: boolean;
      action_mode: string;
      target_cohort_size: number;
      cash_buffer_pct: number;
      summary: string;
      nifty?: {
        status: string;
        close: number | null;
        sma_200: number | null;
        sma_50: number | null;
        vol_20d_ann: number | null;
        reasons: string[];
      };
      nasdaq?: {
        status: string;
        close: number | null;
        sma_200: number | null;
        sma_50: number | null;
        vol_20d_ann: number | null;
        reasons: string[];
      };
    };
  };
  events: ActionLogEvent[];
}
