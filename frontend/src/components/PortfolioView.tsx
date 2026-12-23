import React, { useEffect, useMemo, useState } from 'react';
import { API_BASE } from '../hooks/useSequenceAlphaData';
import type {
  AccountBundle,
  AccountMode,
  CandidateFunnelRow,
  PaperDualDailyRow,
  PortfolioSlot,
  PriceBar,
} from '../types/telemetry';
import { cleanSymbol, formatInr, formatPct, formatSignedInr } from '../utils/format';
import { PriceLineChart } from './PriceLineChart';

interface PortfolioViewProps {
  accountMode: AccountMode;
  account1: AccountBundle | null;
  account2: AccountBundle | null;
  paperDualDaily: PaperDualDailyRow[];
  onSelectSymbol: (symbol: string) => void;
}

export const PortfolioView: React.FC<PortfolioViewProps> = ({
  accountMode,
  account1,
  account2,
  paperDualDaily,
  onSelectSymbol,
}) => {
  const activeAccId = accountMode === '2' ? 2 : 1;
  const activeBundle = activeAccId === 2 ? account2 : account1;

  const [funnel, setFunnel] = useState<CandidateFunnelRow[]>([]);
  const [funnelLoading, setFunnelLoading] = useState<boolean>(true);

  useEffect(() => {
    let cancelled = false;
    setFunnelLoading(true);
    fetch(`${API_BASE}/api/candidates-funnel?account=${activeAccId}`)
      .then((r) => (r.ok ? r.json() : []))
      .then((rows) => {
        if (!cancelled && Array.isArray(rows)) {
          setFunnel(rows);
        }
      })
      .catch(() => {
        if (!cancelled) setFunnel([]);
      })
      .finally(() => {
        if (!cancelled) setFunnelLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeAccId]);

  const metrics = useMemo(() => {
    const computeFor = (bundle: AccountBundle | null) => {
      if (!bundle) {
        return {
          pv: 0,
          cash: 0,
          deployed: 0,
          cashPct: 0,
          deployedPct: 0,
          dayPnl: 0,
          dayPnlPct: 0,
          unrealizedPnl: 0,
          unrealizedPct: 0,
          realizedPnl: 0,
          occupied: 0,
          totalSlots: 15,
          netRetPct: 0,
        };
      }
      const slots = bundle.slots || [];
      const active = slots.filter((s) => Boolean(s.symbol));
      let costBasis = 0;
      let marketVal = 0;
      let computedSlotDayPnl = 0;
      active.forEach((s) => {
        const ep = s.entry_price || 0;
        const lp = s.ltp || ep;
        costBasis += ep * s.current_shares;
        marketVal += lp * s.current_shares;
        if (typeof s.day_pnl === 'number') {
          computedSlotDayPnl += s.day_pnl;
        } else if (s.day_change_pct) {
          const prevPx = lp / (1 + s.day_change_pct / 100);
          computedSlotDayPnl += (lp - prevPx) * s.current_shares;
        }
      });
      const cash = bundle.cash_balance || 0;
      const pv = bundle.portfolio_value || cash + marketVal;
      const dayPnl =
        typeof bundle.day_pnl === 'number' ? bundle.day_pnl : computedSlotDayPnl;
      const prevPv = pv - dayPnl;
      const dayPnlPct =
        typeof bundle.day_pnl_pct === 'number'
          ? bundle.day_pnl_pct
          : prevPv > 0
          ? (dayPnl / prevPv) * 100
          : 0;
      const unrealizedPnl = marketVal - costBasis;
      const unrealizedPct = costBasis > 0 ? (unrealizedPnl / costBasis) * 100 : 0;
      const realizedPnl = (bundle.trades || []).reduce(
        (acc, t) => acc + (Number(t.net_pnl) || 0),
        0
      );
      const cashPct = pv > 0 ? (cash / pv) * 100 : 0;
      const deployedPct = Math.max(0, 100 - cashPct);
      const netRetPct = ((pv - 1_000_000) / 1_000_000) * 100;

      return {
        pv,
        cash,
        deployed: marketVal,
        cashPct,
        deployedPct,
        dayPnl,
        dayPnlPct,
        unrealizedPnl,
        unrealizedPct,
        realizedPnl,
        occupied: active.length,
        totalSlots: slots.length || 15,
        netRetPct,
      };
    };

    return {
      m1: computeFor(account1),
      m2: computeFor(account2),
      active: computeFor(activeBundle),
    };
  }, [account1, account2, activeBundle]);

  // Forward live paper equity curve (strictly live paper sessions, zero backtest data)
  const forwardPaperBars: PriceBar[] = useMemo(() => {
    const summary = activeBundle?.daily_summary || [];
    if (summary.length >= 2) {
      return summary.map((row) => ({
        time: row.date,
        shortTime: row.date.slice(5),
        price: Number(row.portfolio_value || 1_000_000),
      }));
    }
    if (paperDualDaily.length >= 2) {
      return paperDualDaily.map((row) => ({
        time: row.date,
        shortTime: row.date.slice(5),
        price: Number(activeAccId === 2 ? row.acc2_pv : row.acc1_pv),
      }));
    }
    return [];
  }, [activeAccId, activeBundle?.daily_summary, paperDualDaily]);

  const activeHoldings: PortfolioSlot[] = useMemo(() => {
    return (activeBundle?.slots || []).filter((s) => Boolean(s.symbol));
  }, [activeBundle?.slots]);

  const pendingMcEntries = useMemo(() => {
    return activeBundle?.pending_mc_entries || [];
  }, [activeBundle?.pending_mc_entries]);

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--text-primary)]">
            {accountMode === 'compare'
              ? 'Dual-Account Forward Paper Comparison (5Y vs 10Y)'
              : activeBundle?.title || 'Portfolio Overview'}
          </h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            {accountMode === 'compare'
              ? 'Live forward paper balances, cash buffers, and holdings across Account 1 (5Y) and Account 2 (10Y).'
              : `${activeBundle?.model_name || ''} · ${activeBundle?.gating_name || ''}`}
          </p>
        </div>
        <div className="tabular-mono text-xs text-[var(--text-muted)]">
          Last state update: {activeBundle?.portfolio?.last_updated?.slice(0, 19).replace('T', ' ') || 'N/A'}
        </div>
      </div>

      {/* Compare Mode Side-by-Side Summary */}
      {accountMode === 'compare' ? (
        <section aria-label="Account comparison" className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {[
            { label: 'Account 1 · 5Y Champion', m: metrics.m1, bundle: account1 },
            { label: 'Account 2 · 10Y National', m: metrics.m2, bundle: account2 },
          ].map(({ label, m, bundle }) => (
            <div key={label} className="surface-card p-5 space-y-4">
              <div className="flex items-baseline justify-between gap-2 border-b border-[var(--border-subtle)] pb-3">
                <h2 className="text-base font-semibold">{label}</h2>
                <span
                  className={`tabular-mono text-sm font-semibold ${
                    m.netRetPct >= 0 ? 'text-[var(--status-success)]' : 'text-[var(--status-error)]'
                  }`}
                >
                  {formatPct(m.netRetPct)} vs ₹10.00L base
                </span>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 text-xs">
                <div>
                  <div className="text-[var(--text-muted)]">Portfolio Value</div>
                  <div className="tabular-mono text-sm font-semibold mt-0.5">
                    {formatInr(m.pv)}
                  </div>
                </div>
                <div>
                  <div className="text-[var(--text-muted)]">Day P&amp;L</div>
                  <div
                    className={`tabular-mono text-sm font-semibold mt-0.5 ${
                      m.dayPnl >= 0
                        ? 'text-[var(--status-success)]'
                        : 'text-[var(--status-error)]'
                    }`}
                  >
                    {formatSignedInr(m.dayPnl)} ({formatPct(m.dayPnlPct)})
                  </div>
                </div>
                <div>
                  <div className="text-[var(--text-muted)]">Liquid Cash ({m.cashPct.toFixed(1)}%)</div>
                  <div className="tabular-mono text-sm font-semibold mt-0.5">
                    {formatInr(m.cash)}
                  </div>
                </div>
                <div>
                  <div className="text-[var(--text-muted)]">Open Unrealized</div>
                  <div
                    className={`tabular-mono text-sm font-semibold mt-0.5 ${
                      m.unrealizedPnl >= 0
                        ? 'text-[var(--status-success)]'
                        : 'text-[var(--status-error)]'
                    }`}
                  >
                    {formatSignedInr(m.unrealizedPnl)}
                  </div>
                </div>
                <div>
                  <div className="text-[var(--text-muted)]">Occupied Slots</div>
                  <div className="tabular-mono text-sm font-semibold mt-0.5">
                    {m.occupied} / {m.totalSlots}
                  </div>
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="flex justify-between text-xs text-[var(--text-secondary)]">
                  <span>Deployed {m.deployedPct.toFixed(1)}%</span>
                  <span>Cash Reserve {m.cashPct.toFixed(1)}%</span>
                </div>
                <div className="h-2 w-full bg-[var(--bg-surface-muted)] rounded-[2px] overflow-hidden">
                  <div
                    style={{ width: `${Math.min(100, Math.max(0, m.deployedPct))}%` }}
                    className="h-full bg-[var(--accent-primary)]"
                  />
                </div>
              </div>

              <div className="pt-2 border-t border-[var(--border-subtle)] space-y-1.5">
                <div className="text-xs font-medium text-[var(--text-secondary)]">
                  Active Holdings ({m.occupied})
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {(bundle?.slots || [])
                    .filter((s) => Boolean(s.symbol))
                    .map((s) => (
                      <button
                        key={s.slot_id}
                        type="button"
                        onClick={() => s.symbol && onSelectSymbol(s.symbol)}
                        className="btn-secondary btn-compact tabular-mono"
                      >
                        {cleanSymbol(s.symbol).split('-')[0]}{' '}
                        <span
                          className={
                            s.pnl_pct >= 0
                              ? 'text-[var(--status-success)]'
                              : 'text-[var(--status-error)]'
                          }
                        >
                          {formatPct(s.pnl_pct)}
                        </span>
                      </button>
                    ))}
                </div>
              </div>
            </div>
          ))}
        </section>
      ) : (
        /* Single Account Primary Metrics & Allocation Strip */
        <section aria-label="Portfolio performance summary" className="surface-card p-5 space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-4">
            <div>
              <div className="text-xs text-[var(--text-muted)]">Portfolio Value</div>
              <div className="tabular-mono text-xl font-semibold text-[var(--text-primary)] mt-0.5">
                {formatInr(metrics.active.pv)}
              </div>
              <div
                className={`tabular-mono text-xs font-medium ${
                  metrics.active.netRetPct >= 0
                    ? 'text-[var(--status-success)]'
                    : 'text-[var(--status-error)]'
                }`}
              >
                {formatPct(metrics.active.netRetPct)} net forward return
              </div>
            </div>

            <div>
              <div className="text-xs text-[var(--text-muted)]">Day P&amp;L</div>
              <div
                className={`tabular-mono text-xl font-semibold mt-0.5 ${
                  metrics.active.dayPnl >= 0
                    ? 'text-[var(--status-success)]'
                    : 'text-[var(--status-error)]'
                }`}
              >
                {formatSignedInr(metrics.active.dayPnl)}
              </div>
              <div
                className={`tabular-mono text-xs font-medium ${
                  metrics.active.dayPnlPct >= 0
                    ? 'text-[var(--status-success)]'
                    : 'text-[var(--status-error)]'
                }`}
              >
                {formatPct(metrics.active.dayPnlPct)} vs prior close
              </div>
            </div>

            <div>
              <div className="text-xs text-[var(--text-muted)]">Open Unrealized P&amp;L</div>
              <div
                className={`tabular-mono text-xl font-semibold mt-0.5 ${
                  metrics.active.unrealizedPnl >= 0
                    ? 'text-[var(--status-success)]'
                    : 'text-[var(--status-error)]'
                }`}
              >
                {formatSignedInr(metrics.active.unrealizedPnl)}
              </div>
              <div className="tabular-mono text-xs text-[var(--text-secondary)]">
                {formatPct(metrics.active.unrealizedPct)} on deployed capital
              </div>
            </div>

            <div>
              <div className="text-xs text-[var(--text-muted)]">Closed Realized P&amp;L</div>
              <div
                className={`tabular-mono text-xl font-semibold mt-0.5 ${
                  metrics.active.realizedPnl >= 0
                    ? 'text-[var(--status-success)]'
                    : 'text-[var(--status-error)]'
                }`}
              >
                {formatSignedInr(metrics.active.realizedPnl)}
              </div>
              <div className="tabular-mono text-xs text-[var(--text-secondary)]">
                {(activeBundle?.trades || []).length} closed paper trades
              </div>
            </div>

            <div>
              <div className="text-xs text-[var(--text-muted)]">Liquid Cash Balance</div>
              <div className="tabular-mono text-xl font-semibold text-[var(--text-primary)] mt-0.5">
                {formatInr(metrics.active.cash)}
              </div>
              <div className="tabular-mono text-xs text-[var(--text-secondary)]">
                {metrics.active.cashPct.toFixed(1)}% cash · {metrics.active.deployedPct.toFixed(1)}% deployed
              </div>
            </div>

            <div>
              <div className="text-xs text-[var(--text-muted)]">Tranche Utilization</div>
              <div className="tabular-mono text-xl font-semibold text-[var(--text-primary)] mt-0.5">
                {metrics.active.occupied} / {metrics.active.totalSlots}
              </div>
              <div className="tabular-mono text-xs text-[var(--text-secondary)]">
                {Object.keys(activeBundle?.quarantine || {}).length} in quarantine
              </div>
            </div>
          </div>

          {/* Cash vs Deployed Horizontal Allocation Bar */}
          <div className="pt-3 border-t border-[var(--border-subtle)] space-y-1.5">
            <div className="flex flex-wrap items-center justify-between text-xs text-[var(--text-secondary)]">
              <span>
                Deployed Equity: <strong className="tabular-mono text-[var(--text-primary)]">{formatInr(metrics.active.deployed)}</strong> ({metrics.active.deployedPct.toFixed(1)}%)
              </span>
              <span className="flex flex-wrap items-center gap-2">
                <span>
                  Cash Reserve: <strong className="tabular-mono text-[var(--text-primary)]">{formatInr(metrics.active.cash)}</strong> ({metrics.active.cashPct.toFixed(1)}%)
                </span>
                {(activeBundle as any)?.last_live_data_ts && (
                  <span className="inline-flex items-center tabular-mono text-[11px] px-1.5 py-0.5 rounded-[4px] bg-[var(--tint-success)] text-[var(--status-success)] border border-[#B8DEC6]">
                    Live Data: {String((activeBundle as any).last_live_data_ts).slice(11, 19)} IST
                  </span>
                )}
                <button
                  type="button"
                  onClick={async () => {
                    const nextVal = !Boolean((activeBundle as any)?.include_smallcaps);
                    try {
                      await fetch('http://localhost:8765/api/settings/universe', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ include_smallcaps: nextVal }),
                      });
                    } catch {
                      // ignore network error
                    }
                  }}
                  className={`inline-flex items-center gap-1.5 text-[11px] px-2 py-0.5 rounded-[4px] border font-medium transition-colors ${
                    (activeBundle as any)?.include_smallcaps
                      ? 'bg-[var(--tint-success)] text-[var(--status-success)] border-[#B8DEC6]'
                      : 'bg-[var(--bg-surface-muted)] text-[var(--text-secondary)] border-[var(--border-control)]'
                  }`}
                  title="Toggle Small Caps (ON = Full 691 Universe, OFF = Nifty LargeMidcap 250 only)"
                >
                  <span>Small Caps: {(activeBundle as any)?.include_smallcaps ? 'ON (Full 691)' : 'OFF (Large+Mid 250)'}</span>
                </button>
              </span>
            </div>
            <div className="h-2 w-full bg-[var(--bg-surface-muted)] rounded-[2px] overflow-hidden">
              <div
                style={{ width: `${Math.min(100, Math.max(0, metrics.active.deployedPct))}%` }}
                className="h-full bg-[var(--accent-primary)] transition-all duration-300"
              />
            </div>
          </div>
        </section>
      )}

      {/* Capital Sufficiency Alerts (Collapsible) */}
      {accountMode !== 'compare' && Array.isArray((activeBundle as any)?.capital_alerts) && (activeBundle as any).capital_alerts.length > 0 && (
        <details className="surface-card p-3.5 border-l-4 border-[var(--status-warning)] group">
          <summary className="flex items-center justify-between gap-2 cursor-pointer select-none list-none">
            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold uppercase tracking-wide text-[var(--text-primary)]">
                Capital Sufficiency Alerts ({(activeBundle as any).capital_alerts.length})
              </span>
              <span className="tabular-mono text-[11px] text-[var(--text-secondary)]">
                Latest: {cleanSymbol((activeBundle as any).capital_alerts[(activeBundle as any).capital_alerts.length - 1]?.symbol || '')}
              </span>
            </div>
            <span className="text-[11px] font-medium text-[var(--text-secondary)] group-open:hidden">
              Expand ▾
            </span>
            <span className="text-[11px] font-medium text-[var(--text-secondary)] hidden group-open:inline">
              Collapse ▴
            </span>
          </summary>
          <div className="mt-2.5 space-y-1.5">
            {(activeBundle as any).capital_alerts.slice(-5).reverse().map((al: any, idx: number) => {
              const isFull = al.status === 'INSUFFICIENT_CAPITAL';
              return (
                <div
                  key={`${al.symbol}-${al.timestamp}-${idx}`}
                  className={`flex flex-wrap items-center justify-between gap-2 text-xs px-3 py-2 rounded-[4px] border ${
                    isFull
                      ? 'bg-[#FDF2F2] text-[#9B1C1C] border-[#F8B4B4]'
                      : 'bg-[var(--tint-warning)] text-[var(--status-warning)] border-[#E6CEA8]'
                  }`}
                >
                  <span className="font-medium">
                    {al.status === 'BEAR_RESERVE_ACTIVE'
                      ? 'Bear Regime (50% Cash Reserve)'
                      : isFull
                      ? 'Insufficient Capital'
                      : `Partially Insufficient Capital (${al.affordable_shares}/${al.target_shares} shares)`}{' '}
                    — {cleanSymbol(al.symbol)}
                  </span>
                  <span className="tabular-mono text-[11px] opacity-90">
                    {al.reason} · {String(al.timestamp || '').slice(11, 19)}
                  </span>
                </div>
              );
            })}
          </div>
        </details>
      )}

      {/* Pending Morning MC Entry Queue (Shortlisted at 14:50, Not Yet Bought) */}
      {accountMode !== 'compare' && pendingMcEntries.length > 0 && (
        <section aria-labelledby="pending-mc-heading" className="surface-card overflow-hidden">
          <div className="px-5 py-3.5 border-b border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 id="pending-mc-heading" className="text-sm font-semibold text-[var(--text-primary)]">
                Pending Morning MC Entry Queue ({pendingMcEntries.length})
              </h2>
              <p className="text-xs text-[var(--text-secondary)]">
                Shortlisted at EOD and queued for 09:15 to 10:45 IST Stage-1 Monte Carlo entry. Positions open and P&amp;L starts strictly from the morning MC fill price.
              </p>
            </div>
            <span className="tabular-mono text-xs px-2 py-0.5 rounded-[4px] bg-[var(--tint-warning)] text-[var(--status-warning)] border border-[#E6CEA8] font-medium">
              Awaiting Morning Fill
            </span>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-[var(--border-subtle)] bg-[var(--bg-surface-muted)] text-[var(--text-secondary)]">
                  <th className="py-2 px-4 font-medium">Symbol</th>
                  <th className="py-2 px-3 font-medium">Shortlisted</th>
                  <th className="py-2 px-3 font-medium text-right">Ref Price</th>
                  <th className="py-2 px-3 font-medium text-right">Budget</th>
                  <th className="py-2 px-3 font-medium text-right">Live P_wait</th>
                  <th className="py-2 px-3 font-medium text-right">Streak</th>
                  <th className="py-2 px-4 font-medium">MC Signal</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {pendingMcEntries.map((p) => (
                  <tr key={p.symbol} className="hover:bg-[var(--bg-surface-muted)] transition-colors">
                    <td className="py-2.5 px-4">
                      <button
                        type="button"
                        onClick={() => onSelectSymbol(p.symbol)}
                        className="font-semibold text-[var(--text-primary)] hover:underline"
                      >
                        {cleanSymbol(p.symbol)}
                      </button>
                    </td>
                    <td className="py-2.5 px-3 tabular-mono text-[var(--text-secondary)]">
                      {p.shortlisted_date}
                    </td>
                    <td className="py-2.5 px-3 text-right tabular-mono">
                      {formatInr(p.shortlist_price)}
                    </td>
                    <td className="py-2.5 px-3 text-right tabular-mono">
                      {formatInr(p.allocated_cash, 0)}
                    </td>
                    <td className="py-2.5 px-3 text-right tabular-mono">
                      {p.last_p_wait !== null ? (
                        <span>
                          {formatInr(p.last_p_wait)}
                          {(p as any).last_p_wait_ts ? (
                            <span className="ml-1 text-[10px] text-[var(--text-secondary)]">
                              ({String((p as any).last_p_wait_ts).slice(11, 16)})
                            </span>
                          ) : null}
                        </span>
                      ) : (
                        'Pending 09:15'
                      )}
                    </td>
                    <td className="py-2.5 px-3 text-right tabular-mono">
                      {p.streak}/2
                    </td>
                    <td className="py-2.5 px-4 tabular-mono text-[var(--text-secondary)]">
                      {p.last_signal}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Main Split: Active Holdings Table (7 cols) + Forward Paper Equity Curve (5 cols) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        {/* Holdings Table */}
        <section aria-labelledby="holdings-heading" className="lg:col-span-7 min-w-0 surface-card overflow-hidden">
          <div className="px-5 py-4 border-b border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 id="holdings-heading" className="text-base font-semibold">
                Active Portfolio Holdings ({activeHoldings.length})
              </h2>
              <p className="text-xs text-[var(--text-secondary)]">
                Click any stock row to inspect its live price chart, 10,000-path Monte Carlo, and 22 model features.
              </p>
            </div>
          </div>

          {activeHoldings.length === 0 ? (
            <div className="p-6 text-sm text-[var(--text-secondary)]">
              No active holdings currently open in this account.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="border-b border-[var(--border-subtle)] bg-[var(--bg-surface-muted)] text-[var(--text-secondary)]">
                    <th className="py-2.5 px-4 font-medium">Stock</th>
                    <th className="py-2.5 px-3 font-medium text-right">Qty</th>
                    <th className="py-2.5 px-3 font-medium text-right">Avg Entry</th>
                    <th className="py-2.5 px-3 font-medium text-right">LTP</th>
                    <th className="py-2.5 px-3 font-medium text-right">Day P&amp;L</th>
                    <th className="py-2.5 px-3 font-medium text-right">Stop / T1</th>
                    <th className="py-2.5 px-3 font-medium text-right">Bar</th>
                    <th className="py-2.5 px-4 font-medium text-right">Total P&amp;L</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {activeHoldings.map((slot) => {
                    const sym = slot.symbol || '';
                    const ep = slot.entry_price || 0;
                    const lp = slot.ltp || ep;
                    const pnlInr = (lp - ep) * slot.current_shares;
                    const slotDayPnl =
                      typeof slot.day_pnl === 'number'
                        ? slot.day_pnl
                        : slot.day_change_pct
                        ? (lp - lp / (1 + slot.day_change_pct / 100)) * slot.current_shares
                        : 0;
                    // Progress between -4.5% stop and +6.0% Target 1
                    const progressPct = Math.max(
                      0,
                      Math.min(100, ((slot.pnl_pct + 4.5) / 10.5) * 100)
                    );

                    return (
                      <tr
                        key={slot.slot_id}
                        className="hover:bg-[var(--bg-surface-muted)] transition-colors"
                      >
                        <td className="py-3 px-4">
                          <button
                            type="button"
                            onClick={() => onSelectSymbol(sym)}
                            className="text-left group"
                          >
                            <div className="font-semibold text-sm text-[var(--text-primary)] group-hover:underline">
                              {cleanSymbol(sym)}
                            </div>
                            <div className="tabular-mono text-xs text-[var(--text-muted)]">
                              Slot #{slot.slot_id} · {slot.entry_date}
                            </div>
                          </button>
                        </td>
                        <td className="py-3 px-3 text-right tabular-mono">
                          {slot.current_shares}
                          {slot.target_hit && (
                            <span className="block text-[var(--status-success)]">T1 50%</span>
                          )}
                        </td>
                        <td className="py-3 px-3 text-right tabular-mono">{formatInr(ep)}</td>
                        <td className="py-3 px-3 text-right tabular-mono font-medium">
                          {formatInr(lp)}
                        </td>
                        <td className="py-3 px-3 text-right tabular-mono">
                          <div
                            className={`font-medium ${
                              slotDayPnl >= 0
                                ? 'text-[var(--status-success)]'
                                : 'text-[var(--status-error)]'
                            }`}
                          >
                            {formatSignedInr(slotDayPnl)}
                          </div>
                          <div
                            className={
                              slot.day_change_pct >= 0
                                ? 'text-[var(--status-success)]'
                                : 'text-[var(--status-error)]'
                            }
                          >
                            {formatPct(slot.day_change_pct)}
                          </div>
                        </td>
                        <td className="py-3 px-3 text-right tabular-mono">
                          <div className="text-[var(--status-error)]">
                            {formatInr(slot.stop_price)}
                          </div>
                          <div className="w-20 ml-auto mt-1 h-1.5 bg-[var(--border-subtle)] rounded-[2px] overflow-hidden">
                            <div
                              style={{ width: `${progressPct}%` }}
                              className={`h-full ${
                                slot.pnl_pct >= 0
                                  ? 'bg-[var(--status-success)]'
                                  : 'bg-[var(--status-error)]'
                              }`}
                            />
                          </div>
                        </td>
                        <td className="py-3 px-3 text-right tabular-mono">
                          {slot.holding_bar}/{slot.expiry_bar || 5}
                        </td>
                        <td className="py-3 px-4 text-right tabular-mono">
                          <div
                            className={`font-semibold ${
                              pnlInr >= 0
                                ? 'text-[var(--status-success)]'
                                : 'text-[var(--status-error)]'
                            }`}
                          >
                            {formatSignedInr(pnlInr)}
                          </div>
                          <div
                            className={
                              slot.pnl_pct >= 0
                                ? 'text-[var(--status-success)]'
                                : 'text-[var(--status-error)]'
                            }
                          >
                            {formatPct(slot.pnl_pct)}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* Forward Live Paper Equity Chart (No Backtest Data) */}
        <section aria-label="Forward paper equity" className="lg:col-span-5 min-w-0 space-y-3">
          {forwardPaperBars.length >= 2 ? (
            <PriceLineChart
              symbol={`${activeAccId === 2 ? '10Y' : '5Y'} Forward Paper NAV`}
              bars={forwardPaperBars}
              isLiveFeed={false}
              compactHeight={255}
              expandedHeight={360}
              timeframeLabel="Forward Paper NAV (Live Sessions Only)"
            />
          ) : (
            <div className="surface-card p-5 text-xs text-[var(--text-secondary)]">
              Forward paper trading daily summary has fewer than 2 recorded sessions.
            </div>
          )}
        </section>
      </div>

      {/* Pre-Market / Today's TFT Candidates Filter Funnel */}
      <section aria-labelledby="funnel-heading" className="surface-card overflow-hidden">
        <div className="px-5 py-4 border-b border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 id="funnel-heading" className="text-base font-semibold">
              Ranked TFT Candidates &amp; Execution Filter Funnel
            </h2>
            <p className="text-xs text-[var(--text-secondary)]">
              Step-by-step qualification across p50 conviction, upside skew, hygiene liquidity, quarantine, and 5m Monte Carlo availability. Click any candidate to open its pre-entry MC &amp; feature view.
            </p>
          </div>
        </div>

        {funnelLoading ? (
          <div className="p-5 text-xs text-[var(--text-secondary)]">
            Loading candidate filter funnel...
          </div>
        ) : funnel.length === 0 ? (
          <div className="p-5 text-xs text-[var(--text-secondary)]">
            No live TFT inference candidates cached for this account.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-[var(--border-subtle)] bg-[var(--bg-surface-muted)] text-[var(--text-secondary)]">
                  <th className="py-2.5 px-4 font-medium">Rank</th>
                  <th className="py-2.5 px-3 font-medium">Symbol</th>
                  <th className="py-2.5 px-3 font-medium text-right">Close</th>
                  <th className="py-2.5 px-3 font-medium text-right">20D Turn</th>
                  <th className="py-2.5 px-3 font-medium text-right">TFT p50</th>
                  <th className="py-2.5 px-3 font-medium text-right">Skew</th>
                  <th className="py-2.5 px-3 font-medium">Hygiene</th>
                  <th className="py-2.5 px-3 font-medium">5m MC</th>
                  <th className="py-2.5 px-4 font-medium">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {funnel.slice(0, 15).map((row) => (
                  <tr
                    key={row.symbol}
                    className="hover:bg-[var(--bg-surface-muted)] transition-colors"
                  >
                    <td className="py-2.5 px-4 tabular-mono text-[var(--text-muted)]">
                      #{row.rank}
                    </td>
                    <td className="py-2.5 px-3">
                      <button
                        type="button"
                        onClick={() => onSelectSymbol(row.symbol)}
                        className="font-semibold text-[var(--text-primary)] hover:underline"
                      >
                        {cleanSymbol(row.symbol)}
                      </button>
                    </td>
                    <td className="py-2.5 px-3 text-right tabular-mono">
                      {row.close !== null ? formatInr(row.close) : 'N/A'}
                    </td>
                    <td className="py-2.5 px-3 text-right tabular-mono">
                      {row.turnover_20d_cr !== null ? `₹${row.turnover_20d_cr.toFixed(1)} Cr` : 'N/A'}
                    </td>
                    <td
                      className={`py-2.5 px-3 text-right tabular-mono font-medium ${
                        row.p50_passed
                          ? 'text-[var(--status-success)]'
                          : 'text-[var(--status-error)]'
                      }`}
                    >
                      {formatPct(row.p50 * 100)}
                    </td>
                    <td
                      className={`py-2.5 px-3 text-right tabular-mono ${
                        row.skew_passed
                          ? 'text-[var(--text-primary)]'
                          : 'text-[var(--status-error)]'
                      }`}
                    >
                      {row.upside_skew.toFixed(2)}x
                    </td>
                    <td className="py-2.5 px-3 tabular-mono">
                      <span
                        className={
                          row.hygiene_passed
                            ? 'text-[var(--status-success)]'
                            : 'text-[var(--status-error)]'
                        }
                      >
                        {row.hygiene_passed ? 'PASS' : 'FAIL'}
                      </span>
                    </td>
                    <td className="py-2.5 px-3 tabular-mono">
                      <span
                        className={
                          row.mc_available
                            ? 'text-[var(--text-primary)]'
                            : 'text-[var(--text-muted)]'
                        }
                      >
                        {row.mc_available ? 'Ready' : 'Absent'}
                      </span>
                    </td>
                    <td className="py-2.5 px-4">
                      <span
                        className={`inline-block px-2 py-0.5 rounded-[4px] text-xs font-medium border ${
                          row.status === 'HELD_IN_PORTFOLIO' || row.status === 'QUALIFIED_READY'
                            ? 'bg-[var(--tint-success)] text-[var(--status-success)] border-[#B8DEC6]'
                            : 'bg-[var(--bg-surface-muted)] text-[var(--text-secondary)] border-[var(--border-subtle)]'
                        }`}
                      >
                        {row.status.replace(/_/g, ' ')}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
};
