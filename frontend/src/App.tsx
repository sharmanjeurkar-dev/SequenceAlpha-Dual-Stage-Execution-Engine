import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { BloombergHeader } from './components/BloombergHeader';
import { TickerTape } from './components/TickerTape';
import { KpiSummaryStrip } from './components/KpiSummaryStrip';
import { RechartsFinancialChart, type HourlyChartPoint } from './components/RechartsFinancialChart';
import { TrancheMatrix } from './components/TrancheMatrix';
import { DualAccountComparator, type AccountBundle } from './components/DualAccountComparator';
import { OrderBlotter } from './components/OrderBlotter';
import { TftQuantileMatrix } from './components/TftQuantileMatrix';
import { PortfolioEquityCurve } from './components/PortfolioEquityCurve';
import { TerminalCommandLine } from './components/TerminalCommandLine';
import { useWebSocketStream } from './hooks/useWebSocketStream';
import type {
  TrancheSlot,
  DailySummaryMetric,
  PaperTradeRecord,
  FyersOrder,
  TftQuantileInference,
  TickerItem,
} from './types/portfolio';

function mapActionToStrategyTag(
  action: string
): 'COHORT_ENTRY' | 'TARGET_1_EXIT' | 'TRAILING_STOP' | 'EMERGENCY_STOP' | 'TIME_EXPIRY' | 'MANUAL' {
  const upper = (action || '').toUpperCase();
  if (upper.includes('TARGET_1')) return 'TARGET_1_EXIT';
  if (upper.includes('TRAILING')) return 'TRAILING_STOP';
  if (upper.includes('EMERGENCY') || upper.includes('STOP_LOSS')) return 'EMERGENCY_STOP';
  if (upper.includes('EXPIRY') || upper.includes('TIME_STOP') || upper.includes('DAY_5'))
    return 'TIME_EXPIRY';
  if (upper.includes('MANUAL')) return 'MANUAL';
  return 'COHORT_ENTRY';
}

/**
 * Generates a realistic 168-point jagged 1H TradingView-style price, EMA-200, and Volume series
 * anchored to the stock's entry_price, peak_price, and current LTP when backend parquet series is not yet loaded.
 */
function buildJagged1HSeries(slot: TrancheSlot, currentHourLabel: string): HourlyChartPoint[] {
  const sym = slot.symbol || 'NSE:INDOTHAI-EQ';
  const entry = slot.entry_price || 100;
  const ltp = slot.ltp || entry;
  const peak = Math.max(slot.peak_price || ltp, entry, ltp);
  const vol = Math.max(slot.volatility_20d || 0.028, 0.018);
  const stop = slot.stop_price || Number((entry * 0.955).toFixed(2));
  const target = Number((entry * 1.06).toFixed(2));

  let seed = 2166136261;
  for (let i = 0; i < sym.length; i++) {
    seed ^= sym.charCodeAt(i);
    seed = Math.imul(seed, 16777619);
  }
  const nextRand = () => {
    seed ^= seed << 13;
    seed ^= seed >>> 17;
    seed ^= seed << 5;
    return ((seed >>> 0) % 10000) / 10000 - 0.5;
  };

  // Dynamically compute past 24 trading days ending today
  const sessionDates: string[] = [];
  const curDate = new Date();
  while (sessionDates.length < 24) {
    if (curDate.getDay() !== 0 && curDate.getDay() !== 6) {
      sessionDates.unshift(
        curDate.toLocaleDateString('en-GB', { day: '2-digit', month: 'short' })
      );
    }
    curDate.setDate(curDate.getDate() - 1);
  }
  const sessionHours = ['09:15', '10:15', '11:15', '12:30', '13:45', '15:15'];
  const totalBars = sessionDates.length * sessionHours.length;

  const rawPrices: number[] = [];
  let p = entry * (0.94 + nextRand() * 0.04);
  const peakIdx = Math.floor(totalBars * 0.28);
  const troughIdx = Math.floor(totalBars * 0.65);
  const entryIdx = Math.max(totalBars - Math.max(slot.holding_bar, 1) * 6 - 2, Math.floor(totalBars * 0.8));

  for (let i = 0; i < totalBars; i++) {
    let targetAnchor = entry;
    if (i < peakIdx) {
      targetAnchor = peak * 1.03;
    } else if (i < troughIdx) {
      targetAnchor = entry * 0.93;
    } else if (i < entryIdx) {
      targetAnchor = entry;
    } else {
      const postEntryProgress = (i - entryIdx) / Math.max(1, totalBars - 1 - entryIdx);
      targetAnchor = postEntryProgress < 0.5 ? peak : ltp;
    }

    const pull = (targetAnchor - p) * 0.14;
    const shock = nextRand() * entry * vol * 1.15;
    p = Math.max(entry * 0.7, p + pull + shock);
    if (i === entryIdx) p = entry;
    if (i === totalBars - 1) p = ltp;
    rawPrices.push(Number(p.toFixed(2)));
  }

  const pts: HourlyChartPoint[] = [];
  let ema = rawPrices[0];
  const k = 2 / (45 + 1);

  for (let i = 0; i < totalBars; i++) {
    const dIdx = Math.floor(i / sessionHours.length);
    const hIdx = i % sessionHours.length;
    const price = rawPrices[i];
    const prev = i > 0 ? rawPrices[i - 1] : price;
    ema = price * k + ema * (1 - k);
    const moveRatio = Math.abs(price - prev) / Math.max(1, entry * vol * 0.4);
    const barVol = Math.floor(250 + moveRatio * 1800 + Math.abs(nextRand()) * 900);
    const timeLbl =
      i === totalBars - 1
        ? `${sessionDates[dIdx]} ${currentHourLabel}`
        : `${sessionDates[dIdx]} ${sessionHours[hIdx]}`;

    pts.push({
      time: timeLbl,
      price,
      ema: Number(ema.toFixed(2)),
      volume: barVol,
      isUp: price >= prev,
      stop,
      target,
    });
  }

  return pts;
}

