import React, { useEffect, useMemo, useState } from 'react';
import { API_BASE } from '../hooks/useSequenceAlphaData';
import type {
  AccountBundle,
  AccountMode,
  SymbolAnalysisPayload,
  UniverseSearchItem,
} from '../types/telemetry';
import { cleanSymbol, formatInr, formatPct } from '../utils/format';
import { PriceLineChart } from './PriceLineChart';

interface MultiChartViewProps {
  accountMode: AccountMode;
  account1: AccountBundle | null;
  account2: AccountBundle | null;
  onOpenStockDetail: (symbol: string) => void;
}

export const MultiChartView: React.FC<MultiChartViewProps> = ({
  accountMode,
  account1,
  account2,
  onOpenStockDetail,
}) => {
  const activeAccId = accountMode === '2' ? 2 : 1;
  const activeBundle = activeAccId === 2 ? account2 : account1;

  const heldSymbols = useMemo(() => {
    const slots = activeBundle?.slots || [];
    return slots.filter((s) => Boolean(s.symbol)).map((s) => s.symbol as string);
  }, [activeBundle?.slots]);

  const candidateSymbols = useMemo(() => {
    return (activeBundle?.tft_candidates || []).map((c) => c.symbol);
  }, [activeBundle?.tft_candidates]);

  const [gridCount, setGridCount] = useState<2 | 4 | 6>(4);
  const [resolution, setResolution] = useState<'intraday' | 'daily'>('intraday');
  const [selectedSymbols, setSelectedSymbols] = useState<string[]>([]);
  const [universeOptions, setUniverseOptions] = useState<UniverseSearchItem[]>([]);
  const [pickerValue, setPickerValue] = useState<string>('');
  const [expandedTileSym, setExpandedTileSym] = useState<string | null>(null);
  const [payloads, setPayloads] = useState<Record<string, SymbolAnalysisPayload>>({});
  const [loadingMap, setLoadingMap] = useState<Record<string, boolean>>({});

  // Seed default watched symbols from active holdings + top candidates
  useEffect(() => {
    const combined = Array.from(new Set([...heldSymbols, ...candidateSymbols]));
    if (combined.length > 0) {
      setSelectedSymbols((prev) => (prev.length > 0 ? prev : combined.slice(0, 6)));
    }
  }, [heldSymbols, candidateSymbols]);

  useEffect(() => {
    fetch(`${API_BASE}/api/universe-search?limit=50`)
      .then((r) => (r.ok ? r.json() : []))
      .then((items) => {
        if (Array.isArray(items)) setUniverseOptions(items);
      })
      .catch(() => {});
  }, []);

  const visibleSymbols = useMemo(
    () => selectedSymbols.slice(0, gridCount),
    [selectedSymbols, gridCount]
  );

  useEffect(() => {
    let cancelled = false;
    visibleSymbols.forEach((sym) => {
      const key = `${sym}:${activeAccId}`;
      if (payloads[key]) return;
      setLoadingMap((m) => ({ ...m, [key]: true }));
      fetch(
        `${API_BASE}/api/symbol-analysis?symbol=${encodeURIComponent(sym)}&account=${activeAccId}&mode=live`
      )
        .then((r) => (r.ok ? r.json() : null))
        .then((data: SymbolAnalysisPayload | null) => {
          if (!cancelled && data && data.found) {
            setPayloads((prev) => ({ ...prev, [key]: data }));
          }
        })
        .catch(() => {})
        .finally(() => {
          if (!cancelled) {
            setLoadingMap((m) => ({ ...m, [key]: false }));
          }
        });
    });
    return () => {
      cancelled = true;
    };
  }, [visibleSymbols, activeAccId, payloads]);

  const handleAddSymbol = () => {
    if (!pickerValue) return;
    setSelectedSymbols((prev) => {
      const without = prev.filter((s) => s !== pickerValue);
      return [pickerValue, ...without].slice(0, 6);
    });
    setPickerValue('');
  };

  const loadPreset = (preset: 'holdings' | 'candidates') => {
    const list =
      preset === 'holdings'
        ? heldSymbols
        : candidateSymbols;
    if (list.length > 0) {
      setSelectedSymbols(Array.from(new Set([...list, ...candidateSymbols])).slice(0, 6));
    }
  };

  return (
    <div className="space-y-5">
      {/* Header & Grid Controls */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--text-primary)]">
            Multi-Chart Workspace
          </h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Monitor multiple holdings and candidates simultaneously with strict gridlines, entry/exit markers, and expandable history.
          </p>
        </div>

        <div className="flex flex-wrap items-end gap-3">
          {/* Preset buttons */}
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={heldSymbols.length === 0}
              onClick={() => loadPreset('holdings')}
              className="btn-secondary btn-compact"
            >
              Load Holdings
            </button>
            <button
              type="button"
              disabled={candidateSymbols.length === 0}
              onClick={() => loadPreset('candidates')}
              className="btn-secondary btn-compact"
            >
              Load Top Candidates
            </button>
          </div>

          {/* Add symbol selector with visible label */}
          <div className="flex flex-col gap-1">
            <label htmlFor="multichart-symbol-picker" className="text-xs font-medium text-[var(--text-secondary)]">
              Add Symbol to Grid
            </label>
            <div className="flex items-center gap-1.5">
              <select
                id="multichart-symbol-picker"
                value={pickerValue}
                onChange={(e) => setPickerValue(e.target.value)}
                className="h-8 px-2.5 rounded-[4px] border border-[var(--border-control)] bg-[var(--bg-surface)] text-xs tabular-mono"
              >
                <option value="">Select NSE symbol...</option>
                {universeOptions.map((u) => (
                  <option key={u.symbol} value={u.symbol}>
                    {cleanSymbol(u.symbol)} (₹{u.close.toFixed(1)})
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={!pickerValue}
                onClick={handleAddSymbol}
                className="btn-primary btn-compact"
              >
                Add
              </button>
            </div>
          </div>

          {/* Resolution toggle */}
          <div className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--text-secondary)]">Series</span>
            <div
              role="group"
              aria-label="Multi-chart resolution"
              className="inline-flex bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-0.5"
            >
              <button
                type="button"
                aria-pressed={resolution === 'intraday'}
                onClick={() => setResolution('intraday')}
                className={`h-7 px-2.5 rounded-[3px] text-xs font-medium ${
                  resolution === 'intraday'
                    ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] border border-[var(--border-control)]'
                    : 'text-[var(--text-secondary)]'
                }`}
              >
                1H
              </button>
              <button
                type="button"
                aria-pressed={resolution === 'daily'}
                onClick={() => setResolution('daily')}
                className={`h-7 px-2.5 rounded-[3px] text-xs font-medium ${
                  resolution === 'daily'
                    ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] border border-[var(--border-control)]'
                    : 'text-[var(--text-secondary)]'
                }`}
              >
                1D
              </button>
            </div>
          </div>

          {/* Grid layout count */}
          <div className="flex flex-col gap-1">
            <span className="text-xs font-medium text-[var(--text-secondary)]">Grid Size</span>
            <div
              role="group"
              aria-label="Number of charts"
              className="inline-flex bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-0.5"
            >
              {([2, 4, 6] as const).map((cnt) => (
                <button
                  key={cnt}
                  type="button"
                  aria-pressed={gridCount === cnt}
                  onClick={() => setGridCount(cnt)}
                  className={`h-7 px-2.5 rounded-[3px] text-xs font-medium ${
                    gridCount === cnt
                      ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] border border-[var(--border-control)]'
                      : 'text-[var(--text-secondary)]'
                  }`}
                >
                  {cnt} Charts
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>

      {/* Charts Grid */}
      {visibleSymbols.length === 0 ? (
        <div className="surface-card p-6 text-sm text-[var(--text-secondary)]">
          No symbols selected for Multi-Chart display. Use Load Holdings or select a symbol above.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {visibleSymbols.map((sym) => {
            const key = `${sym}:${activeAccId}`;
            const data = payloads[key];
            const isLoading = Boolean(loadingMap[key]) && !data;
            const isExpanded = expandedTileSym === sym;
            const bars =
              resolution === 'intraday' &&
              data?.intraday_bars &&
              data.intraday_bars.length >= 2
                ? data.intraday_bars
                : data?.daily_bars || [];

            return (
              <div
                key={sym}
                className={`space-y-2 min-w-0 transition-all duration-200 ${
                  isExpanded ? 'md:col-span-2' : ''
                }`}
              >
                <div className="flex items-center justify-between px-1">
                  <div className="flex items-baseline gap-2">
                    <button
                      type="button"
                      onClick={() => onOpenStockDetail(sym)}
                      className="text-sm font-semibold text-[var(--text-primary)] hover:underline"
                    >
                      {cleanSymbol(sym)}
                    </button>
                    {data && (
                      <>
                        <span className="tabular-mono text-xs font-medium">
                          {formatInr(data.ltp ?? data.latest_close)}
                        </span>
                        <span
                          className={`tabular-mono text-xs ${
                            data.change_1d_pct >= 0
                              ? 'text-[var(--status-success)]'
                              : 'text-[var(--status-error)]'
                          }`}
                        >
                          {formatPct(data.change_1d_pct)}
                        </span>
                      </>
                    )}
                  </div>

                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onOpenStockDetail(sym)}
                      className="text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] underline underline-offset-2"
                    >
                      Features &amp; MC
                    </button>
                    {visibleSymbols.length > 1 && (
                      <button
                        type="button"
                        aria-label={`Remove ${cleanSymbol(sym)} from multi-chart`}
                        onClick={() =>
                          setSelectedSymbols((prev) => prev.filter((s) => s !== sym))
                        }
                        className="text-xs text-[var(--text-muted)] hover:text-[var(--status-error)]"
                      >
                        Remove
                      </button>
                    )}
                  </div>
                </div>

                {isLoading ? (
                  <div className="surface-card p-6 h-[240px] flex items-center justify-center text-xs text-[var(--text-secondary)]">
                    Loading {cleanSymbol(sym)} series...
                  </div>
                ) : data ? (
                  <PriceLineChart
                    symbol={sym}
                    bars={bars}
                    isLiveFeed={Boolean(data.is_live_feed && resolution === 'intraday')}
                    markers={data.markers || []}
                    compactHeight={205}
                    expandedHeight={350}
                    timeframeLabel={
                      resolution === 'intraday' &&
                      data.intraday_bars &&
                      data.intraday_bars.length >= 2
                        ? '1H Series'
                        : 'Daily EOD'
                    }
                    onExpandChange={(exp) => setExpandedTileSym(exp ? sym : null)}
                  />
                ) : (
                  <div className="surface-card p-6 text-xs text-[var(--text-secondary)]">
                    Price data unavailable for {cleanSymbol(sym)}.
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
