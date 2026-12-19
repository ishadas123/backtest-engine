export type RunStatus = "QUEUED" | "RUNNING" | "DONE" | "FAILED" | "CANCELLED";

export interface RunConfig {
  strategy: string;
  params: Record<string, unknown>;
  start: string;
  end: string;
  data_tier: string;
  initial_capital: string;
  allow_modeled_prices: boolean;
}

export interface Run {
  run_id: number;
  strategy: string;
  status: RunStatus;
  config: RunConfig;
  config_hash: string;
  data_snapshot_id: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
}

export interface Coverage {
  calendar: { first: string; last: string; trading_days: number } | null;
  instruments: number;
  candle_rows_1m: number;
  eod_rows: number;
}

export interface Structure {
  net_premium: string;
  max_profit: string | null;
  max_loss: string | null;
  loss_possible: boolean;
  breakevens: string[];
  reward_risk: string | null;
}

export interface MonthRow {
  month: string;
  expiry: string | null;
  status: "TRADED" | "SKIPPED" | "FAILED";
  reason: string;
  spot_at_decision: string | null;
  atm: string | null;
  net_pnl: string | null;
  costs: string | null;
  gross_pnl: string | null;
  decision_day: string | null;
  entry_day: string | null;
  exit_day: string | null;
  stops_hit: number | null;
  stopped_legs: string[];
  outcome: string | null;
  structure: Structure | null;
}

export interface YearRow { year: number; months: number; profitable: number; net_pnl: string; costs: string; best: string; worst: string }

export interface TradeRow {
  expiry: string;
  leg: string;
  strike: string | null;
  option_type: string | null;
  instrument_id: number;
  direction: string;
  entry_ts: string;
  exit_ts: string;
  lots: number;
  entry_price: string;
  exit_price: string;
  gross_pnl: string;
  costs: string;
  net_pnl: string;
}

export interface Metrics {
  months_traded: number;
  months_skipped: number;
  months_failed: number;
  net_pnl?: string;
  gross_pnl?: string;
  total_costs?: string;
  months_losing?: number;
  avg_win_month?: string | null;
  avg_loss_month?: string | null;
  win_loss_ratio?: string | null;
  longest_win_streak?: number;
  longest_loss_streak?: number;
  months_with_stop?: number;
  stops_hit_total?: number;
  drawdown_peak_date?: string | null;
  drawdown_trough_date?: string | null;
  months_profitable?: number;
  month_win_rate_pct?: string;
  best_month?: string;
  worst_month?: string;
  avg_month?: string;
  month_profit_factor?: string | null;
  start_equity?: string;
  end_equity?: string;
  total_return_pct?: string | null;
  max_drawdown?: string;
  max_drawdown_pct?: string | null;
}

export interface RunResult {
  run_id: number;
  strategy: string;
  data_tier: string;
  data_tier_label: string;
  data_snapshot_id: string | null;
  labels: string[];
  params_used: Record<string, string | null>;
  counts: { TRADED: number; SKIPPED: number; FAILED: number };
  metrics: Metrics;
  months: MonthRow[];
  trades: TradeRow[];
  equity: { ts: string | null; equity: string; drawdown: string; drawdown_pct: string | null }[];
  yearly: YearRow[];
}