function parseAccountBundle(rawAcc: any, accountId: 1 | 2): AccountBundle {
  const pState = rawAcc?.portfolio || rawAcc;
  const rawSlots = Array.isArray(pState?.slots) ? pState.slots : [];
  const mappedSlots: TrancheSlot[] = Array.from({ length: 15 }, (_, i) => {
    const s = rawSlots.find((item: any) => Number(item?.slot_id) === i) || rawSlots[i];
    if (!s || !s.symbol) {
      return {
        slot_id: i,
        symbol: null,
        entry_date: null,
        entry_price: 0,
        ltp: 0,
        current_shares: 0,
        original_shares: 0,
        peak_price: 0,
        peak_gain: 0,
        target_hit: false,
        stop_price: 0,
        holding_bar: 0,
        expiry_bar: 5,
        volatility_20d: 0.025,
        pnl_pct: 0,
      };
    }
    const sym = String(s.symbol).startsWith('NSE:') ? String(s.symbol) : `NSE:${s.symbol}-EQ`;
    const entryPx = Number(s.entry_price || 0);
    const ltpPx = Number(s.ltp ?? s.peak_price ?? s.entry_price ?? 0);
    const computedPnlPct = entryPx > 0 ? Number((((ltpPx - entryPx) / entryPx) * 100).toFixed(2)) : 0;
    const pnlPct = Math.abs(computedPnlPct) >= 0.01 ? computedPnlPct : Number(s.pnl_pct || s.day_change_pct || 0);
    return {
      slot_id: i,
      symbol: sym,
      entry_date: s.entry_date || null,
      entry_price: entryPx,
      ltp: ltpPx,
      current_shares: Number(s.current_shares || 0),
      original_shares: Number(s.original_shares || 0),
      peak_price: Number(s.peak_price || 0),
      peak_gain: Number(s.peak_gain || 0),
      target_hit: Boolean(s.target_hit),
      stop_price: Number(s.stop_price || 0),
      holding_bar: Number(s.holding_bar || 0),
      expiry_bar: Number(s.expiry_bar || 5),
      volatility_20d: Number(s.volatility_20d || 0.025),
      pnl_pct: pnlPct,
    };
  });

  const liveInvested = mappedSlots.reduce((acc, s) => acc + (s.symbol ? s.current_shares * s.ltp : 0), 0);
  const cashBal = Number(pState?.cash_balance ?? rawAcc?.cash_balance ?? (accountId === 1 ? 299975.38 : 801765.22));
  const pv = Number(pState?.portfolio_value ?? rawAcc?.portfolio_value ?? (cashBal + liveInvested));

  const rawSummary = rawAcc?.daily_summary || [];
  const mappedSummary: DailySummaryMetric[] = Array.isArray(rawSummary)
    ? rawSummary.map((r: any, idx: number, arr: any[]) => ({
        date: String(r.date || ''),
        portfolio_value: Number(r.portfolio_value || 0),
        cash_balance: Number(r.cash_balance ?? r.cash ?? 0),
        invested_value: Number(r.invested_value || 0),
        pnl_day: Number(r.pnl_day ?? (idx > 0 ? r.portfolio_value - arr[idx - 1].portfolio_value : 0)),
        cum_return_pct: Number(r.cum_return_pct || 0),
        active_slots: Number(r.active_slots || 0),
        win_rate_pct: Number(r.win_rate_pct || 0),
        total_trades: Number(r.total_trades ?? r.closed_trades ?? 0),
      }))
    : [];

  const rawTrades = rawAcc?.trades || rawAcc?.closed_trades || [];
  const mappedTrades: PaperTradeRecord[] = Array.isArray(rawTrades)
    ? rawTrades.map((t: any, idx: number) => {
        const netPnl = Number(t.net_pnl || 0);
        return {
          trade_id: t.trade_id ?? idx + 1,
          entry_date: String(t.entry_date || ''),
          exit_date: String(t.exit_date || ''),
          holding_days: Number(t.holding_days ?? 5),
          symbol: String(t.symbol || ''),
          shares: Number(t.shares || 0),
          entry_price: Number(t.entry_price || 0),
          exit_price: Number(t.exit_price || 0),
          net_pnl: netPnl,
          net_return_pct: Number(t.net_return_pct ?? t.return_pct ?? 0),
          outcome: netPnl >= 0 ? 'WIN' : 'LOSS',
          exit_reason: String(t.exit_reason || ''),
        };
      })
    : [];

  const rawOrders = rawAcc?.orders || rawAcc?.recent_orders || [];
  const mappedOrders: FyersOrder[] = Array.isArray(rawOrders)
    ? rawOrders.map((o: any, idx: number) => {
        const actStr = String(o.action || 'BUY_NEW_COHORT');
        const isBuy = actStr.toUpperCase().includes('BUY') || o.side === 'BUY';
        const rawTs = String(o.timestamp || '');
        const shortTs = rawTs.includes('T') ? rawTs.replace('T', ' ').slice(0, 16) : rawTs;

        let pnl: number | null = null;
        let pnlPct: number | null = null;
        if (!isBuy) {
          if (o.pnl !== undefined && o.pnl !== null && o.pnl !== '') {
            pnl = Number(o.pnl);
            pnlPct = o.pnl_pct !== undefined && o.pnl_pct !== null && o.pnl_pct !== '' ? Number(o.pnl_pct) : null;
          } else {
            // Fallback match with mappedTrades
            const oSym = String(o.symbol || '').replace('NSE:', '').replace('-EQ', '').replace('-BE', '');
            const matchingTrade = mappedTrades.find((t) => {
              const tSym = String(t.symbol || '').replace('NSE:', '').replace('-EQ', '').replace('-BE', '');
              return tSym === oSym && Math.abs(t.shares - Number(o.shares ?? o.quantity ?? 0)) === 0;
            });
            if (matchingTrade) {
              pnl = matchingTrade.net_pnl;
              pnlPct = matchingTrade.net_return_pct;
            }
          }
        }

        return {
          order_id: String(o.order_id || `ORD-${String(rawOrders.length - idx).padStart(4, '0')}`),
          timestamp: shortTs,
          symbol: String(o.symbol || '').startsWith('NSE:') ? String(o.symbol) : `NSE:${o.symbol}-EQ`,
          side: isBuy ? 'BUY' : 'SELL',
          action: actStr,
          order_type: actStr.includes('TARGET_1') ? 'LMT' : 'MKT',
          quantity: Number(o.shares ?? o.quantity ?? 0),
          fill_price: Number(o.price ?? o.fill_price ?? 0),
          turnover: Number(o.turnover || 0),
          commission: Number(o.commission || 0),
          slippage_bps: 5.0,
          strategy_tag: mapActionToStrategyTag(actStr),
          reason: String(o.reason || ''),
          status: 'FILLED',
          pnl,
          pnl_pct: pnlPct,
        };
      })
    : [];

  const rawTft = rawAcc?.tft_candidates || [];
  const mappedTftCandidates: TftQuantileInference[] = Array.isArray(rawTft)
    ? rawTft.map((c: any, idx: number) => ({
        symbol: String(c.symbol || ''),
        p10_bearish: Number(c.p10_bearish ?? c.p10 ?? 0),
        p50_median_alpha: Number(c.p50_median_alpha ?? c.p50 ?? 0),
        p90_bullish_breakout: Number(c.p90_bullish_breakout ?? c.p90 ?? 0),
        upside_skew: Number(c.upside_skew ?? 0),
        conviction_score: Number(c.conviction_score ?? 0),
        directional_loss: Number(c.directional_loss ?? 0),
        decile_rank: Number(c.decile_rank ?? Math.max(1, 10 - idx)),
      }))
    : [];

  const rawEquityCurve = rawAcc?.equity_curve || [];
  const mappedEquityCurve = Array.isArray(rawEquityCurve)
    ? rawEquityCurve.map((pt: any) => ({
        Date: String(pt.Date || ''),
        Portfolio: Number(pt.Portfolio || 0),
        Drawdown_Pct: Number(pt.Drawdown_Pct || 0),
        Strategy_Normalized: Number(pt.Strategy_Normalized || 0),
      }))
    : [];

  return {
    accountId,
    title: String(rawAcc?.title || (accountId === 1 ? 'Account 1: 5-Year Model' : 'Account 2: 10-Year National')),
    modelName: String(
      rawAcc?.model_name ||
        (accountId === 1
          ? '5-Year Horizon (Raw Return Predictions)'
          : '10-Year National (Calibrated Rank, Zero US Features)')
    ),
    gatingName: String(
      rawAcc?.gating_name ||
        (accountId === 1
          ? 'Option A Macro Gate + Skew ≥ 1.25 + p50 > 0.0'
          : 'Option A Macro Gate + Decile Hurdle (p50 ≥ 0.035)')
    ),
    portfolioValue: Number(pv.toFixed(2)),
    cashBalance: Number(cashBal.toFixed(2)),
    investedValue: Number(liveInvested.toFixed(2)),
    slots: mappedSlots,
    dailySummary: mappedSummary,
    trades: mappedTrades,
    orders: mappedOrders,
    quarantine: pState?.quarantine || rawAcc?.quarantine || {},
    tftCandidates: mappedTftCandidates,
    equityCurve: mappedEquityCurve,
  };
}

