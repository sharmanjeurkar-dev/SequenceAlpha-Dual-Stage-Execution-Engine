import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { API_BASE } from '../hooks/useSequenceAlphaData';
import type { AccountMode, ActionLogsPayload } from '../types/telemetry';
import { cleanSymbol } from '../utils/format';

interface ActionLogsViewProps {
  accountMode: AccountMode;
  wsConnected: boolean;
  onSelectSymbol: (symbol: string) => void;
}

export const ActionLogsView: React.FC<ActionLogsViewProps> = ({
  accountMode,
  wsConnected,
  onSelectSymbol,
}) => {
  const [data, setData] = useState<ActionLogsPayload | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const [accountFilter, setAccountFilter] = useState<string>(
    accountMode === '1' ? '5Y' : accountMode === '2' ? '10Y' : 'ALL'
  );
  const [categoryFilter, setCategoryFilter] = useState<string>('ALL');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const fetchLogs = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${API_BASE}/api/action-logs`);
      if (!res.ok) throw new Error(`Action logs request failed (${res.status})`);
      const json: ActionLogsPayload = await res.json();
      setData(json);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to fetch action logs');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchLogs();
  }, [fetchLogs]);

  const filteredEvents = useMemo(() => {
    const list = data?.events || [];
    const q = searchQuery.trim().toUpperCase();
    return list.filter((ev) => {
      if (accountFilter !== 'ALL' && ev.account !== accountFilter) return false;
      if (categoryFilter !== 'ALL' && ev.category !== categoryFilter) return false;
      if (q) {
        const hay = `${ev.symbol} ${ev.summary} ${ev.detail} ${ev.category}`.toUpperCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [accountFilter, categoryFilter, data?.events, searchQuery]);

  const diag = data?.diagnostics;
  const macro = diag?.macro_regime;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--text-primary)]">
            Action Logs &amp; System Diagnostics
          </h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Chronological log of all executed fills, exits, quarantine gates, broker auth checks, and macro regime telemetry.
          </p>
        </div>
        <button type="button" onClick={() => void fetchLogs()} className="btn-secondary btn-compact">
          Refresh Logs
        </button>
      </div>

      {/* System Diagnostics & Macro Regime (Kept here instead of cluttering the top bar) */}
      {diag && (
        <section
          aria-labelledby="diagnostics-heading"
          className="grid grid-cols-1 md:grid-cols-3 gap-4"
        >
          {/* 1. Broker & Stream Connectivity */}
          <div className="surface-card p-4 space-y-2.5 text-xs">
            <h2 id="diagnostics-heading" className="text-sm font-semibold">
              Broker &amp; Stream Health
            </h2>
            <div className="space-y-1.5 text-[var(--text-secondary)]">
              <div className="flex justify-between gap-2">
                <span>WebSocket Stream</span>
                <span
                  className={`tabular-mono font-semibold ${
                    wsConnected
                      ? 'text-[var(--status-success)]'
                      : 'text-[var(--status-warning)]'
                  }`}
                >
                  {wsConnected ? 'CONNECTED' : 'POLLING / RECONNECTING'}
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span>NSE Session</span>
                <span className="tabular-mono font-medium text-[var(--text-primary)]">
                  {diag.market_session}
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span>Fyers Token Status</span>
                <span
                  className={`tabular-mono font-semibold ${
                    diag.fyers_token.healthy
                      ? 'text-[var(--status-success)]'
                      : 'text-[var(--status-error)]'
                  }`}
                >
                  {diag.fyers_token.present
                    ? `${diag.fyers_token.healthy ? 'VALID' : 'STALE'} (${diag.fyers_token.age_hours}h old)`
                    : 'MISSING'}
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span>Token Refreshed</span>
                <span className="tabular-mono text-[var(--text-primary)]">
                  {diag.fyers_token.last_refreshed}
                </span>
              </div>
            </div>
          </div>

          {/* 2. Data & State Sync */}
          <div className="surface-card p-4 space-y-2.5 text-xs">
            <h2 className="text-sm font-semibold">Data &amp; State Sync</h2>
            <div className="space-y-1.5 text-[var(--text-secondary)]">
              <div className="flex justify-between gap-2">
                <span>5Y Account Synced</span>
                <span className="tabular-mono text-[var(--text-primary)]">
                  {String(diag.state_sync.account_1_5y_updated).slice(0, 19).replace('T', ' ')}
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span>10Y Account Synced</span>
                <span className="tabular-mono text-[var(--text-primary)]">
                  {String(diag.state_sync.account_2_10y_updated).slice(0, 19).replace('T', ' ')}
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span>Daily Parquets Indexed</span>
                <span className="tabular-mono font-medium text-[var(--text-primary)]">
                  {diag.state_sync.daily_parquets_indexed} symbols
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span>5m Intraday Parquets</span>
                <span className="tabular-mono font-medium text-[var(--text-primary)]">
                  {diag.state_sync.intraday_5m_parquets_available} symbols
                </span>
              </div>
            </div>
          </div>

          {/* 3. Domestic & Global Macro Regime */}
          <div className="surface-card p-4 space-y-2.5 text-xs">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold">Macro Regime Gate</h2>
              {macro && (
                <span
                  className={`tabular-mono font-semibold px-2 py-0.5 rounded-[4px] border ${
                    macro.is_bear_regime
                      ? 'bg-[var(--tint-warning)] text-[var(--status-warning)] border-[#E6CEA8]'
                      : 'bg-[var(--tint-success)] text-[var(--status-success)] border-[#B8DEC6]'
                  }`}
                >
                  {macro.regime_status}
                </span>
              )}
            </div>
            {macro && (
              <div className="space-y-1.5 text-[var(--text-secondary)]">
                <div className="flex justify-between gap-2">
                  <span>Deployment Policy</span>
                  <span className="tabular-mono font-medium text-[var(--text-primary)]">
                    {macro.target_cohort_size} slots/day · {macro.cash_buffer_pct}% cash buffer
                  </span>
                </div>
                <div className="flex justify-between gap-2">
                  <span>Nifty 50 (vs 200D SMA)</span>
                  <span className="tabular-mono text-[var(--text-primary)]">
                    {macro.nifty?.close ? macro.nifty.close.toFixed(0) : 'N/A'} /{' '}
                    {macro.nifty?.sma_200 ? macro.nifty.sma_200.toFixed(0) : 'N/A'} ({macro.nifty?.status})
                  </span>
                </div>
                <div className="flex justify-between gap-2">
                  <span>NASDAQ 100 (vs 200D SMA)</span>
                  <span className="tabular-mono text-[var(--text-primary)]">
                    {macro.nasdaq?.close ? macro.nasdaq.close.toFixed(0) : 'N/A'} /{' '}
                    {macro.nasdaq?.sma_200 ? macro.nasdaq.sma_200.toFixed(0) : 'N/A'} ({macro.nasdaq?.status})
                  </span>
                </div>
                <div className="text-[var(--text-muted)] pt-0.5">{macro.summary}</div>
              </div>
            )}
          </div>
        </section>
      )}

      {/* Filter Bar */}
      <div className="surface-card p-4 flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-wrap items-end gap-4">
          <div className="space-y-1">
            <label
              htmlFor="log-account-select"
              className="block text-xs font-medium text-[var(--text-secondary)]"
            >
              Source / Account
            </label>
            <select
              id="log-account-select"
              value={accountFilter}
              onChange={(e) => setAccountFilter(e.target.value)}
              className="h-8 px-2.5 rounded-[4px] border border-[var(--border-control)] bg-[var(--bg-surface)] text-xs"
            >
              <option value="ALL">All Sources</option>
              <option value="5Y">5Y Account</option>
              <option value="10Y">10Y Account</option>
              <option value="SYS">System &amp; Stream</option>
            </select>
          </div>

          <div className="space-y-1">
            <label
              htmlFor="log-category-select"
              className="block text-xs font-medium text-[var(--text-secondary)]"
            >
              Action Category
            </label>
            <select
              id="log-category-select"
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
              className="h-8 px-2.5 rounded-[4px] border border-[var(--border-control)] bg-[var(--bg-surface)] text-xs"
            >
              <option value="ALL">All Categories</option>
              <option value="FILL">Order Fills</option>
              <option value="EXIT">Trade Exits</option>
              <option value="GATE">Quarantine &amp; Gates</option>
              <option value="SYSTEM">Auth &amp; System</option>
              <option value="STREAM">Data Stream</option>
            </select>
          </div>

          <div className="space-y-1">
            <label
              htmlFor="log-search-input"
              className="block text-xs font-medium text-[var(--text-secondary)]"
            >
              Search Event Text
            </label>
            <input
              id="log-search-input"
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Symbol or action..."
              className="h-8 px-2.5 rounded-[4px] border border-[var(--border-control)] bg-[var(--bg-surface)] text-xs tabular-mono"
            />
          </div>
        </div>

        <div className="text-xs text-[var(--text-muted)] tabular-mono">
          Showing {filteredEvents.length} events
        </div>
      </div>

      {/* Events List */}
      <div className="surface-card overflow-hidden">
        {loading && !data ? (
          <div role="status" className="p-6 text-sm text-[var(--text-secondary)]">
            Loading action log history...
          </div>
        ) : error ? (
          <div role="alert" className="p-6 text-sm text-[var(--status-error)]">
            {error}
          </div>
        ) : filteredEvents.length === 0 ? (
          <div className="p-6 text-sm text-[var(--text-secondary)]">
            No action log events match your current filters.
          </div>
        ) : (
          <div className="divide-y divide-[var(--border-subtle)]">
            {filteredEvents.map((ev) => {
              const isExpanded = expandedId === ev.id;
              return (
                <div key={ev.id} className="px-4 py-3 text-xs hover:bg-[var(--bg-surface-muted)] transition-colors">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2.5 min-w-0">
                      <span
                        title="Execution date and time"
                        className="tabular-mono px-2 py-0.5 rounded-[3px] bg-[var(--bg-canvas)] border border-[var(--border-subtle)] text-[var(--text-primary)] font-medium shrink-0"
                      >
                        {String(ev.timestamp).slice(0, 19).replace('T', ' ')}
                      </span>
                      <span className="tabular-mono px-1.5 py-0.5 rounded-[3px] bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] font-semibold text-[var(--text-primary)]">
                        {ev.account}
                      </span>
                      <span
                        className={`tabular-mono px-1.5 py-0.5 rounded-[3px] border font-semibold ${
                          ev.category === 'FILL'
                            ? 'bg-[var(--tint-success)] text-[var(--status-success)] border-[#B8DEC6]'
                            : ev.category === 'EXIT'
                            ? 'bg-[var(--tint-signal)] text-[var(--accent-signal-text)] border-[#EBC5B8]'
                            : ev.category === 'GATE'
                            ? 'bg-[var(--tint-warning)] text-[var(--status-warning)] border-[#E6CEA8]'
                            : 'bg-[var(--bg-surface)] text-[var(--text-secondary)] border-[var(--border-subtle)]'
                        }`}
                      >
                        {ev.category}
                      </span>
                      {ev.symbol && (
                        <button
                          type="button"
                          onClick={() => onSelectSymbol(ev.symbol)}
                          className="tabular-mono font-semibold text-[var(--text-primary)] hover:underline"
                        >
                          {cleanSymbol(ev.symbol)}
                        </button>
                      )}
                      <span className="font-medium text-[var(--text-primary)]">
                        {ev.summary}
                      </span>
                    </div>

                    <button
                      type="button"
                      aria-expanded={isExpanded}
                      onClick={() => setExpandedId(isExpanded ? null : ev.id)}
                      className="text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] underline underline-offset-2 shrink-0"
                    >
                      {isExpanded ? 'Hide Payload' : 'Inspect'}
                    </button>
                  </div>

                  {ev.detail && (
                    <div className="mt-1 text-[var(--text-secondary)]">{ev.detail}</div>
                  )}

                  {isExpanded && (
                    <pre className="mt-2 p-3 rounded-[4px] bg-[var(--bg-canvas)] border border-[var(--border-subtle)] tabular-mono text-xs overflow-x-auto text-[var(--text-primary)]">
                      {JSON.stringify(ev.payload, null, 2)}
                    </pre>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
