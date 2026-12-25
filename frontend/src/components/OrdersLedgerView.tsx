import React, { useMemo, useState } from 'react';
import type {
  AccountBundle,
  AccountMode,
  PaperOrder,
  PaperTrade,
} from '../types/telemetry';
import { cleanSymbol, formatInr, formatPct, formatSignedInr } from '../utils/format';

interface OrdersLedgerViewProps {
  accountMode: AccountMode;
  account1: AccountBundle | null;
  account2: AccountBundle | null;
  onSelectSymbol: (symbol: string) => void;
}

export const OrdersLedgerView: React.FC<OrdersLedgerViewProps> = ({
  accountMode,
  account1,
  account2,
  onSelectSymbol,
}) => {
  const [activeTab, setActiveTab] = useState<'trades' | 'orders'>('trades');
  const [symbolFilter, setSymbolFilter] = useState<string>('');
  const [outcomeFilter, setOutcomeFilter] = useState<'ALL' | 'WIN' | 'LOSS'>('ALL');

  const trades: PaperTrade[] = useMemo(() => {
    const t1 = account1?.trades || [];
    const t2 = account2?.trades || [];
    const raw =
      accountMode === 'compare'
        ? [...t1, ...t2]
        : accountMode === '2'
        ? t2
        : t1;
    const q = symbolFilter.trim().toUpperCase();
    return raw.filter((t) => {
      if (q && !String(t.symbol).toUpperCase().includes(q)) return false;
      if (outcomeFilter !== 'ALL' && String(t.outcome).toUpperCase() !== outcomeFilter) {
        return false;
      }
      return true;
    });
  }, [account1?.trades, account2?.trades, accountMode, outcomeFilter, symbolFilter]);

  const orders: PaperOrder[] = useMemo(() => {
    const o1 = account1?.orders || [];
    const o2 = account2?.orders || [];
    const raw =
      accountMode === 'compare'
        ? [...o1, ...o2]
        : accountMode === '2'
        ? o2
        : o1;
    const q = symbolFilter.trim().toUpperCase();
    return raw.filter((o) => !q || String(o.symbol).toUpperCase().includes(q));
  }, [account1?.orders, account2?.orders, accountMode, symbolFilter]);

  const attribution = useMemo(() => {
    let gross = 0;
    let charges = 0;
    let net = 0;
    let wins = 0;
    trades.forEach((t) => {
      gross += Number(t.gross_pnl) || 0;
      charges += Number(t.total_commission) || 0;
      net += Number(t.net_pnl) || 0;
      if (String(t.outcome).toUpperCase() === 'WIN' || Number(t.net_pnl) > 0) wins += 1;
    });
    const slippageTotal = orders.reduce((acc, o) => acc + (Number(o.slippage) || 0), 0);
    const winRate = trades.length > 0 ? (wins / trades.length) * 100 : 0;
    return { gross, charges, net, winRate, slippageTotal };
  }, [orders, trades]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--text-primary)]">
            Orders &amp; Closed Trade Ledger
          </h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Transparent FIFO trade attribution, NSE statutory charges, execution slippage, and exit reasons.
          </p>
        </div>

        <div
          role="group"
          aria-label="Ledger section"
          className="inline-flex bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-0.5"
        >
          <button
            type="button"
            aria-pressed={activeTab === 'trades'}
            onClick={() => setActiveTab('trades')}
            className={`h-8 px-3 rounded-[3px] text-xs font-medium ${
              activeTab === 'trades'
                ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] border border-[var(--border-control)]'
                : 'text-[var(--text-secondary)]'
            }`}
          >
            Closed Trades ({trades.length})
          </button>
          <button
            type="button"
            aria-pressed={activeTab === 'orders'}
            onClick={() => setActiveTab('orders')}
            className={`h-8 px-3 rounded-[3px] text-xs font-medium ${
              activeTab === 'orders'
                ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] border border-[var(--border-control)]'
                : 'text-[var(--text-secondary)]'
            }`}
          >
            Order Book ({orders.length})
          </button>
        </div>
      </div>

      {/* Cost & P&L Attribution Summary */}
      <section aria-label="Realized cost attribution" className="surface-card p-5 grid grid-cols-2 sm:grid-cols-5 gap-4">
        <div>
          <div className="text-xs text-[var(--text-muted)]">Gross Realized P&amp;L</div>
          <div
            className={`tabular-mono text-lg font-semibold mt-0.5 ${
              attribution.gross >= 0
                ? 'text-[var(--status-success)]'
                : 'text-[var(--status-error)]'
            }`}
          >
            {formatSignedInr(attribution.gross)}
          </div>
        </div>
        <div>
          <div className="text-xs text-[var(--text-muted)]">Statutory Charges</div>
          <div className="tabular-mono text-lg font-semibold text-[var(--text-primary)] mt-0.5">
            {formatInr(attribution.charges)}
          </div>
        </div>
        <div>
          <div className="text-xs text-[var(--text-muted)]">Execution Slippage</div>
          <div className="tabular-mono text-lg font-semibold text-[var(--text-primary)] mt-0.5">
            {formatInr(attribution.slippageTotal)}
          </div>
        </div>
        <div>
          <div className="text-xs text-[var(--text-muted)]">Net Realized P&amp;L</div>
          <div
            className={`tabular-mono text-lg font-semibold mt-0.5 ${
              attribution.net >= 0
                ? 'text-[var(--status-success)]'
                : 'text-[var(--status-error)]'
            }`}
          >
            {formatSignedInr(attribution.net)}
          </div>
        </div>
        <div>
          <div className="text-xs text-[var(--text-muted)]">Closed Win Rate</div>
          <div className="tabular-mono text-lg font-semibold text-[var(--text-primary)] mt-0.5">
            {attribution.winRate.toFixed(1)}%
          </div>
        </div>
      </section>

      {/* Filter Bar */}
      <div className="surface-card p-4 flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-wrap items-end gap-4">
          <div className="space-y-1">
            <label
              htmlFor="ledger-symbol-filter"
              className="block text-xs font-medium text-[var(--text-secondary)]"
            >
              Filter by Symbol
            </label>
            <input
              id="ledger-symbol-filter"
              type="search"
              value={symbolFilter}
              onChange={(e) => setSymbolFilter(e.target.value)}
              placeholder="e.g. FILATEX"
              className="h-8 px-2.5 rounded-[4px] border border-[var(--border-control)] bg-[var(--bg-surface)] text-xs tabular-mono"
            />
          </div>

          {activeTab === 'trades' && (
            <div className="space-y-1">
              <label
                htmlFor="ledger-outcome-filter"
                className="block text-xs font-medium text-[var(--text-secondary)]"
              >
                Outcome
              </label>
              <select
                id="ledger-outcome-filter"
                value={outcomeFilter}
                onChange={(e) => setOutcomeFilter(e.target.value as 'ALL' | 'WIN' | 'LOSS')}
                className="h-8 px-2.5 rounded-[4px] border border-[var(--border-control)] bg-[var(--bg-surface)] text-xs"
              >
                <option value="ALL">All Outcomes</option>
                <option value="WIN">Winners Only</option>
                <option value="LOSS">Losers Only</option>
              </select>
            </div>
          )}
        </div>

        {(symbolFilter || outcomeFilter !== 'ALL') && (
          <button
            type="button"
            onClick={() => {
              setSymbolFilter('');
              setOutcomeFilter('ALL');
            }}
            className="btn-secondary btn-compact"
          >
            Reset Filters
          </button>
        )}
      </div>

      {/* Table */}
      <div className="surface-card overflow-hidden">
        {activeTab === 'trades' ? (
          trades.length === 0 ? (
            <div className="p-6 text-sm text-[var(--text-secondary)]">
              No closed trades match the current filters.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="border-b border-[var(--border-subtle)] bg-[var(--bg-surface-muted)] text-[var(--text-secondary)]">
                    <th className="py-2.5 px-4 font-medium">Symbol</th>
                    <th className="py-2.5 px-3 font-medium">Entry / Exit</th>
                    <th className="py-2.5 px-3 font-medium text-right">Qty</th>
                    <th className="py-2.5 px-3 font-medium text-right">Entry Px</th>
                    <th className="py-2.5 px-3 font-medium text-right">Exit Px</th>
                    <th className="py-2.5 px-3 font-medium text-right">Gross P&amp;L</th>
                    <th className="py-2.5 px-3 font-medium text-right">Charges</th>
                    <th className="py-2.5 px-3 font-medium text-right">Net P&amp;L</th>
                    <th className="py-2.5 px-4 font-medium">Exit Reason</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {trades.map((t, idx) => {
                    const net = Number(t.net_pnl) || 0;
                    const ret = Number(t.net_return_pct) || 0;
                    return (
                      <tr
                        key={`${t.trade_id}-${idx}`}
                        className="hover:bg-[var(--bg-surface-muted)] transition-colors"
                      >
                        <td className="py-3 px-4">
                          <button
                            type="button"
                            onClick={() => onSelectSymbol(t.symbol)}
                            className="font-semibold text-[var(--text-primary)] hover:underline text-left"
                          >
                            {cleanSymbol(t.symbol)}
                          </button>
                          <div className="text-[var(--text-muted)]">{t.account}</div>
                        </td>
                        <td className="py-3 px-3 tabular-mono">
                          <div>{t.entry_date}</div>
                          <div className="text-[var(--text-muted)]">
                            to {t.exit_date} ({t.holding_days}d)
                          </div>
                        </td>
                        <td className="py-3 px-3 text-right tabular-mono">{t.shares}</td>
                        <td className="py-3 px-3 text-right tabular-mono">
                          {formatInr(Number(t.entry_price))}
                        </td>
                        <td className="py-3 px-3 text-right tabular-mono">
                          {formatInr(Number(t.exit_price))}
                        </td>
                        <td className="py-3 px-3 text-right tabular-mono">
                          {formatSignedInr(Number(t.gross_pnl))}
                        </td>
                        <td className="py-3 px-3 text-right tabular-mono text-[var(--text-secondary)]">
                          {formatInr(Number(t.total_commission))}
                        </td>
                        <td className="py-3 px-3 text-right tabular-mono">
                          <div
                            className={`font-semibold ${
                              net >= 0
                                ? 'text-[var(--status-success)]'
                                : 'text-[var(--status-error)]'
                            }`}
                          >
                            {formatSignedInr(net)}
                          </div>
                          <div
                            className={
                              ret >= 0
                                ? 'text-[var(--status-success)]'
                                : 'text-[var(--status-error)]'
                            }
                          >
                            {formatPct(ret)}
                          </div>
                        </td>
                        <td className="py-3 px-4 text-[var(--text-secondary)] max-w-[260px]">
                          {t.exit_reason}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )
        ) : orders.length === 0 ? (
          <div className="p-6 text-sm text-[var(--text-secondary)]">
            No orders match the current filter.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-[var(--border-subtle)] bg-[var(--bg-surface-muted)] text-[var(--text-secondary)]">
                  <th className="py-2.5 px-4 font-medium">Timestamp</th>
                  <th className="py-2.5 px-3 font-medium">Symbol</th>
                  <th className="py-2.5 px-3 font-medium">Action</th>
                  <th className="py-2.5 px-3 font-medium text-right">Shares</th>
                  <th className="py-2.5 px-3 font-medium text-right">Fill Px</th>
                  <th className="py-2.5 px-3 font-medium text-right">Turnover</th>
                  <th className="py-2.5 px-3 font-medium text-right">Charges / Slip</th>
                  <th className="py-2.5 px-4 font-medium">Reason</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {orders.map((o, idx) => {
                  const isBuy = String(o.action).toUpperCase().includes('BUY');
                  return (
                    <tr
                      key={`${o.order_id}-${idx}`}
                      className="hover:bg-[var(--bg-surface-muted)] transition-colors"
                    >
                      <td className="py-3 px-4 tabular-mono text-[var(--text-secondary)]">
                        {String(o.timestamp).slice(0, 19).replace('T', ' ')}
                      </td>
                      <td className="py-3 px-3">
                        <button
                          type="button"
                          onClick={() => onSelectSymbol(o.symbol)}
                          className="font-semibold text-[var(--text-primary)] hover:underline text-left"
                        >
                          {cleanSymbol(o.symbol)}
                        </button>
                        <div className="text-[var(--text-muted)]">{o.account}</div>
                      </td>
                      <td className="py-3 px-3 tabular-mono">
                        <span
                          className={`font-semibold ${
                            isBuy
                              ? 'text-[var(--status-success)]'
                              : 'text-[var(--accent-signal-text)]'
                          }`}
                        >
                          {o.action}
                        </span>
                      </td>
                      <td className="py-3 px-3 text-right tabular-mono">{o.shares}</td>
                      <td className="py-3 px-3 text-right tabular-mono">
                        {formatInr(Number(o.price))}
                      </td>
                      <td className="py-3 px-3 text-right tabular-mono">
                        {formatInr(Number(o.turnover))}
                      </td>
                      <td className="py-3 px-3 text-right tabular-mono text-[var(--text-secondary)]">
                        <div>Comm {formatInr(Number(o.commission))}</div>
                        <div>Slip {formatInr(Number(o.slippage))}</div>
                      </td>
                      <td className="py-3 px-4 text-[var(--text-secondary)] max-w-[280px]">
                        {o.reason}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};