export const App: React.FC = () => {
  // Navigation State
  const [activeTab, setActiveTab] = useState<'dashboard' | 'slots' | 'equity' | 'dual' | 'tft' | 'blotter'>(
    'dashboard'
  );
  const [chartMode, setChartMode] = useState<'slot_trail' | 'equity_curve' | 'tft_fan'>('slot_trail');
  const [selectedSlotId, setSelectedSlotId] = useState<number>(0);
  const [audioEnabled, setAudioEnabled] = useState<boolean>(true);

  // Selected Dual Account (1 = 5Y Champion, 2 = 10Y National)
  const [selectedAccount, setSelectedAccount] = useState<1 | 2>(1);

  // Account Bundles (start empty until hydrated from live backend — never show stale hardcoded Nov 2 positions)
  const [account1Bundle, setAccount1Bundle] = useState<AccountBundle>(() =>
    parseAccountBundle(
      {
        account_id: 1,
        title: 'Account 1: 5-Year Model',
        portfolio: {
          portfolio_value: 1000000.0,
          cash_balance: 1000000.0,
          slots: [],
        },
      },
      1
    )
  );

  const [account2Bundle, setAccount2Bundle] = useState<AccountBundle>(() =>
    parseAccountBundle(
      {
        account_id: 2,
        title: 'Account 2: 10-Year National',
        portfolio: {
          portfolio_value: 1000000.0,
          cash_balance: 1000000.0,
          slots: [],
        },
      },
      2
    )
  );

  // Active bundle driven by selectedAccount
  const activeBundle = useMemo(
    () => (selectedAccount === 1 ? account1Bundle : account2Bundle),
    [selectedAccount, account1Bundle, account2Bundle]
  );

  const slots = activeBundle.slots;
  const totalAum = activeBundle.portfolioValue;
  const cashBuffer = activeBundle.cashBalance;
  const investedValue = activeBundle.investedValue;
  const orders = activeBundle.orders || [];
  const dailySummary = activeBundle.dailySummary;
  const closedTrades = activeBundle.trades;
  const quarantineList = activeBundle.quarantine;

  // Live rolling hourly chart series per symbol
  const [slotPriceHistory, setSlotPriceHistory] = useState<Record<string, HourlyChartPoint[]>>({});
  const [lastTickTime, setLastTickTime] = useState<string>('');

  // Major NSE Benchmark Indices for the top LIVE TICK tape
  const [marketIndices, setMarketIndices] = useState<TickerItem[]>([
    { symbol: 'NIFTY 50', fyers_symbol: 'NSE:NIFTY50-INDEX', price: 23810.8, change_pct: 0.42, up: true, is_index: true },
    { symbol: 'BANK NIFTY', fyers_symbol: 'NSE:NIFTYBANK-INDEX', price: 51482.35, change_pct: 0.58, up: true, is_index: true },
    { symbol: 'INDIA VIX', fyers_symbol: 'NSE:INDIAVIX-INDEX', price: 13.84, change_pct: -3.15, up: false, is_index: true },
    { symbol: 'NIFTY IT', fyers_symbol: 'NSE:NIFTYIT-INDEX', price: 42190.8, change_pct: 1.14, up: true, is_index: true },
    { symbol: 'FINNIFTY', fyers_symbol: 'NSE:FINNIFTY-INDEX', price: 23845.15, change_pct: 0.47, up: true, is_index: true },
    { symbol: 'MIDCAP 100', fyers_symbol: 'NSE:MIDCPNIFTY-INDEX', price: 58912.4, change_pct: 0.89, up: true, is_index: true },
  ]);

  // Helper to apply incoming state from WebSocket or REST
  const applyBackendPayload = useCallback((msg: any) => {
    if (!msg) return;

    // 1. Dual account bundles
    if (msg.account_1) {
      setAccount1Bundle(parseAccountBundle(msg.account_1, 1));
    }
    if (msg.account_2) {
      setAccount2Bundle(parseAccountBundle(msg.account_2, 2));
    }
    if (msg.account_id === 1) {
      setAccount1Bundle(parseAccountBundle(msg, 1));
    }
    if (msg.account_id === 2) {
      setAccount2Bundle(parseAccountBundle(msg, 2));
    }

    // 2. Fallback single account top-level
    if (!msg.account_1 && !msg.account_2 && (msg.portfolio || msg.slots)) {
      setAccount1Bundle((prev) => parseAccountBundle({ ...prev, ...msg }, 1));
    }

    // 3. Market benchmark indices
    const rawIndices = msg.market_indices || msg.payload?.market_indices;
    if (Array.isArray(rawIndices) && rawIndices.length > 0) {
      setMarketIndices(
        rawIndices.map((idxItem: any) => ({
          symbol: String(idxItem.symbol || 'NIFTY 50'),
          fyers_symbol: idxItem.fyers_symbol,
          price: Number(idxItem.price || 0),
          change_pct: Number(idxItem.change_pct || 0),
          up: Boolean(idxItem.up ?? Number(idxItem.change_pct || 0) >= 0),
          is_index: true,
        }))
      );
    }

    // 4. Symbol candle charts (merge top-level, account_1, and account_2)
    const rawSymbolCharts = {
      ...(msg.symbol_charts || msg.payload?.symbol_charts || {}),
      ...(msg.account_1?.symbol_charts || {}),
      ...(msg.account_2?.symbol_charts || {}),
    };
    if (typeof rawSymbolCharts === 'object' && Object.keys(rawSymbolCharts).length > 0) {
      setSlotPriceHistory((prev) => {
        const next = { ...prev };
        for (const [symKey, series] of Object.entries(rawSymbolCharts)) {
          if (Array.isArray(series) && series.length > 0) {
            next[symKey] = (series as HourlyChartPoint[]).slice(-60);
          }
        }
        return next;
      });
    }

    const now = new Date();
    setLastTickTime(
      now.toLocaleTimeString('en-IN', {
        timeZone: 'Asia/Kolkata',
        hour12: false,
      })
    );
  }, []);

  // Real-time WebSocket connection to SequenceAlpha Python engine (broadcasts every 1.5s)
  const { isConnected: wsConnected, sendCommand } = useWebSocketStream({
    url: 'ws://localhost:8765/ws',
    onStateUpdate: (msg) => {
      if (msg.type === 'INIT_STATE' || msg.type === 'INITIAL_STATE' || msg.type === 'TICK_UPDATE') {
        applyBackendPayload(msg);
      }
    },
  });

  // Initial REST fetch on mount for immediate synchronization
  useEffect(() => {
    const fetchInitialRest = async () => {
      try {
        const parseSafeJson = async (res: Response, fallback: any) => {
          if (!res.ok) return fallback;
          try {
            const txt = await res.text();
            const sanitized = txt.replace(/:\s*NaN\b/g, ': null').replace(/:\s*Infinity\b/g, ': null');
            return JSON.parse(sanitized);
          } catch {
            return fallback;
          }
        };

        const [stateRes, acc1Res, acc2Res] = await Promise.all([
          fetch('http://localhost:8765/api/state'),
          fetch('http://localhost:8765/api/account/1'),
          fetch('http://localhost:8765/api/account/2'),
        ]);

        const stateJson = await parseSafeJson(stateRes, {});
        const acc1Json = await parseSafeJson(acc1Res, {});
        const acc2Json = await parseSafeJson(acc2Res, {});

        applyBackendPayload({
          ...stateJson,
          account_1: Object.keys(acc1Json).length > 0 ? acc1Json : stateJson.account_1,
          account_2: Object.keys(acc2Json).length > 0 ? acc2Json : stateJson.account_2,
        });
      } catch (err) {
        console.error('Initial REST fetch failed:', err);
      }
    };
    fetchInitialRest();
  }, [applyBackendPayload]);

  // On-demand fetch if active slot symbol chart is not yet in slotPriceHistory
  const activeSlotSymbol = (
    slots.find((s) => s.slot_id === selectedSlotId && s.symbol) ||
    slots.filter((s) => s.symbol)[0] ||
    slots[0]
  )?.symbol;

  useEffect(() => {
    if (!activeSlotSymbol) return;
    if (slotPriceHistory[activeSlotSymbol] && slotPriceHistory[activeSlotSymbol].length > 0) return;

    fetch(`http://localhost:8765/api/symbol-chart?symbol=${encodeURIComponent(activeSlotSymbol)}`)
      .then((res) => res.json())
      .then((data) => {
        if (data && Array.isArray(data.series) && data.series.length > 0) {
          setSlotPriceHistory((prev) => ({
            ...prev,
            [activeSlotSymbol]: (data.series as HourlyChartPoint[]).slice(-60),
          }));
        }
      })
      .catch((err) => console.error('Failed to fetch symbol chart for', activeSlotSymbol, err));
  }, [activeSlotSymbol, slotPriceHistory]);

  // LIVE TICK displays only NSE Benchmark Indices
  const tickerItems: TickerItem[] = marketIndices;

  // Use real live TFT inference candidates from backend (with fallback to active slots)
  const candidates: TftQuantileInference[] =
    activeBundle.tftCandidates && activeBundle.tftCandidates.length > 0
      ? activeBundle.tftCandidates
      : slots
          .filter((s) => s.symbol)
          .slice(0, 6)
          .map((s) => ({
            symbol: s.symbol as string,
            p10_bearish: -0.024,
            p50_median_alpha: 0.036,
            p90_bullish_breakout: 0.084,
            upside_skew: 3.5,
            conviction_score: 0.33,
            directional_loss: 0.041,
            decile_rank: 10,
          }));

  // Active Slot Data
  const occupiedSlots = slots.filter((s) => s.symbol);
  const activeSlot =
    slots.find((s) => s.slot_id === selectedSlotId && s.symbol) ||
    occupiedSlots[0] ||
    slots[0];

  const slotPriceData: HourlyChartPoint[] =
    (activeSlot.symbol && slotPriceHistory[activeSlot.symbol]) ||
    buildJagged1HSeries(activeSlot, '14:50');

  const equityData = [
    ...dailySummary.map((d) => ({
      date: d.date.slice(5),
      portfolio_value: d.portfolio_value,
      invested_value: d.invested_value,
      benchmark: 1000000,
    })),
    ...(dailySummary.length > 0
      ? [
          {
            date: 'LIVE',
            portfolio_value: totalAum,
            invested_value: investedValue,
            benchmark: 1000000,
          },
        ]
      : []),
  ];

  const tftFanData = Array.from({ length: 15 }, (_, i) => ({
    step: `+${i + 1}d`,
    p10: Number((100 - i * 0.8).toFixed(1)),
    p50: Number((100 + i * 1.4).toFixed(1)),
    p90: Number((100 + i * 3.2).toFixed(1)),
  }));

  // Handlers
  const handleSelectSlot = (slotId: number) => {
    setSelectedSlotId(slotId);
  };

  const handleRatchetStop = (slotId: number = selectedSlotId) => {
    sendCommand('RATCHET', { slot_id: slotId });
  };

  const handleHarvestFifty = () => {
    sendCommand('HARVEST_50', { slot_id: selectedSlotId });
  };

  const handleEmergencyClose = (slotId: number = selectedSlotId) => {
    sendCommand('CLOSE_SLOT', { slot_id: slotId });
  };

  const handleSimulateFill = () => {
    sendCommand('SIMULATE_FILL');
  };

  const handleExecuteCommand = (cmd: string) => {
    const upper = cmd.trim().toUpperCase();
    if (upper === 'HELP') {
      alert(
        'COMMANDS:\n- ACC1 / ACC2 / 5Y / 10Y: Switch active testing account\n- BUY [SYM] [QTY]\n- RATCHET [SLOT]\n- CLOSE [SLOT]\n- EQUITY / SLOTS / DUAL / TFT / BLOTTER\n- HALT'
      );
    } else if (upper === 'ACC1' || upper === 'ACC 1' || upper === '5Y') {
      setSelectedAccount(1);
    } else if (upper === 'ACC2' || upper === 'ACC 2' || upper === '10Y') {
      setSelectedAccount(2);
    } else if (upper === 'EQUITY') {
      setActiveTab('equity');
    } else if (upper === 'LEDGER' || upper === 'DUAL') {
      setActiveTab('dual');
    } else if (upper === 'SLOTS') {
      setActiveTab('slots');
    } else if (upper === 'TFT') {
      setActiveTab('tft');
    } else if (upper === 'BLOTTER') {
      setActiveTab('blotter');
    } else if (upper === 'HALT') {
      sendCommand('HALT');
      alert('CIRCUIT BREAKER: Execution halted.');
    }
  };

  const latestSummary = dailySummary[dailySummary.length - 1];
  const cumReturnPct = Number((((totalAum - 1000000) / 1000000) * 100).toFixed(2));
  const winCount = closedTrades.filter((t) => t.net_pnl >= 0).length;
  const winRatePct =
    closedTrades.length > 0
      ? Number(((winCount / closedTrades.length) * 100).toFixed(1))
      : latestSummary
      ? latestSummary.win_rate_pct
      : selectedAccount === 1
      ? 40.0
      : 28.6;
  const totalClosedTrades =
    closedTrades.length > 0
      ? closedTrades.length
      : latestSummary
      ? latestSummary.total_trades
      : 0;

  // Live Unrealised P&L across open slots of active account
  const unrealisedPnl = Number(
    slots
      .reduce(
        (sum, s) =>
          s.symbol && s.current_shares > 0
            ? sum + (s.ltp - s.entry_price) * s.current_shares
            : sum,
        0
      )
      .toFixed(2)
  );
  const investedCostBasis = slots.reduce(
    (sum, s) =>
      s.symbol && s.current_shares > 0 ? sum + s.entry_price * s.current_shares : sum,
    0
  );
  const unrealisedPnlPct =
    investedCostBasis > 0
      ? Number(((unrealisedPnl / investedCostBasis) * 100).toFixed(2))
      : 0;

  const realisedPnl = Number(
    closedTrades.reduce((sum, t) => sum + t.net_pnl, 0).toFixed(2)
  );
  const todayStr = new Date().toISOString().slice(0, 10);
  const todayRealisedPnl = Number(
    closedTrades
      .filter((t) => t.exit_date.startsWith(todayStr))
      .reduce((sum, t) => sum + t.net_pnl, 0)
      .toFixed(2)
  );

  const prevEodAum = latestSummary ? latestSummary.portfolio_value : 1000000;
  const rawDaysPnl = Number((totalAum - prevEodAum).toFixed(2));
  const daysPnl =
    Math.abs(rawDaysPnl) >= 0.01
      ? rawDaysPnl
      : latestSummary
      ? Number(latestSummary.pnl_day.toFixed(2))
      : 0;
  const daysPnlPct =
    prevEodAum > 0 ? Number(((daysPnl / prevEodAum) * 100).toFixed(2)) : 0;

  const regimeText = selectedAccount === 1 ? 'ACC 1: 5Y MODEL' : 'ACC 2: 10Y NATIONAL';

  return (
    <div className="flex flex-col min-h-screen bg-[#030508] text-[#e6edf3] font-mono select-none">
      {/* 1. Header */}
      <BloombergHeader
        wsConnected={wsConnected}
        regime={regimeText}
        engineArmed={true}
        audioEnabled={audioEnabled}
        onToggleAudio={() => setAudioEnabled(!audioEnabled)}
      />

      {/* 2. Marquee Ticker */}
      <TickerTape
        items={tickerItems}
        onSelectSymbol={(sym) => {
          const found = slots.find((s) => s.symbol === sym);
          if (found) setSelectedSlotId(found.slot_id);
        }}
      />

      {/* 3. Financial KPI Strip */}
      <KpiSummaryStrip
        totalAum={totalAum}
        aumPct={cumReturnPct}
        investedValue={investedValue}
        cashBuffer={cashBuffer}
        activeSlotsCount={slots.filter((s) => s.symbol).length}
        winRatePct={winRatePct}
        totalTrades={totalClosedTrades}
        quarantineCount={Object.keys(quarantineList).length}
        daysPnl={daysPnl}
        daysPnlPct={daysPnlPct}
        realisedPnl={realisedPnl}
        todayRealisedPnl={todayRealisedPnl}
        unrealisedPnl={unrealisedPnl}
        unrealisedPnlPct={unrealisedPnlPct}
      />

      {/* 4. Function Hotkeys Navigation & Account Switcher */}
      <nav className="bg-[#111620] border-b border-[#212936] px-3 py-1 flex items-center justify-between text-xs overflow-x-auto">
        <div className="flex items-center gap-1 font-mono">
          <button
            onClick={() => setActiveTab('dashboard')}
            className={`px-2.5 py-1 rounded-sm border font-bold transition-colors ${
              activeTab === 'dashboard'
                ? 'bg-[#ff9900] text-black border-[#ff9900]'
                : 'bg-[#161d27] text-gray-300 border-[#263140] hover:text-white'
            }`}
          >
            &lt;F1&gt; TERMINAL MATRIX
          </button>
          <button
            onClick={() => setActiveTab('slots')}
            className={`px-2.5 py-1 rounded-sm border font-bold transition-colors ${
              activeTab === 'slots'
                ? 'bg-[#ff9900] text-black border-[#ff9900]'
                : 'bg-[#161d27] text-gray-300 border-[#263140] hover:text-white'
            }`}
          >
            &lt;F2&gt; 15-SLOT TRANCHES
          </button>
          <button
            onClick={() => setActiveTab('equity')}
            className={`px-2.5 py-1 rounded-sm border font-bold transition-colors ${
              activeTab === 'equity'
                ? 'bg-[#00ff66] text-black border-[#00ff66]'
                : 'bg-[#161d27] text-[#00ff66] border-[#263140] hover:text-white'
            }`}
          >
            &lt;F3&gt; OOS EQUITY CURVE
          </button>
          <button
            onClick={() => setActiveTab('dual')}
            className={`px-2.5 py-1 rounded-sm border font-bold transition-colors ${
              activeTab === 'dual'
                ? 'bg-[#ff9900] text-black border-[#ff9900]'
                : 'bg-[#161d27] text-gray-300 border-[#263140] hover:text-white'
            }`}
          >
            &lt;F4&gt; DUAL ACCOUNTS &amp; LEDGER
          </button>
          <button
            onClick={() => setActiveTab('tft')}
            className={`px-2.5 py-1 rounded-sm border font-bold transition-colors ${
              activeTab === 'tft'
                ? 'bg-[#ff9900] text-black border-[#ff9900]'
                : 'bg-[#161d27] text-gray-300 border-[#263140] hover:text-white'
            }`}
          >
            &lt;F5&gt; TFT QUANTILE ALPHA
          </button>
          <button
            onClick={() => setActiveTab('blotter')}
            className={`px-2.5 py-1 rounded-sm border font-bold transition-colors ${
              activeTab === 'blotter'
                ? 'bg-[#ff9900] text-black border-[#ff9900]'
                : 'bg-[#161d27] text-gray-300 border-[#263140] hover:text-white'
            }`}
          >
            &lt;F6&gt; ORDER BLOTTER
          </button>
        </div>

        {/* Dual Account Switcher Pills */}
        <div className="flex items-center gap-1.5 ml-auto text-xs font-mono">
          <span className="text-gray-400 text-[10px] uppercase font-semibold">ACTIVE ACC:</span>
          <button
            onClick={() => setSelectedAccount(1)}
            className={`px-2 py-0.5 rounded text-[11px] font-bold transition-colors ${
              selectedAccount === 1
                ? 'bg-[#00e5ff] text-black border border-[#00e5ff]'
                : 'bg-[#161d27] text-gray-400 border border-[#263140] hover:text-white'
            }`}
          >
            ACC 1 (5Y)
          </button>
          <button
            onClick={() => setSelectedAccount(2)}
            className={`px-2 py-0.5 rounded text-[11px] font-bold transition-colors ${
              selectedAccount === 2
                ? 'bg-[#00ff66] text-black border border-[#00ff66]'
                : 'bg-[#161d27] text-gray-400 border border-[#263140] hover:text-white'
            }`}
          >
            ACC 2 (10Y)
          </button>
        </div>
      </nav>

      {/* 5. Main Tab Content */}
      <main className="flex-1 p-2 space-y-2 bg-[#040609]">
        {activeTab === 'dashboard' && (
          <div className="grid grid-cols-12 gap-2">
            {/* Chart (7 cols) */}
            <div className="col-span-12 lg:col-span-7">
              <RechartsFinancialChart
                mode={chartMode}
                onSetMode={setChartMode}
                symbol={activeSlot.symbol || (selectedAccount === 1 ? 'NSE:EMUDHRA-EQ' : 'NSE:INDOTHAI-EQ')}
                slotPriceData={slotPriceData}
                equityData={equityData}
                tftFanData={tftFanData}
                stopPrice={activeSlot.stop_price}
                targetPrice={
                  activeSlot.entry_price
                    ? Number((activeSlot.entry_price * 1.06).toFixed(2))
                    : undefined
                }
                entryPrice={activeSlot.entry_price}
                ltp={activeSlot.ltp}
                pnlPct={activeSlot.pnl_pct}
                holdingBar={activeSlot.holding_bar}
                shares={activeSlot.current_shares || 1}
                lastTickTime={lastTickTime}
                onRatchetStop={() => handleRatchetStop(activeSlot.slot_id)}
                onHarvestFifty={handleHarvestFifty}
                onEmergencyClose={() => handleEmergencyClose(activeSlot.slot_id)}
              />
            </div>

            {/* Tranches Monitor (5 cols) */}
            <div className="col-span-12 lg:col-span-5">
              <TrancheMatrix
                slots={slots}
                selectedSlotId={activeSlot.slot_id}
                onSelectSlot={handleSelectSlot}
                onRatchetStop={handleRatchetStop}
                onEmergencyClose={handleEmergencyClose}
              />
            </div>

            {/* Order Blotter (7 cols) */}
            <div className="col-span-12 lg:col-span-7">
              <OrderBlotter orders={orders} onSimulateFill={handleSimulateFill} />
            </div>

            {/* Dual Account Comparator (5 cols) */}
            <div className="col-span-12 lg:col-span-5">
              <DualAccountComparator
                selectedAccount={selectedAccount}
                onSelectAccount={setSelectedAccount}
                account1={account1Bundle}
                account2={account2Bundle}
              />
            </div>
          </div>
        )}

        {/* Dedicated Equity Curve View */}
        {activeTab === 'equity' && (
          <div className="p-1">
            <PortfolioEquityCurve
              equityCurve={activeBundle.equityCurve}
              selectedAccount={selectedAccount}
            />
          </div>
        )}

        {activeTab === 'slots' && (
          <div className="p-2">
            <TrancheMatrix
              slots={slots}
              selectedSlotId={activeSlot.slot_id}
              onSelectSlot={handleSelectSlot}
              onRatchetStop={handleRatchetStop}
              onEmergencyClose={handleEmergencyClose}
            />
          </div>
        )}

        {activeTab === 'dual' && (
          <div className="p-2">
            <DualAccountComparator
              selectedAccount={selectedAccount}
              onSelectAccount={setSelectedAccount}
              account1={account1Bundle}
              account2={account2Bundle}
            />
          </div>
        )}

        {activeTab === 'tft' && (
          <div className="p-2">
            <TftQuantileMatrix candidates={candidates} />
          </div>
        )}

        {activeTab === 'blotter' && (
          <div className="p-2">
            <OrderBlotter orders={orders} onSimulateFill={handleSimulateFill} />
          </div>
        )}
      </main>

      {/* 6. Bloomberg Command Line */}
      <TerminalCommandLine
        onExecuteCommand={handleExecuteCommand}
        onSwitchTab={setActiveTab}
      />
    </div>
  );
};

export default App;
