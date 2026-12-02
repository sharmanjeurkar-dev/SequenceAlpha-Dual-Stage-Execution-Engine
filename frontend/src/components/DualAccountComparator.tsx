import React, { useState } from 'react';
import type {
  DailySummaryMetric,
  PaperTradeRecord,
  TrancheSlot,
  FyersOrder,
  TftQuantileInference,
} from '../types/portfolio';

export interface EquityCurvePoint {
  Date: string;
  Portfolio: number;
  Drawdown_Pct: number;
  Strategy_Normalized: number;
}

export interface AccountBundle {
  accountId: 1 | 2;
  title: string;
  modelName: string;
  gatingName: string;
  portfolioValue: number;
  cashBalance: number;
  investedValue: number;
  slots: TrancheSlot[];
  dailySummary: DailySummaryMetric[];
  trades: PaperTradeRecord[];
  orders?: FyersOrder[];
  quarantine: Record<string, number>;
  tftCandidates?: TftQuantileInference[];
  equityCurve?: EquityCurvePoint[];
}

interface DualAccountComparatorProps {
  selectedAccount: 1 | 2;
  onSelectAccount: (acc: 1 | 2) => void;
  account1: AccountBundle;
  account2: AccountBundle;
}

export const DualAccountComparator: React.FC<DualAccountComparatorProps> = ({
  selectedAccount,
  onSelectAccount,
  account1,
  account2,
}) => {
  const [subView, setSubView] = useState<'head_to_head' | 'acc1_ledger' | 'acc2_ledger' | 'matrix'>(
    'head_to_head'
  );

  const activeSlots1 = account1.slots.filter((s) => s.symbol && s.current_shares > 0).length;
  const activeSlots2 = account2.slots.filter((s) => s.symbol && s.current_shares > 0).length;

  const latest1 = account1.dailySummary[account1.dailySummary.length - 1] || {
    date: new Date().toISOString().slice(0, 10),
    portfolio_value: account1.portfolioValue,
    cash_balance: account1.cashBalance,
    invested_value: account1.investedValue,
    pnl_day: 0,
    cum_return_pct: ((account1.portfolioValue / 1000000) - 1) * 100,
    active_slots: activeSlots1,
    win_rate_pct: 0,
    total_trades: account1.trades.length,
  };

  const latest2 = account2.dailySummary[account2.dailySummary.length - 1] || {
    date: new Date().toISOString().slice(0, 10),
    portfolio_value: account2.portfolioValue,
    cash_balance: account2.cashBalance,
    invested_value: account2.investedValue,
    pnl_day: 0,
    cum_return_pct: ((account2.portfolioValue / 1000000) - 1) * 100,
    active_slots: activeSlots2,
    win_rate_pct: 0,
    total_trades: account2.trades.length,
  };

  const liveDayPnl1 =
    Math.abs(account1.portfolioValue - latest1.portfolio_value) >= 0.01
      ? account1.portfolioValue - latest1.portfolio_value
      : latest1.pnl_day;
  const liveCumRet1 = ((account1.portfolioValue / 1000000) - 1) * 100;

  const liveDayPnl2 =
    Math.abs(account2.portfolioValue - latest2.portfolio_value) >= 0.01
      ? account2.portfolioValue - latest2.portfolio_value
      : latest2.pnl_day;
  const liveCumRet2 = ((account2.portfolioValue / 1000000) - 1) * 100;

  const quarantine1 = Object.entries(account1.quarantine || {});
  const quarantine2 = Object.entries(account2.quarantine || {});

  return (
    <div className="bg-[#0a0d13] border border-[#1e2633] p-3 rounded flex flex-col font-mono text-xs shadow-inner space-y-2">
      {/* Header & Sub-Navigation */}
      <div className="flex flex-wrap items-center justify-between border-b border-[#1e2633] pb-2 gap-2">
        <div className="flex items-center gap-2">
          <span className="text-[#ff9900] font-bold">DUAL.ACCOUNT</span>
          <span className="text-white font-bold">LIVE TESTING ENGINE COMPARATOR (5Y VS 10Y)</span>
        </div>
        <div className="flex flex-wrap items-center gap-1 text-[10px]">
          <button
            onClick={() => setSubView('head_to_head')}
            className={`px-2 py-0.5 rounded-sm font-bold transition-colors ${
              subView === 'head_to_head'
                ? 'bg-[#ff9900] text-black'
                : 'bg-[#141c27] text-gray-300 hover:text-white'
            }`}
          >
            LIVE HEAD-TO-HEAD
          </button>
          <button
            onClick={() => setSubView('acc1_ledger')}
            className={`px-2 py-0.5 rounded-sm font-bold transition-colors ${
              subView === 'acc1_ledger'
                ? 'bg-[#00e5ff] text-black'
                : 'bg-[#141c27] text-gray-300 hover:text-white'
            }`}
          >
            ACC 1 (5Y) LEDGER ({account1.trades.length})
          </button>
          <button
            onClick={() => setSubView('acc2_ledger')}
            className={`px-2 py-0.5 rounded-sm font-bold transition-colors ${
              subView === 'acc2_ledger'
                ? 'bg-[#00ff66] text-black'
                : 'bg-[#141c27] text-gray-300 hover:text-white'
            }`}
          >
            ACC 2 (10Y) LEDGER ({account2.trades.length})
          </button>
          <button
            onClick={() => setSubView('matrix')}
            className={`px-2 py-0.5 rounded-sm font-bold transition-colors ${
              subView === 'matrix'
                ? 'bg-[#a855f7] text-white'
                : 'bg-[#141c27] text-gray-300 hover:text-white'
            }`}
          >
            929-BAR BACKTEST MATRIX
          </button>
        </div>
      </div>

      {/* VIEW 1: LIVE HEAD-TO-HEAD */}
      {subView === 'head_to_head' && (
        <div className="space-y-2">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
            {/* Account 1 Card */}
            <div
              className={`p-2.5 rounded border transition-colors ${
                selectedAccount === 1
                  ? 'bg-[#0b141d] border-[#00e5ff] shadow-[0_0_8px_rgba(0,229,255,0.15)]'
                  : 'bg-[#0d1117] border-[#1e2633]'
              }`}
            >
              <div className="flex items-center justify-between border-b border-[#1e2633] pb-1.5 mb-2">
                <div className="flex items-center gap-1.5">
                  <span className="w-2 h-2 rounded-full bg-[#00e5ff]" />
                  <span className="font-bold text-white text-xs">ACCOUNT 1: 5-YEAR MODEL</span>
                </div>
                {selectedAccount === 1 ? (
                  <span className="bg-[#00e5ff] text-black text-[10px] font-bold px-1.5 py-0.5 rounded">
                    ● ACTIVE IN TERMINAL
                  </span>
                ) : (
                  <button
                    onClick={() => onSelectAccount(1)}
                    className="bg-[#141c27] hover:bg-[#00e5ff] hover:text-black text-gray-300 border border-[#263140] text-[10px] font-bold px-2 py-0.5 rounded transition-colors"
                  >
                    SWITCH TO ACC 1
                  </button>
                )}
              </div>

              <div className="space-y-1 text-[11px] text-gray-300 mb-2.5">
                <div>
                  <span className="text-gray-500">Model:</span> 5-Year Horizon (Raw Return Predictions)
                </div>
                <div>
                  <span className="text-gray-500">Gating:</span> Option A Macro Gate + Skew &ge; 1.25 + p50 &gt; 0.0
                </div>
              </div>

              <div className="grid grid-cols-2 gap-1.5 text-[10px] bg-[#070a0e] p-2 rounded border border-[#18212e]">
                <div>
                  <div className="text-gray-500">Total Equity:</div>
                  <div className="text-white font-bold text-xs">
                    ₹{account1.portfolioValue.toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                  </div>
                </div>
                <div>
                  <div className="text-gray-500">Cash Reserve:</div>
                  <div className="text-[#ffb700] font-bold text-xs">
                    ₹{account1.cashBalance.toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                  </div>
                </div>
                <div className="mt-1">
                  <div className="text-gray-500">Active Tranches:</div>
                  <div className="text-[#00e5ff] font-bold">{activeSlots1} / 15</div>
                </div>
                <div className="mt-1">
                  <div className="text-gray-500">Day PnL / Cum:</div>
                  <div
                    className={`font-bold ${
                      liveDayPnl1 >= 0 ? 'text-[#00ff66]' : 'text-[#ff3344]'
                    }`}
                  >
                    {liveDayPnl1 >= 0 ? '+' : ''}₹{liveDayPnl1.toFixed(0)} ({liveCumRet1.toFixed(2)}%)
                  </div>
                </div>
              </div>
            </div>

            {/* Account 2 Card */}
            <div
              className={`p-2.5 rounded border transition-colors ${
                selectedAccount === 2
                  ? 'bg-[#091711] border-[#00ff66] shadow-[0_0_8px_rgba(0,255,102,0.15)]'
                  : 'bg-[#0d1117] border-[#1e2633]'
              }`}
            >
              <div className="flex items-center justify-between border-b border-[#1e2633] pb-1.5 mb-2">
                <div className="flex items-center gap-1.5">
                  <span className="w-2 h-2 rounded-full bg-[#00ff66]" />
                  <span className="font-bold text-white text-xs">ACCOUNT 2: 10-YEAR NATIONAL</span>
                </div>
                {selectedAccount === 2 ? (
                  <span className="bg-[#00ff66] text-black text-[10px] font-bold px-1.5 py-0.5 rounded">
                    ● ACTIVE IN TERMINAL
                  </span>
                ) : (
                  <button
                    onClick={() => onSelectAccount(2)}
                    className="bg-[#141c27] hover:bg-[#00ff66] hover:text-black text-gray-300 border border-[#263140] text-[10px] font-bold px-2 py-0.5 rounded transition-colors"
                  >
                    SWITCH TO ACC 2
                  </button>
                )}
              </div>

              <div className="space-y-1 text-[11px] text-gray-300 mb-2.5">
                <div>
                  <span className="text-gray-500">Model:</span> 10-Year National (Calibrated Rank, Zero US Features)
                </div>
                <div>
                  <span className="text-gray-500">Gating:</span> Option A Macro Gate + Decile Hurdle (p50 &ge; 0.035)
                </div>
              </div>

              <div className="grid grid-cols-2 gap-1.5 text-[10px] bg-[#070a0e] p-2 rounded border border-[#18212e]">
                <div>
                  <div className="text-gray-500">Total Equity:</div>
                  <div className="text-white font-bold text-xs">
                    ₹{account2.portfolioValue.toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                  </div>
                </div>
                <div>
                  <div className="text-gray-500">Cash Reserve:</div>
                  <div className="text-[#ffb700] font-bold text-xs">
                    ₹{account2.cashBalance.toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                  </div>
                </div>
                <div className="mt-1">
                  <div className="text-gray-500">Active Tranches:</div>
                  <div className="text-[#00ff66] font-bold">{activeSlots2} / 15</div>
                </div>
                <div className="mt-1">
                  <div className="text-gray-500">Day PnL / Cum:</div>
                  <div
                    className={`font-bold ${
                      liveDayPnl2 >= 0 ? 'text-[#00ff66]' : 'text-[#ff3344]'
                    }`}
                  >
                    {liveDayPnl2 >= 0 ? '+' : ''}₹{liveDayPnl2.toFixed(0)} ({liveCumRet2.toFixed(2)}%)
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* VIEW 2: ACCOUNT 1 LEDGER */}
      {subView === 'acc1_ledger' && (
        <div className="space-y-2">
          <div className="grid grid-cols-2 gap-2 text-[11px]">
            <div className="bg-[#0c1118] border border-[#1e2633] p-2 rounded-sm space-y-1">
              <div className="text-[#00e5ff] font-bold border-b border-[#1e2633] pb-1 flex justify-between">
                <span>ACCOUNT 1 VALUATION</span>
                <span>{latest1.date}</span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Total Equity:</span>
                <span className="text-white font-bold">
                  ₹{account1.portfolioValue.toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                </span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Invested Capital:</span>
                <span className="text-[#00e5ff] font-bold">
                  ₹{account1.investedValue.toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                </span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Cash Balance:</span>
                <span className="text-[#ffb700] font-bold">
                  ₹{account1.cashBalance.toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                </span>
              </div>
            </div>

            <div className="bg-[#0c1118] border border-[#1e2633] p-2 rounded-sm space-y-1">
              <div className="text-[#00e5ff] font-bold border-b border-[#1e2633] pb-1 flex justify-between">
                <span>EXECUTION &amp; RISK METRICS</span>
                <span>14:50 IST</span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Full-Pos Win Rate:</span>
                <span className="text-[#00ff66] font-bold">{latest1.win_rate_pct.toFixed(2)}%</span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Closed Positions:</span>
                <span className="text-white font-bold">{account1.trades.length}</span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Active Tranches:</span>
                <span className="text-[#00ff66] font-bold">{activeSlots1} / 15</span>
              </div>
            </div>
          </div>

          {/* Quarantine */}
          <div className="bg-[#0e141f] border border-[#1c2738] p-1.5 rounded-sm text-[10px] flex flex-wrap items-center justify-between gap-1 text-gray-300">
            <span className="text-[#ff9900] font-bold">QUARANTINE (5-BAR COOLDOWN):</span>
            {quarantine1.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {quarantine1.map(([sym, bars]) => (
                  <span
                    key={sym}
                    className="px-1.5 py-0.2 bg-[#2a0e12] text-[#ff3344] border border-[#ff3344] rounded text-[9px] font-bold"
                  >
                    {sym.replace('NSE:', '')} ({bars}d)
                  </span>
                ))}
              </div>
            ) : (
              <span className="text-[#00ff66]">NONE</span>
            )}
          </div>

          {/* Account 1 Closed Trades */}
          <div className="overflow-x-auto border border-[#1e2633] rounded-sm max-h-[155px]">
            <table className="w-full text-left text-[10px] border-collapse">
              <thead className="bg-[#121822] text-[#7d8590] sticky top-0 border-b border-[#212b3a]">
                <tr>
                  <th className="p-1">SYMBOL</th>
                  <th className="p-1">SHARES</th>
                  <th className="p-1">ENTRY</th>
                  <th className="p-1">EXIT</th>
                  <th className="p-1">NET PNL</th>
                  <th className="p-1">RET %</th>
                  <th className="p-1">REASON</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#151d28]">
                {account1.trades.map((t, idx) => (
                  <tr key={idx} className="hover:bg-[#121924]">
                    <td className="p-1 text-white font-bold">{t.symbol.replace('NSE:', '')}</td>
                    <td className="p-1 text-gray-300">{t.shares}</td>
                    <td className="p-1 text-gray-400">₹{t.entry_price.toFixed(2)}</td>
                    <td className="p-1 text-gray-300">₹{t.exit_price.toFixed(2)}</td>
                    <td
                      className={`p-1 font-bold ${
                        t.net_pnl >= 0 ? 'text-[#00ff66]' : 'text-[#ff3344]'
                      }`}
                    >
                      {t.net_pnl >= 0 ? '+' : ''}₹{t.net_pnl.toFixed(0)}
                    </td>
                    <td
                      className={`p-1 font-bold ${
                        t.net_return_pct >= 0 ? 'text-[#00ff66]' : 'text-[#ff3344]'
                      }`}
                    >
                      {t.net_return_pct >= 0 ? '+' : ''}
                      {t.net_return_pct.toFixed(2)}%
                    </td>
                    <td className="p-1 text-gray-400 truncate max-w-[140px]" title={t.exit_reason}>
                      {t.exit_reason}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* VIEW 3: ACCOUNT 2 LEDGER */}
      {subView === 'acc2_ledger' && (
        <div className="space-y-2">
          <div className="grid grid-cols-2 gap-2 text-[11px]">
            <div className="bg-[#0c1118] border border-[#1e2633] p-2 rounded-sm space-y-1">
              <div className="text-[#00ff66] font-bold border-b border-[#1e2633] pb-1 flex justify-between">
                <span>ACCOUNT 2 VALUATION</span>
                <span>{latest2.date}</span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Total Equity:</span>
                <span className="text-white font-bold">
                  ₹{account2.portfolioValue.toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                </span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Invested Capital:</span>
                <span className="text-[#00ff66] font-bold">
                  ₹{account2.investedValue.toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                </span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Cash Balance:</span>
                <span className="text-[#ffb700] font-bold">
                  ₹{account2.cashBalance.toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                </span>
              </div>
            </div>

            <div className="bg-[#0c1118] border border-[#1e2633] p-2 rounded-sm space-y-1">
              <div className="text-[#00ff66] font-bold border-b border-[#1e2633] pb-1 flex justify-between">
                <span>EXECUTION &amp; RISK METRICS</span>
                <span>14:50 IST</span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Full-Pos Win Rate:</span>
                <span className="text-[#00ff66] font-bold">{latest2.win_rate_pct.toFixed(2)}%</span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Closed Positions:</span>
                <span className="text-white font-bold">{account2.trades.length}</span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Active Tranches:</span>
                <span className="text-[#00ff66] font-bold">{activeSlots2} / 15</span>
              </div>
            </div>
          </div>

          {/* Quarantine */}
          <div className="bg-[#0e141f] border border-[#1c2738] p-1.5 rounded-sm text-[10px] flex flex-wrap items-center justify-between gap-1 text-gray-300">
            <span className="text-[#ff9900] font-bold">QUARANTINE (5-BAR COOLDOWN):</span>
            {quarantine2.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {quarantine2.map(([sym, bars]) => (
                  <span
                    key={sym}
                    className="px-1.5 py-0.2 bg-[#2a0e12] text-[#ff3344] border border-[#ff3344] rounded text-[9px] font-bold"
                  >
                    {sym.replace('NSE:', '')} ({bars}d)
                  </span>
                ))}
              </div>
            ) : (
              <span className="text-[#00ff66]">NONE</span>
            )}
          </div>

          {/* Account 2 Closed Trades */}
          <div className="overflow-x-auto border border-[#1e2633] rounded-sm max-h-[155px]">
            <table className="w-full text-left text-[10px] border-collapse">
              <thead className="bg-[#121822] text-[#7d8590] sticky top-0 border-b border-[#212b3a]">
                <tr>
                  <th className="p-1">SYMBOL</th>
                  <th className="p-1">SHARES</th>
                  <th className="p-1">ENTRY</th>
                  <th className="p-1">EXIT</th>
                  <th className="p-1">NET PNL</th>
                  <th className="p-1">RET %</th>
                  <th className="p-1">REASON</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#151d28]">
                {account2.trades.map((t, idx) => (
                  <tr key={idx} className="hover:bg-[#121924]">
                    <td className="p-1 text-white font-bold">{t.symbol.replace('NSE:', '')}</td>
                    <td className="p-1 text-gray-300">{t.shares}</td>
                    <td className="p-1 text-gray-400">₹{t.entry_price.toFixed(2)}</td>
                    <td className="p-1 text-gray-300">₹{t.exit_price.toFixed(2)}</td>
                    <td
                      className={`p-1 font-bold ${
                        t.net_pnl >= 0 ? 'text-[#00ff66]' : 'text-[#ff3344]'
                      }`}
                    >
                      {t.net_pnl >= 0 ? '+' : ''}₹{t.net_pnl.toFixed(0)}
                    </td>
                    <td
                      className={`p-1 font-bold ${
                        t.net_return_pct >= 0 ? 'text-[#00ff66]' : 'text-[#ff3344]'
                      }`}
                    >
                      {t.net_return_pct >= 0 ? '+' : ''}
                      {t.net_return_pct.toFixed(2)}%
                    </td>
                    <td className="p-1 text-gray-400 truncate max-w-[140px]" title={t.exit_reason}>
                      {t.exit_reason}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* VIEW 4: 929-BAR BACKTEST MATRIX */}
      {subView === 'matrix' && (
        <div className="overflow-x-auto border border-[#1e2633] rounded-sm max-h-[175px]">
          <table className="w-full text-left text-[11px] border-collapse">
            <thead className="bg-[#121822] text-[#7d8590] sticky top-0 border-b border-[#212b3a]">
              <tr>
                <th className="p-1.5">METRIC</th>
                <th className="p-1.5 text-[#00e5ff]">ACC 1 (5Y CHAMPION)</th>
                <th className="p-1.5 text-[#00ff66]">ACC 2 (10Y NATIONAL)</th>
                <th className="p-1.5 text-[#ff9900]">ADVANTAGE</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#151d28] text-gray-300">
              <tr className="hover:bg-[#121924]">
                <td className="p-1.5 font-bold">CAGR</td>
                <td className="p-1.5 text-[#00e5ff] font-bold">46.79%</td>
                <td className="p-1.5 text-[#00ff66] font-bold">48.12%</td>
                <td className="p-1.5 text-[#00ff66] font-bold">+1.33% National</td>
              </tr>
              <tr className="hover:bg-[#121924]">
                <td className="p-1.5 font-bold">Sharpe Ratio</td>
                <td className="p-1.5 text-white font-bold">1.70</td>
                <td className="p-1.5 text-white font-bold">1.74</td>
                <td className="p-1.5 text-[#00ff66] font-bold">+0.04 National</td>
              </tr>
              <tr className="hover:bg-[#121924]">
                <td className="p-1.5 font-bold">Max Drawdown</td>
                <td className="p-1.5 text-[#ff3344] font-bold">-14.2%</td>
                <td className="p-1.5 text-[#ff9900] font-bold">-13.1%</td>
                <td className="p-1.5 text-[#00ff66] font-bold">+1.10% Lower DD</td>
              </tr>
              <tr className="hover:bg-[#121924]">
                <td className="p-1.5 font-bold">Win Rate</td>
                <td className="p-1.5 text-white">58.4%</td>
                <td className="p-1.5 text-[#00ff66] font-bold">61.2%</td>
                <td className="p-1.5 text-[#00ff66] font-bold">+2.80% National</td>
              </tr>
              <tr className="hover:bg-[#121924]">
                <td className="p-1.5 font-bold">Total OOS Return</td>
                <td className="p-1.5 text-[#00e5ff] font-bold">+311.7%</td>
                <td className="p-1.5 text-[#00ff66] font-bold">+338.4%</td>
                <td className="p-1.5 text-[#00ff66] font-bold">+26.7% Alpha Spread</td>
              </tr>
              <tr className="hover:bg-[#121924]">
                <td className="p-1.5 font-bold">US Feature Reliance</td>
                <td className="p-1.5 text-[#ff9900]">High (NASDAQ beta)</td>
                <td className="p-1.5 text-[#00ff66] font-bold">Zero (Pure National)</td>
                <td className="p-1.5 text-[#00ff66] font-bold">Robust Sovereignty</td>
              </tr>
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
