import React, { useEffect, useMemo, useState } from 'react';
import { API_BASE } from '../hooks/useSequenceAlphaData';
import type {
  AccountBundle,
  AccountMode,
  SymbolAnalysisPayload,
} from '../types/telemetry';
import { cleanSymbol, formatInr, formatPct, formatSignedInr } from '../utils/format';
import { FeatureSparkCard } from './FeatureSparkCard';
import { MonteCarloCanvas } from './MonteCarloCanvas';
import { PriceLineChart } from './PriceLineChart';

interface StockDeepDiveViewProps {
  symbol: string | null;
  accountMode: AccountMode;
  account1: AccountBundle | null;
  account2: AccountBundle | null;
  onSelectSymbol: (symbol: string) => void;
  onBackToPortfolio: () => void;
}

const FEATURE_GROUPS = [
  'All',
  'Momentum & Trend',
  'Volatility & Range',
  'Volume & Structure',
  'Cross-Market & Macro',
] as const;

export const StockDeepDiveView: React.FC<StockDeepDiveViewProps> = ({
  symbol,
  accountMode,
  account1,
  account2,
  onSelectSymbol,
  onBackToPortfolio,
}) => {
  const activeAccId = accountMode === '2' ? 2 : 1;
  const activeBundle = activeAccId === 2 ? account2 : account1;

  const heldSymbols = useMemo(() => {
    const slots = activeBundle?.slots || [];
    return slots
      .filter((s) => Boolean(s.symbol))
      .map((s) => s.symbol as string);
  }, [activeBundle?.slots]);

  const resolvedSymbol =
    symbol ||
    heldSymbols[0] ||
    activeBundle?.tft_candidates?.[0]?.symbol ||
    'NSE:PFOCUS-EQ';

  const [analysis, setAnalysis] = useState<SymbolAnalysisPayload | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [chartResolution, setChartResolution] = useState<'intraday' | 'daily'>('intraday');
  const [priceExpanded, setPriceExpanded] = useState<boolean>(false);
  const [selectedGroup, setSelectedGroup] = useState<string>('All');

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);

    const load = async () => {
      try {
        const url = `${API_BASE}/api/symbol-analysis?symbol=${encodeURIComponent(
          resolvedSymbol
        )}&account=${activeAccId}&mode=live`;
        const res = await fetch(url);
        if (!res.ok) {
          throw new Error(`Analysis request failed (${res.status})`);
        }
        const json: SymbolAnalysisPayload = await res.json();
        if (!cancelled) {
          setAnalysis(json);
          if (!json.intraday_bars || json.intraday_bars.length < 2) {
            setChartResolution('daily');
          }
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Failed to load stock analysis');
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    };

    void load();
    return () => {
      cancelled = true;
    };
  }, [resolvedSymbol, activeAccId]);

  const filteredDailyFeatures = useMemo(() => {
    const list = analysis?.features || [];
    if (selectedGroup === 'All') return list;
    return list.filter((f) => f.group === selectedGroup);
  }, [analysis?.features, selectedGroup]);

  const slot = analysis?.slot;
  const isHeld = Boolean(slot && slot.symbol);
  const unrealizedInr =
    isHeld && slot?.entry_price && slot?.ltp
      ? (slot.ltp - slot.entry_price) * slot.current_shares
      : null;
  const slotDayPnlInr =
    isHeld && slot
      ? typeof slot.day_pnl === 'number'
        ? slot.day_pnl
        : slot.ltp && slot.day_change_pct
        ? (slot.ltp - slot.ltp / (1 + slot.day_change_pct / 100)) * slot.current_shares
        : 0
      : null;

  const activeBars =
    chartResolution === 'intraday' &&
    analysis?.intraday_bars &&
    analysis.intraday_bars.length >= 2
      ? analysis.intraday_bars
      : analysis?.daily_bars || [];

  return (
    <div className="space-y-5">
      {/* Top Breadcrumb + Quick Holding Switcher */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <button type="button" onClick={onBackToPortfolio} className="btn-secondary btn-compact">
            Back to Portfolio
          </button>
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-[var(--text-primary)]">
              {cleanSymbol(resolvedSymbol)}
            </h1>
            <p className="text-xs text-[var(--text-secondary)]">
              {activeAccId === 2 ? 'Account 2 (10Y National)' : 'Account 1 (5Y Champion)'} ·{' '}
              {isHeld ? `Held in Slot #${slot?.slot_id}` : 'Candidate / Universe Inspection'}
            </p>
          </div>
        </div>

        {heldSymbols.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Active holdings quick switch">
            <span className="text-xs text-[var(--text-muted)] mr-1">Holdings:</span>
            {heldSymbols.map((sym) => {
              const active = sym === resolvedSymbol;
              return (
                <button
                  key={sym}
                  type="button"
                  aria-pressed={active}
                  onClick={() => onSelectSymbol(sym)}
                  className={`h-7 px-2.5 rounded-[4px] text-xs tabular-mono border transition-colors ${
                    active
                      ? 'bg-[var(--accent-primary)] text-[var(--text-inverse)] border-[var(--accent-primary)]'
                      : 'bg-[var(--bg-surface)] text-[var(--text-primary)] border-[var(--border-subtle)] hover:bg-[var(--bg-surface-muted)]'
                  }`}
                >
                  {cleanSymbol(sym).split('-')[0]}
                </button>
              );
            })}
          </div>
        )}
      </div>

      {loading ? (
        <div role="status" className="surface-card p-6 text-sm text-[var(--text-secondary)]">
          Computing live price series, Monte Carlo paths, and 22 canonical features for{' '}
          {resolvedSymbol}...
        </div>
      ) : error || !analysis || !analysis.found ? (
        <div role="alert" className="surface-card p-6 space-y-2 border-[var(--status-error)]">
          <div className="text-base font-semibold text-[var(--status-error)]">
            Unable to load symbol analysis
          </div>
          <p className="text-sm text-[var(--text-secondary)]">
            {error || analysis?.error || `No historical record found for ${resolvedSymbol}.`}
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* LEFT STAGE: Stock Summary, Line Price Chart, and Compact 10k Monte Carlo */}
          <div
            className={`space-y-4 min-w-0 w-full transition-all duration-200 ${
              priceExpanded ? 'lg:col-span-12' : 'lg:col-span-5'
            }`}
          >
            {/* Quote & Position Summary Strip */}
            <div className="surface-card p-4 space-y-3">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <div className="flex items-baseline gap-2.5">
                  <span className="tabular-mono text-2xl font-semibold text-[var(--text-primary)]">
                    {formatInr(analysis.ltp ?? analysis.latest_close)}
                  </span>
                  <span
                    className={`tabular-mono text-sm font-medium ${
                      (slot?.day_change_pct ?? analysis.change_1d_pct) >= 0
                        ? 'text-[var(--status-success)]'
                        : 'text-[var(--status-error)]'
                    }`}
                  >
                    {formatPct(slot?.day_change_pct ?? analysis.change_1d_pct)} (1D)
                  </span>
                </div>
                <span className="tabular-mono text-xs text-[var(--text-muted)]">
                  Series -{analysis.series_code} · EOD {analysis.as_of_date}
                </span>
              </div>

              {isHeld && slot ? (
                <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 pt-2 border-t border-[var(--border-subtle)] text-xs">
                  <div>
                    <div className="text-[var(--text-muted)]">Entry Price</div>
                    <div className="tabular-mono font-semibold text-[var(--text-primary)]">
                      {formatInr(slot.entry_price)}
                    </div>
                    <div className="tabular-mono text-[var(--text-muted)]">{slot.entry_date}</div>
                  </div>
                  <div>
                    <div className="text-[var(--text-muted)]">Day P&amp;L</div>
                    <div
                      className={`tabular-mono font-semibold ${
                        (slotDayPnlInr ?? 0) >= 0
                          ? 'text-[var(--status-success)]'
                          : 'text-[var(--status-error)]'
                      }`}
                    >
                      {formatSignedInr(slotDayPnlInr)} ({formatPct(slot.day_change_pct)})
                    </div>
                    <div className="tabular-mono text-[var(--text-muted)]">
                      Prev {formatInr(slot.prev_close ?? analysis.prev_close)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[var(--text-muted)]">Total Unrealized</div>
                    <div
                      className={`tabular-mono font-semibold ${
                        slot.pnl_pct >= 0
                          ? 'text-[var(--status-success)]'
                          : 'text-[var(--status-error)]'
                      }`}
                    >
                      {formatSignedInr(unrealizedInr)} ({formatPct(slot.pnl_pct)})
                    </div>
                    <div className="tabular-mono text-[var(--text-muted)]">
                      {slot.current_shares}/{slot.original_shares} sh
                    </div>
                  </div>
                  <div>
                    <div className="text-[var(--text-muted)]">Active Stop</div>
                    <div className="tabular-mono font-semibold text-[var(--status-error)]">
                      {formatInr(slot.stop_price)}
                    </div>
                    <div className="tabular-mono text-[var(--text-muted)]">
                      T1 {slot.target_hit ? 'Booked 50%' : formatInr((slot.entry_price || 0) * 1.06)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[var(--text-muted)]">Holding Horizon</div>
                    <div className="tabular-mono font-semibold text-[var(--text-primary)]">
                      Bar {slot.holding_bar} / {slot.expiry_bar || 5}
                    </div>
                    <div className="tabular-mono text-[var(--text-muted)]">
                      Peak {formatPct((slot.peak_gain || 0) * 100)}
                    </div>
                  </div>
                </div>
              ) : (
                <div className="grid grid-cols-3 gap-2.5 pt-2 border-t border-[var(--border-subtle)] text-xs">
                  <div>
                    <div className="text-[var(--text-muted)]">20D Avg Turnover</div>
                    <div className="tabular-mono font-semibold">
                      ₹{(analysis.avg_turnover_20d / 1e7).toFixed(2)} Cr
                    </div>
                  </div>
                  <div>
                    <div className="text-[var(--text-muted)]">20D Daily Vol</div>
                    <div className="tabular-mono font-semibold">
                      {(analysis.volatility_20d * 100).toFixed(2)}%
                    </div>
                  </div>
                  <div>
                    <div className="text-[var(--text-muted)]">Gates Passed</div>
                    <div
                      className={`font-semibold ${
                        analysis.all_gates_passed
                          ? 'text-[var(--status-success)]'
                          : 'text-[var(--status-warning)]'
                      }`}
                    >
                      {analysis.gates.filter((g) => g.passed).length} / {analysis.gates.length}
                    </div>
                  </div>
                </div>
              )}
            </div>

            {/* Price Line Chart with Strict Grid, Live/Static Dot, Entry/Exit Dashed Lines & History Scroll */}
            <PriceLineChart
              symbol={analysis.symbol}
              bars={activeBars}
              isLiveFeed={Boolean(analysis.is_live_feed && chartResolution === 'intraday')}
              markers={analysis.markers || []}
              compactHeight={240}
              expandedHeight={380}
              onExpandChange={setPriceExpanded}
              timeframeLabel={
                chartResolution === 'intraday' ? '1H Session Series' : 'Daily EOD Series'
              }
              headerActions={
                <div
                  role="group"
                  aria-label="Price chart resolution"
                  className="inline-flex bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-0.5"
                >
                  <button
                    type="button"
                    disabled={!analysis.intraday_bars || analysis.intraday_bars.length < 2}
                    aria-pressed={chartResolution === 'intraday'}
                    onClick={() => setChartResolution('intraday')}
                    className={`h-6 px-2 rounded-[3px] text-xs font-medium ${
                      chartResolution === 'intraday'
                        ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] border border-[var(--border-control)]'
                        : 'text-[var(--text-secondary)]'
                    }`}
                  >
                    1H
                  </button>
                  <button
                    type="button"
                    aria-pressed={chartResolution === 'daily'}
                    onClick={() => setChartResolution('daily')}
                    className={`h-6 px-2 rounded-[3px] text-xs font-medium ${
                      chartResolution === 'daily'
                        ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] border border-[var(--border-control)]'
                        : 'text-[var(--text-secondary)]'
                    }`}
                  >
                    1D
                  </button>
                </div>
              }
            />

            {/* Option B: Dedicated Compact 10,000-Path Monte Carlo Simulation Panel */}
            <MonteCarloCanvas
              symbol={analysis.symbol}
              mcEntry={analysis.mc_entry}
              mcExit={analysis.mc_exit}
              isHeld={isHeld}
            />
          </div>

          {/* RIGHT STAGE: All Signal Values, Gating Boxes & Rolling Feature Graphs */}
          <div
            className={`space-y-5 min-w-0 w-full ${
              priceExpanded ? 'lg:col-span-12' : 'lg:col-span-7'
            }`}
          >
            {/* 1. TFT Signal Quantile Value Boxes */}
            <section aria-labelledby="tft-quantiles-heading" className="surface-card p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 id="tft-quantiles-heading" className="text-sm font-semibold">
                  TFT Multi-Quantile Signal &amp; Gating Values
                </h2>
                {analysis.tft ? (
                  <span className="tabular-mono text-xs text-[var(--text-secondary)]">
                    Rank #{analysis.tft.rank} of {analysis.tft.total_ranked} · Decile D
                    {analysis.tft.decile}
                  </span>
                ) : (
                  <span className="text-xs text-[var(--text-muted)]">
                    Not present in latest TFT inference cache
                  </span>
                )}
              </div>

              {analysis.tft && (
                <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 text-xs">
                  <div className="bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-2.5">
                    <div className="text-[var(--text-muted)]">p10 (Downside)</div>
                    <div className="tabular-mono text-sm font-semibold text-[var(--status-error)] mt-0.5">
                      {formatPct(analysis.tft.p10 * 100)}
                    </div>
                  </div>
                  <div className="bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-2.5">
                    <div className="text-[var(--text-muted)]">p50 (Rank Score)</div>
                    <div
                      className={`tabular-mono text-sm font-semibold mt-0.5 ${
                        analysis.tft.p50 > 0
                          ? 'text-[var(--status-success)]'
                          : 'text-[var(--status-error)]'
                      }`}
                    >
                      {formatPct(analysis.tft.p50 * 100)}
                    </div>
                  </div>
                  <div className="bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-2.5">
                    <div className="text-[var(--text-muted)]">p90 (Upside)</div>
                    <div className="tabular-mono text-sm font-semibold text-[var(--status-success)] mt-0.5">
                      {formatPct(analysis.tft.p90 * 100)}
                    </div>
                  </div>
                  <div className="bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-2.5">
                    <div className="text-[var(--text-muted)]">Upside Skew</div>
                    <div className="tabular-mono text-sm font-semibold text-[var(--text-primary)] mt-0.5">
                      {analysis.tft.upside_skew.toFixed(2)}x
                    </div>
                  </div>
                  <div className="bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-2.5">
                    <div className="text-[var(--text-muted)]">Band Width</div>
                    <div className="tabular-mono text-sm font-semibold text-[var(--text-primary)] mt-0.5">
                      {(analysis.tft.uncertainty_spread * 100).toFixed(2)}%
                    </div>
                  </div>
                </div>
              )}

              {/* Gating & Hygiene Boxes */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1">
                {analysis.gates.map((g) => (
                  <div
                    key={g.key}
                    className="flex items-center justify-between gap-2 px-3 py-2 rounded-[4px] border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-xs"
                  >
                    <div className="min-w-0">
                      <div className="font-medium text-[var(--text-primary)] truncate">
                        {g.label}
                      </div>
                      <div className="text-[var(--text-muted)] truncate">{g.rule}</div>
                    </div>
                    <div className="text-right shrink-0">
                      <div className="tabular-mono font-medium text-[var(--text-primary)]">
                        {g.value}
                      </div>
                      <span
                        className={`inline-block tabular-mono font-semibold ${
                          g.passed
                            ? 'text-[var(--status-success)]'
                            : 'text-[var(--status-error)]'
                        }`}
                      >
                        {g.passed ? 'PASS' : 'FAIL'}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </section>

            {/* 2. Intraday 5-Minute Execution Feature Graphs */}
            <section aria-labelledby="intraday-features-heading" className="space-y-2.5">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 id="intraday-features-heading" className="text-sm font-semibold">
                  Intraday 5-Minute Execution Features
                </h2>
                {analysis.intraday?.available && (
                  <span className="tabular-mono text-xs text-[var(--text-muted)]">
                    Session {analysis.intraday.as_of_session}
                  </span>
                )}
              </div>

              {analysis.intraday?.available && analysis.intraday.features.length > 0 ? (
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                  {analysis.intraday.features.map((feat) => (
                    <FeatureSparkCard key={feat.key} feature={feat} />
                  ))}
                </div>
              ) : (
                <div className="surface-card p-3.5 text-xs text-[var(--text-secondary)]">
                  {analysis.intraday?.reason ||
                    '5-minute intraday feature history is not available for this symbol.'}
                </div>
              )}
            </section>

            {/* 3. All 22 Canonical Model Training Feature Graphs */}
            <section aria-labelledby="daily-features-heading" className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 id="daily-features-heading" className="text-sm font-semibold">
                    Model Signal Features (22 Rolling Daily Factors)
                  </h2>
                  <p className="text-xs text-[var(--text-secondary)]">
                    Click Expand on any feature card to inspect and scroll its 160-day history.
                  </p>
                </div>

                <div
                  role="group"
                  aria-label="Filter feature groups"
                  className="flex flex-wrap items-center gap-1"
                >
                  {FEATURE_GROUPS.map((grp) => {
                    const active = selectedGroup === grp;
                    return (
                      <button
                        key={grp}
                        type="button"
                        aria-pressed={active}
                        onClick={() => setSelectedGroup(grp)}
                        className={`h-7 px-2.5 rounded-[4px] text-xs font-medium border transition-colors ${
                          active
                            ? 'bg-[var(--accent-primary)] text-[var(--text-inverse)] border-[var(--accent-primary)]'
                            : 'bg-[var(--bg-surface)] text-[var(--text-secondary)] border-[var(--border-subtle)] hover:bg-[var(--bg-surface-muted)]'
                        }`}
                      >
                        {grp}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                {filteredDailyFeatures.map((feat) => (
                  <FeatureSparkCard key={feat.key} feature={feat} />
                ))}
              </div>
            </section>
          </div>
        </div>
      )}
    </div>
  );
};
