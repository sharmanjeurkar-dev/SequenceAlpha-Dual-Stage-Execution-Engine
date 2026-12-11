import React, { useEffect, useMemo, useState } from 'react';
import { API_BASE } from '../hooks/useSequenceAlphaData';
import type {
  AccountMode,
  SymbolAnalysisPayload,
  UniverseSearchItem,
} from '../types/telemetry';
import { cleanSymbol, formatInr, formatPct } from '../utils/format';
import { FeatureSparkCard } from './FeatureSparkCard';
import { PriceLineChart } from './PriceLineChart';

interface SearchAnalysisViewProps {
  accountMode: AccountMode;
}

const FEATURE_GROUPS = [
  'All',
  'Momentum & Trend',
  'Volatility & Range',
  'Volume & Structure',
  'Cross-Market & Macro',
] as const;

export const SearchAnalysisView: React.FC<SearchAnalysisViewProps> = ({ accountMode }) => {
  const activeAccId = accountMode === '2' ? 2 : 1;

  const [query, setQuery] = useState<string>('');
  const [results, setResults] = useState<UniverseSearchItem[]>([]);
  const [searchLoading, setSearchLoading] = useState<boolean>(false);
  const [selectedSymbol, setSelectedSymbol] = useState<string>('NSE:360ONE-EQ');
  const [analysis, setAnalysis] = useState<SymbolAnalysisPayload | null>(null);
  const [analysisLoading, setAnalysisLoading] = useState<boolean>(true);
  const [analysisError, setAnalysisError] = useState<string | null>(null);
  const [selectedGroup, setSelectedGroup] = useState<string>('All');

  useEffect(() => {
    let cancelled = false;
    setSearchLoading(true);
    const timer = window.setTimeout(() => {
      fetch(`${API_BASE}/api/universe-search?q=${encodeURIComponent(query)}&limit=25`)
        .then((r) => (r.ok ? r.json() : []))
        .then((items: UniverseSearchItem[]) => {
          if (!cancelled && Array.isArray(items)) {
            setResults(items);
            if (!selectedSymbol && items.length > 0) {
              setSelectedSymbol(items[0].symbol);
            }
          }
        })
        .catch(() => {
          if (!cancelled) setResults([]);
        })
        .finally(() => {
          if (!cancelled) setSearchLoading(false);
        });
    }, 140);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [query, selectedSymbol]);

  useEffect(() => {
    if (!selectedSymbol) return;
    let cancelled = false;
    setAnalysisLoading(true);
    setAnalysisError(null);

    fetch(
      `${API_BASE}/api/symbol-analysis?symbol=${encodeURIComponent(
        selectedSymbol
      )}&account=${activeAccId}&mode=daily_only`
    )
      .then((r) => {
        if (!r.ok) throw new Error(`Daily analysis failed (${r.status})`);
        return r.json();
      })
      .then((data: SymbolAnalysisPayload) => {
        if (!cancelled) setAnalysis(data);
      })
      .catch((err) => {
        if (!cancelled) {
          setAnalysisError(err instanceof Error ? err.message : 'Unable to compute daily features');
        }
      })
      .finally(() => {
        if (!cancelled) setAnalysisLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [selectedSymbol, activeAccId]);

  const filteredFeatures = useMemo(() => {
    const list = analysis?.features || [];
    if (selectedGroup === 'All') return list;
    return list.filter((f) => f.group === selectedGroup);
  }, [analysis?.features, selectedGroup]);

  return (
    <div className="space-y-5">
      {/* Header + Explicit Daily-Only Data Notice */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-xl font-semibold tracking-tight text-[var(--text-primary)]">
              Universe Search &amp; Daily Feature Analysis
            </h1>
            <span className="tabular-mono text-xs font-semibold px-2.5 py-0.5 rounded-[4px] bg-[var(--tint-warning)] text-[var(--status-warning)] border border-[#E6CEA8]">
              Daily Data Only
            </span>
          </div>
          <p className="text-xs text-[var(--text-secondary)] max-w-[68ch]">
            Inspect all 22 canonical TFT model training features and 7 execution hygiene &amp; conviction gates for any stock in the NSE historical universe. All values and graphs on this screen are computed strictly on daily EOD bars (intraday 5-minute ticks are excluded).
          </p>
        </div>
      </div>

      {/* Main Split: Left Search Rail (3 cols) + Right Daily Analysis Stage (9 cols) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        {/* Left Search Panel */}
        <aside aria-label="Universe symbol search" className="lg:col-span-3 min-w-0 surface-card p-4 space-y-3">
          <div className="space-y-1.5">
            <label
              htmlFor="daily-universe-search-input"
              className="block text-xs font-medium text-[var(--text-primary)]"
            >
              Search NSE Universe (700+ Daily Parquets)
            </label>
            <input
              id="daily-universe-search-input"
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="e.g. PFOCUS, 360ONE, ABB"
              className="w-full h-9 px-3 rounded-[4px] border border-[var(--border-control)] bg-[var(--bg-surface)] text-sm tabular-mono"
            />
          </div>

          <div className="text-xs text-[var(--text-muted)] flex justify-between">
            <span>{searchLoading ? 'Searching...' : `${results.length} matching symbols`}</span>
            <span>Daily EOD</span>
          </div>

          <div className="max-h-[540px] overflow-y-auto divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)]">
            {results.length === 0 && !searchLoading ? (
              <div className="py-4 text-xs text-[var(--text-secondary)]">
                No symbols matched "{query}".
              </div>
            ) : (
              results.map((item) => {
                const active = item.symbol === selectedSymbol;
                return (
                  <button
                    key={item.symbol}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setSelectedSymbol(item.symbol)}
                    className={`w-full py-2.5 px-2.5 text-left flex items-center justify-between gap-2 transition-colors ${
                      active
                        ? 'bg-[var(--bg-surface-muted)] font-semibold'
                        : 'hover:bg-[var(--bg-surface-muted)]'
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-semibold text-[var(--text-primary)] truncate">
                        {item.ticker}
                        <span className="text-[var(--text-muted)] font-normal">
                          -{item.series}
                        </span>
                      </div>
                      <div className="tabular-mono text-xs text-[var(--text-muted)]">
                        {item.rank_5y ? `5Y Rank #${item.rank_5y}` : `EOD ${item.last_date}`}
                      </div>
                    </div>
                    <div className="text-right shrink-0 tabular-mono text-xs">
                      <div className="text-[var(--text-primary)]">{formatInr(item.close)}</div>
                      <div
                        className={
                          item.change_1d_pct >= 0
                            ? 'text-[var(--status-success)]'
                            : 'text-[var(--status-error)]'
                        }
                      >
                        {formatPct(item.change_1d_pct)}
                      </div>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </aside>

        {/* Right Daily Analysis Stage */}
        <div className="lg:col-span-9 min-w-0 space-y-5">
          {analysisLoading ? (
            <div role="status" className="surface-card p-6 text-sm text-[var(--text-secondary)]">
              Computing daily EOD training features and gating checks for {selectedSymbol}...
            </div>
          ) : analysisError || !analysis || !analysis.found ? (
            <div role="alert" className="surface-card p-6 text-sm text-[var(--status-error)]">
              {analysisError || analysis?.error || 'Symbol daily data unavailable.'}
            </div>
          ) : (
            <>
              {/* Daily Quote & Basis Header Card */}
              <div className="surface-card p-4 space-y-3">
                <div className="flex flex-wrap items-baseline justify-between gap-3">
                  <div className="flex flex-wrap items-baseline gap-3">
                    <h2 className="text-lg font-semibold text-[var(--text-primary)]">
                      {cleanSymbol(analysis.symbol)}
                    </h2>
                    <span className="tabular-mono text-lg font-semibold">
                      {formatInr(analysis.latest_close)}
                    </span>
                    <span
                      className={`tabular-mono text-sm font-medium ${
                        analysis.change_1d_pct >= 0
                          ? 'text-[var(--status-success)]'
                          : 'text-[var(--status-error)]'
                      }`}
                    >
                      {formatPct(analysis.change_1d_pct)} (1D Close)
                    </span>
                  </div>
                  <span className="tabular-mono text-xs text-[var(--text-muted)]">
                    Daily EOD Snapshot: {analysis.as_of_date} · 20D Avg Turnover ₹
                    {(analysis.avg_turnover_20d / 1e7).toFixed(2)} Cr
                  </span>
                </div>

                <p className="text-xs text-[var(--text-secondary)] bg-[var(--bg-surface-muted)] px-3 py-2 rounded-[4px] border border-[var(--border-subtle)]">
                  <strong>Basis Notice:</strong> {analysis.data_basis_notice}
                </p>
              </div>

              {/* Daily EOD Price Line Chart (Static Dot, Strict Grid, Expandable 320D History) */}
              <PriceLineChart
                symbol={analysis.symbol}
                bars={analysis.daily_bars}
                isLiveFeed={false}
                compactHeight={220}
                expandedHeight={360}
                timeframeLabel={`Daily EOD Close Series (${analysis.daily_bars.length} sessions)`}
              />

              {/* Model Conviction & Gating Evaluation Matrix */}
              <section aria-labelledby="search-gates-heading" className="surface-card p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 id="search-gates-heading" className="text-sm font-semibold">
                    Daily Model Training Output &amp; Gating Evaluation (
                    {activeAccId === 2 ? '10Y Account Rules' : '5Y Account Rules'})
                  </h3>
                  <span
                    className={`tabular-mono text-xs font-semibold px-2 py-0.5 rounded-[4px] border ${
                      analysis.all_gates_passed
                        ? 'bg-[var(--tint-success)] text-[var(--status-success)] border-[#B8DEC6]'
                        : 'bg-[var(--tint-error)] text-[var(--status-error)] border-[#EABDBD]'
                    }`}
                  >
                    {analysis.all_gates_passed ? 'ALL GATES PASSED' : 'GATED OUT'}
                  </span>
                </div>

                {analysis.tft && (
                  <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 text-xs">
                    <div className="bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-2.5">
                      <div className="text-[var(--text-muted)]">Daily TFT Rank</div>
                      <div className="tabular-mono text-sm font-semibold mt-0.5">
                        #{analysis.tft.rank} / {analysis.tft.total_ranked}
                      </div>
                    </div>
                    <div className="bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-2.5">
                      <div className="text-[var(--text-muted)]">p10 Forecast</div>
                      <div className="tabular-mono text-sm font-semibold text-[var(--status-error)] mt-0.5">
                        {formatPct(analysis.tft.p10 * 100)}
                      </div>
                    </div>
                    <div className="bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-2.5">
                      <div className="text-[var(--text-muted)]">p50 Forecast</div>
                      <div className="tabular-mono text-sm font-semibold text-[var(--status-success)] mt-0.5">
                        {formatPct(analysis.tft.p50 * 100)}
                      </div>
                    </div>
                    <div className="bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-2.5">
                      <div className="text-[var(--text-muted)]">p90 Forecast</div>
                      <div className="tabular-mono text-sm font-semibold text-[var(--status-success)] mt-0.5">
                        {formatPct(analysis.tft.p90 * 100)}
                      </div>
                    </div>
                    <div className="bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-2.5">
                      <div className="text-[var(--text-muted)]">Upside Skew</div>
                      <div className="tabular-mono text-sm font-semibold mt-0.5">
                        {analysis.tft.upside_skew.toFixed(2)}x
                      </div>
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
                  {analysis.gates.map((g) => (
                    <div
                      key={g.key}
                      className="px-3 py-2.5 rounded-[4px] border border-[var(--border-subtle)] flex items-center justify-between gap-2 text-xs"
                    >
                      <div className="min-w-0">
                        <div className="font-medium text-[var(--text-primary)] truncate">
                          {g.label}
                        </div>
                        <div className="text-[var(--text-muted)] truncate">{g.rule}</div>
                      </div>
                      <div className="text-right shrink-0 tabular-mono">
                        <div className="font-medium">{g.value}</div>
                        <div
                          className={`font-semibold ${
                            g.passed
                              ? 'text-[var(--status-success)]'
                              : 'text-[var(--status-error)]'
                          }`}
                        >
                          {g.passed ? 'PASS' : 'FAIL'}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </section>

              {/* All 22 Daily Model Training Feature Graphs */}
              <section aria-labelledby="search-features-heading" className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 id="search-features-heading" className="text-sm font-semibold">
                      All 22 Model Training Features (Daily Historical Series)
                    </h3>
                    <p className="text-xs text-[var(--text-secondary)]">
                      Unstandardized daily factor series across 160 trading days. Click Expand on any feature to inspect and scroll.
                    </p>
                  </div>

                  <div
                    role="group"
                    aria-label="Filter daily feature families"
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
                  {filteredFeatures.map((feat) => (
                    <FeatureSparkCard key={feat.key} feature={feat} />
                  ))}
                </div>
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
