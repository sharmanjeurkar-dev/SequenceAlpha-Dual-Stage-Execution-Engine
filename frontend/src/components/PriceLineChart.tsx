import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ChartReferenceMarker, PriceBar } from '../types/telemetry';
import { formatInr, formatPct } from '../utils/format';

interface PriceLineChartProps {
  symbol: string;
  bars: PriceBar[];
  isLiveFeed: boolean;
  markers?: ChartReferenceMarker[];
  compactHeight?: number;
  expandedHeight?: number;
  allowExpand?: boolean;
  defaultExpanded?: boolean;
  timeframeLabel?: string;
  headerActions?: React.ReactNode;
  onExpandChange?: (expanded: boolean) => void;
}

export const PriceLineChart: React.FC<PriceLineChartProps> = ({
  symbol,
  bars,
  isLiveFeed,
  markers = [],
  compactHeight = 230,
  expandedHeight = 370,
  allowExpand = true,
  defaultExpanded = false,
  timeframeLabel,
  headerActions,
  onExpandChange,
}) => {
  const [expanded, setExpanded] = useState<boolean>(defaultExpanded);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [windowSize, setWindowSize] = useState<number>(64);
  const [endOffset, setEndOffset] = useState<number>(0); // 0 = latest bar

  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const padLRef = useRef<number>(72);
  const pulsePhaseRef = useRef<number>(0);
  const animIdRef = useRef<number | null>(null);
  const cursorRef = useRef<{ x: number; y: number } | null>(null);
  const hoverIdxRef = useRef<number | null>(null);
  const hoverRafRef = useRef<number | null>(null);

  useEffect(() => {
    setEndOffset(0);
    hoverIdxRef.current = null;
    cursorRef.current = null;
    setHoverIdx(null);
  }, [symbol, bars.length]);

  useEffect(() => {
    if (!expanded) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setExpanded(false);
        onExpandChange?.(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [expanded, onExpandChange]);

  const toggleExpand = () => {
    const next = !expanded;
    setExpanded(next);
    if (!next) {
      setEndOffset(0);
    }
    onExpandChange?.(next);
  };

  const effectiveWindow = useMemo(() => {
    if (!expanded) return Math.min(bars.length, 56);
    return Math.min(bars.length, Math.max(20, windowSize));
  }, [bars.length, expanded, windowSize]);

  const maxPanBack = Math.max(0, bars.length - effectiveWindow);
  const clampedEndOffset = Math.min(endOffset, maxPanBack);

  const visibleSlice = useMemo(() => {
    if (bars.length === 0) return { items: [] as PriceBar[], startIdx: 0 };
    const endIdx = bars.length - clampedEndOffset;
    const startIdx = Math.max(0, endIdx - effectiveWindow);
    return {
      items: bars.slice(startIdx, endIdx),
      startIdx,
    };
  }, [bars, clampedEndOffset, effectiveWindow]);

  const isViewingLatest = clampedEndOffset === 0;

  // Horizontal anchor ratio for the latest point:
  // Compact: 0.93 (right-most corner with clean margin)
  // Expanded at latest: 0.68 (strictly > 40% floor and well short of 90% end)
  // Expanded while panned into historical bars: 0.96 (full width history inspection)
  const plotRightAnchorRatio = !expanded ? 0.93 : isViewingLatest ? 0.68 : 0.96;

  const drawChart = useCallback(() => {
    const canvas = canvasRef.current;
    const container = containerRef.current;
    if (!canvas || !container) return;
    const rect = container.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    const dpr = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(rect.width * dpr) || canvas.height !== Math.round(rect.height * dpr)) {
      canvas.width = Math.round(rect.width * dpr);
      canvas.height = Math.round(rect.height * dpr);
    }
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    ctx.save();
    ctx.scale(dpr, dpr);
    const w = rect.width;
    const h = rect.height;

    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = '#FFFFFF';
    ctx.fillRect(0, 0, w, h);

    const pts = visibleSlice.items;
    if (pts.length < 2) {
      ctx.restore();
      return;
    }

    const prices = pts.map((p) => p.price);
    let minP = Math.min(...prices);
    let maxP = Math.max(...prices);

    // Include Entry/Exit marker prices in Y scale if within reasonable range (22%)
    const midP = (minP + maxP) / 2 || 1;
    markers.forEach((m) => {
      if (m.price > 0 && Math.abs(m.price - midP) / midP <= 0.22) {
        minP = Math.min(minP, m.price);
        maxP = Math.max(maxP, m.price);
      }
    });

    const padY = Math.max((maxP - minP) * 0.12, midP * 0.006);
    minP -= padY;
    maxP += padY;
    const spanY = Math.max(maxP - minP, 0.01);

    const fmtAxisPrice = (val: number) =>
      val >= 100000
        ? `₹${Math.round(val).toLocaleString('en-IN')}`
        : `₹${val.toFixed(val >= 1000 ? 0 : 1)}`;

    ctx.font = '12px "JetBrains Mono", monospace';
    const maxAxisLabelW = Math.max(
      ctx.measureText(fmtAxisPrice(maxP)).width,
      ctx.measureText(fmtAxisPrice(minP)).width
    );
    const padL = Math.max(68, Math.ceil(maxAxisLabelW) + 14);
    padLRef.current = padL;
    const padR = 18;
    const padT = 18;
    const padB = 28;
    const plotW = Math.max(40, w - padL - padR);
    const plotH = Math.max(40, h - padT - padB);

    const yOf = (val: number) => padT + plotH - ((val - minP) / spanY) * plotH;
    const seriesSpanW = plotW * plotRightAnchorRatio;
    const xOf = (idx: number) =>
      padL + (pts.length === 1 ? seriesSpanW : (idx / (pts.length - 1)) * seriesSpanW);

    // 1. STRICT HORIZONTAL & VERTICAL GRIDLINES
    const hRows = expanded ? 6 : 4;
    const vCols = expanded ? 8 : 5;
    ctx.strokeStyle = '#E4E3DE';
    ctx.lineWidth = 1;

    for (let r = 0; r <= hRows; r++) {
      const y = Math.round(padT + (plotH / hRows) * r) + 0.5;
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(padL + plotW, y);
      ctx.stroke();

      const priceLbl = maxP - (spanY / hRows) * r;
      ctx.fillStyle = '#6B6963';
      ctx.font = '12px "JetBrains Mono", monospace';
      ctx.textAlign = 'right';
      ctx.fillText(fmtAxisPrice(priceLbl), padL - 6, y + 4);
    }

    for (let c = 0; c <= vCols; c++) {
      const x = Math.round(padL + (plotW / vCols) * c) + 0.5;
      ctx.beginPath();
      ctx.moveTo(x, padT);
      ctx.lineTo(x, padT + plotH);
      ctx.stroke();
    }

    // X-axis time labels along the active series span (2 intervals on compact prevents label collision)
    const xTickCount = expanded ? 5 : 2;
    ctx.fillStyle = '#6B6963';
    ctx.font = '12px "JetBrains Mono", monospace';
    for (let i = 0; i <= xTickCount; i++) {
      const idx = Math.min(pts.length - 1, Math.round((i / xTickCount) * (pts.length - 1)));
      const x = xOf(idx);
      ctx.textAlign = i === 0 ? 'left' : i === xTickCount && !expanded ? 'right' : 'center';
      const lbl = pts[idx].shortTime || pts[idx].time;
      ctx.fillText(lbl, x, padT + plotH + 17);
    }

    // 2. FAINT DASHED HORIZONTAL & VERTICAL ENTRY / EXIT / STOP / TARGET LINES
    const visibleMarkers = markers
      .filter((m) => m.price >= minP && m.price <= maxP)
      .slice(0, expanded ? 8 : 4)
      .map((m) => ({ ...m, my: Math.round(yOf(m.price)) + 0.5 }))
      .sort((a, b) => a.my - b.my);

    const deferredLabels: Array<{ label: string; labelY: number; textCol: string }> = [];
    const occupiedLabelYs: number[] = [];
    visibleMarkers.forEach((m) => {
      const my = m.my;

      let stroke = 'rgba(20, 20, 19, 0.30)';
      let textCol = '#575652';
      if (m.type === 'STOP') {
        stroke = 'rgba(197, 48, 48, 0.32)';
        textCol = '#C53030';
      } else if (m.type === 'TARGET_1') {
        stroke = 'rgba(30, 126, 72, 0.32)';
        textCol = '#1E7E48';
      } else if (m.type === 'EXIT') {
        stroke = 'rgba(143, 81, 6, 0.38)';
        textCol = '#8F5106';
      }

      ctx.save();
      ctx.strokeStyle = stroke;
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(padL, my);
      ctx.lineTo(padL + plotW, my);
      ctx.stroke();

      // Match vertical dashed line if marker date falls inside visible bars
      if (m.date && (m.type === 'ENTRY' || m.type === 'EXIT')) {
        const matchIdx = pts.findIndex(
          (b) => b.time.startsWith(m.date) || (b.shortTime && m.date.endsWith(b.shortTime.slice(0, 2)))
        );
        if (matchIdx >= 0) {
          const mx = Math.round(xOf(matchIdx)) + 0.5;
          ctx.beginPath();
          ctx.moveTo(mx, padT);
          ctx.lineTo(mx, padT + plotH);
          ctx.stroke();
        }
      }
      ctx.restore();

      // De-collide vertical label positions by at least 15px; paint after price line
      let labelY = Math.max(padT + 11, my - 4);
      while (occupiedLabelYs.some((uy) => Math.abs(uy - labelY) < 15)) {
        labelY += 15;
      }
      if (labelY <= padT + plotH - 3) {
        occupiedLabelYs.push(labelY);
        deferredLabels.push({ label: m.label, labelY, textCol });
      }
    });

    // 3. SUBTLE AREA WASH + CRISP PRICE LINE
    const lastIdx = pts.length - 1;
    const lastX = xOf(lastIdx);
    const lastY = yOf(pts[lastIdx].price);

    ctx.beginPath();
    pts.forEach((pt, idx) => {
      const x = xOf(idx);
      const y = yOf(pt.price);
      if (idx === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.lineTo(lastX, padT + plotH);
    ctx.lineTo(xOf(0), padT + plotH);
    ctx.closePath();
    ctx.fillStyle = 'rgba(20, 20, 19, 0.035)';
    ctx.fill();

    ctx.beginPath();
    pts.forEach((pt, idx) => {
      const x = xOf(idx);
      const y = yOf(pt.price);
      if (idx === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = '#141413';
    ctx.lineWidth = 1.85;
    ctx.lineJoin = 'round';
    ctx.stroke();

    // Paint marker label pills above the price stroke so text stays unobstructed
    ctx.font = '12px "JetBrains Mono", monospace';
    deferredLabels.forEach(({ label, labelY, textCol }) => {
      const tw = ctx.measureText(label).width;
      ctx.fillStyle = 'rgba(255, 255, 255, 0.92)';
      ctx.fillRect(padL + plotW - tw - 8, labelY - 11, tw + 6, 14);
      ctx.fillStyle = textCol;
      ctx.textAlign = 'right';
      ctx.fillText(label, padL + plotW - 4, labelY);
    });

    // 4. ENDPOINT DOT (PULSING WHEN LIVE & AT LATEST; SOLID STATIC WHEN OFFLINE/CLOSED)
    if (isViewingLatest) {
      const prefersReduced =
        typeof window !== 'undefined' &&
        window.matchMedia &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches;

      if (isLiveFeed && !prefersReduced) {
        const phase = (pulsePhaseRef.current % 75) / 75;
        ctx.beginPath();
        ctx.arc(lastX, lastY, 4 + phase * 10, 0, Math.PI * 2);
        ctx.fillStyle = `rgba(30, 126, 72, ${(1 - phase) * 0.34})`;
        ctx.fill();
      }

      ctx.beginPath();
      ctx.arc(lastX, lastY, 4, 0, Math.PI * 2);
      ctx.fillStyle = isLiveFeed ? '#1E7E48' : '#141413';
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = '#FFFFFF';
      ctx.stroke();

      // Current price callout right of the live dot in expanded view
      if (expanded) {
        ctx.fillStyle = '#141413';
        ctx.font = '600 12px "JetBrains Mono", monospace';
        ctx.textAlign = 'left';
        ctx.fillText(`₹${pts[lastIdx].price.toFixed(2)}`, lastX + 9, lastY + 4);
      }
    }

    // 5. SMOOTH FREE-FLOATING TRADINGVIEW CROSSHAIR + AXIS PRICE/TIME BADGES + OHLCV TOOLTIP
    const activeHoverIdx = hoverIdxRef.current;
    const rawCursor = cursorRef.current;
    if (activeHoverIdx !== null && activeHoverIdx >= 0 && activeHoverIdx < pts.length && rawCursor !== null) {
      const hBar = pts[activeHoverIdx];
      const ptX = xOf(activeHoverIdx);
      const ptY = yOf(hBar.price);
      const cx = Math.max(padL, Math.min(padL + plotW, rawCursor.x));
      const cy = Math.max(padT, Math.min(padT + plotH, rawCursor.y));
      const drawX = Math.round(cx) + 0.5;
      const drawY = Math.round(cy) + 0.5;
      const cursorPrice = maxP - ((cy - padT) / plotH) * spanY;

      ctx.save();
      ctx.strokeStyle = 'rgba(20, 20, 19, 0.45)';
      ctx.setLineDash([3, 3]);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(drawX, padT);
      ctx.lineTo(drawX, padT + plotH);
      ctx.moveTo(padL, drawY);
      ctx.lineTo(padL + plotW, drawY);
      ctx.stroke();
      ctx.restore();

      // Active bar marker on the price line
      ctx.beginPath();
      ctx.arc(ptX, ptY, 4, 0, Math.PI * 2);
      ctx.fillStyle = '#D94E28';
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = '#FFFFFF';
      ctx.stroke();

      // Y-axis TradingView Price Tag (smoothly tracks cursor Y price)
      const yPriceText = formatInr(cursorPrice, cursorPrice >= 10000 ? 0 : 2);
      ctx.font = '600 12px "JetBrains Mono", monospace';
      const yTagW = Math.min(padL - 2, Math.max(54, ctx.measureText(yPriceText).width + 10));
      const yTagH = 20;
      const yTagTop = Math.max(padT, Math.min(padT + plotH - yTagH, cy - yTagH / 2));
      ctx.fillStyle = '#18181B';
      ctx.fillRect(padL - yTagW - 2, yTagTop, yTagW, yTagH);
      ctx.fillStyle = '#FFFFFF';
      ctx.textAlign = 'right';
      ctx.fillText(yPriceText, padL - 6, yTagTop + 14);

      // X-axis TradingView Date/Time Tag (smoothly tracks cursor X)
      const xTimeText = hBar.time || hBar.shortTime || '';
      const xTagW = Math.max(66, ctx.measureText(xTimeText).width + 14);
      const xTagH = 20;
      const xTagLeft = Math.max(padL, Math.min(padL + plotW - xTagW, cx - xTagW / 2));
      const xTagTop = padT + plotH + 4;
      ctx.fillStyle = '#18181B';
      ctx.fillRect(xTagLeft, xTagTop, xTagW, xTagH);
      ctx.fillStyle = '#FFFFFF';
      ctx.textAlign = 'center';
      ctx.fillText(xTimeText, xTagLeft + xTagW / 2, xTagTop + 14);

      // Floating TradingView-style OHLCV / Delta Tooltip Card near cursor
      const prevBar = activeHoverIdx > 0 ? pts[activeHoverIdx - 1] : null;
      const barChgPct =
        prevBar && prevBar.price > 0
          ? ((hBar.price - prevBar.price) / prevBar.price) * 100
          : null;

      const lines: Array<{ text: string; color: string; bold?: boolean }> = [
        { text: hBar.time, color: '#6B6963' },
        {
          text: `${formatInr(hBar.price)}${
            barChgPct !== null ? `  ${formatPct(barChgPct)}` : ''
          }`,
          color: barChgPct !== null && barChgPct < 0 ? '#C53030' : '#141413',
          bold: true,
        },
      ];
      if (hBar.open !== undefined && hBar.high !== undefined && hBar.low !== undefined) {
        lines.push({
          text: `O ${hBar.open.toFixed(1)}  H ${hBar.high.toFixed(1)}  L ${hBar.low.toFixed(1)}`,
          color: '#575652',
        });
      }
      if (hBar.volume !== undefined && hBar.volume > 0) {
        lines.push({
          text: `Vol ${hBar.volume.toLocaleString('en-IN')}`,
          color: '#575652',
        });
      }

      ctx.font = '12px "JetBrains Mono", monospace';
      const boxW = Math.max(...lines.map((l) => ctx.measureText(l.text).width)) + 20;
      const boxH = lines.length * 17 + 12;
      const preferRight = cx + 14 + boxW <= padL + plotW;
      const boxX = preferRight ? cx + 14 : Math.max(padL + 6, cx - 14 - boxW);
      const boxY = Math.max(padT + 4, Math.min(padT + plotH - boxH - 4, cy - boxH / 2));

      ctx.save();
      ctx.shadowColor = 'rgba(20, 20, 19, 0.08)';
      ctx.shadowBlur = 10;
      ctx.shadowOffsetY = 3;
      ctx.fillStyle = '#FFFFFF';
      ctx.fillRect(boxX, boxY, boxW, boxH);
      ctx.restore();

      ctx.strokeStyle = '#C9C7BF';
      ctx.lineWidth = 1;
      ctx.strokeRect(boxX + 0.5, boxY + 0.5, boxW - 1, boxH - 1);

      lines.forEach((ln, li) => {
        ctx.font = `${ln.bold ? '600 ' : ''}12px "JetBrains Mono", monospace`;
        ctx.fillStyle = ln.color;
        ctx.textAlign = 'left';
        ctx.fillText(ln.text, boxX + 10, boxY + 18 + li * 17);
      });
    }

    ctx.restore();
  }, [expanded, isLiveFeed, isViewingLatest, markers, plotRightAnchorRatio, visibleSlice.items]);

  useEffect(() => {
    drawChart();
    const container = containerRef.current;
    if (!container || typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', drawChart);
      return () => window.removeEventListener('resize', drawChart);
    }
    const ro = new ResizeObserver(() => drawChart());
    ro.observe(container);
    return () => ro.disconnect();
  }, [drawChart]);

  useEffect(() => {
    if (!isLiveFeed || !isViewingLatest) {
      if (animIdRef.current !== null) {
        window.cancelAnimationFrame(animIdRef.current);
        animIdRef.current = null;
      }
      drawChart();
      return;
    }

    let active = true;
    const step = () => {
      if (!active) return;
      pulsePhaseRef.current += 1;
      drawChart();
      animIdRef.current = window.requestAnimationFrame(step);
    };
    animIdRef.current = window.requestAnimationFrame(step);

    return () => {
      active = false;
      if (animIdRef.current !== null) {
        window.cancelAnimationFrame(animIdRef.current);
        animIdRef.current = null;
      }
    };
  }, [drawChart, isLiveFeed, isViewingLatest]);

  useEffect(() => {
    return () => {
      if (hoverRafRef.current !== null) {
        window.cancelAnimationFrame(hoverRafRef.current);
      }
    };
  }, []);

  const scheduleHoverDraw = useCallback(() => {
    if (hoverRafRef.current !== null) return;
    hoverRafRef.current = window.requestAnimationFrame(() => {
      hoverRafRef.current = null;
      drawChart();
    });
  }, [drawChart]);

  const handlePointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current;
    const pts = visibleSlice.items;
    if (!canvas || pts.length < 2) return;
    const rect = canvas.getBoundingClientRect();
    const padL = padLRef.current;
    const padR = 18;
    const plotW = Math.max(40, rect.width - padL - padR);
    const seriesSpanW = plotW * plotRightAnchorRatio;
    const rawX = e.clientX - rect.left;
    const rawY = e.clientY - rect.top;
    const relX = rawX - padL;
    const ratio = Math.max(0, Math.min(1, relX / Math.max(seriesSpanW, 1)));
    const idx = Math.round(ratio * (pts.length - 1));
    cursorRef.current = { x: rawX, y: rawY };
    if (hoverIdxRef.current !== idx) {
      hoverIdxRef.current = idx;
      setHoverIdx(idx);
    }
    scheduleHoverDraw();
  };

  const handleWheel = (e: React.WheelEvent<HTMLCanvasElement>) => {
    if (!expanded || maxPanBack === 0) return;
    const delta = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
    if (Math.abs(delta) < 2) return;
    e.preventDefault();
    const stepBars = delta > 0 ? -3 : 3;
    setEndOffset((prev) => Math.max(0, Math.min(maxPanBack, prev + stepBars)));
  };

  const activeBar =
    hoverIdx !== null && visibleSlice.items[hoverIdx]
      ? visibleSlice.items[hoverIdx]
      : visibleSlice.items[visibleSlice.items.length - 1];

  const firstBar = visibleSlice.items[0];
  const periodChangePct =
    activeBar && firstBar && firstBar.price > 0
      ? ((activeBar.price - firstBar.price) / firstBar.price) * 100
      : null;

  if (bars.length === 0) {
    return (
      <div className="surface-card p-5 text-sm text-[var(--text-secondary)]">
        No price history available for {symbol}.
      </div>
    );
  }

  return (
    <div className="surface-card p-4 space-y-3">
      {/* Chart Top Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-baseline gap-2.5 min-w-0">
          <span className="text-xs font-medium text-[var(--text-muted)]">
            {timeframeLabel || 'Price Series'}
          </span>
          {activeBar && (
            <>
              <span className="tabular-mono text-sm font-semibold text-[var(--text-primary)]">
                {formatInr(activeBar.price)}
              </span>
              {periodChangePct !== null && (
                <span
                  className={`tabular-mono text-xs font-medium ${
                    periodChangePct >= 0
                      ? 'text-[var(--status-success)]'
                      : 'text-[var(--status-error)]'
                  }`}
                >
                  {formatPct(periodChangePct)}
                </span>
              )}
              <span className="tabular-mono text-xs text-[var(--text-muted)]">
                {activeBar.time}
              </span>
            </>
          )}
        </div>

        <div className="flex items-center gap-2">
          <span className="text-xs text-[var(--text-muted)]">
            {isLiveFeed ? 'Feed: Live' : 'Feed: Static'}
          </span>
          {headerActions}
          {allowExpand && (
            <button
              type="button"
              onClick={toggleExpand}
              aria-expanded={expanded}
              className="btn-secondary btn-compact"
            >
              {expanded ? 'Collapse' : 'Expand'}
            </button>
          )}
        </div>
      </div>

      {/* Animated Height Canvas Container */}
      <div
        ref={containerRef}
        style={{ height: expanded ? `${expandedHeight}px` : `${compactHeight}px` }}
        className="w-full expand-transition relative border border-[var(--border-subtle)] rounded-[4px] overflow-hidden bg-[var(--bg-surface)]"
      >
        <canvas
          ref={canvasRef}
          onPointerMove={handlePointerMove}
          onPointerDown={handlePointerMove}
          onPointerLeave={() => {
            cursorRef.current = null;
            hoverIdxRef.current = null;
            setHoverIdx(null);
            scheduleHoverDraw();
          }}
          onWheel={handleWheel}
          aria-label={`Price line chart for ${symbol}`}
          role="img"
          className="absolute inset-0 w-full h-full block cursor-crosshair"
        />
      </div>

      {/* Expanded History Scroll & Zoom Controls */}
      {expanded && bars.length > 20 && (
        <div className="flex flex-wrap items-center justify-between gap-3 pt-1 border-t border-[var(--border-subtle)] text-xs">
          <div className="flex items-center gap-2 flex-1 min-w-[220px]">
            <label htmlFor={`history-pan-${symbol}`} className="font-medium text-[var(--text-secondary)] shrink-0">
              History Scroll:
            </label>
            <input
              id={`history-pan-${symbol}`}
              type="range"
              min={0}
              max={maxPanBack}
              value={maxPanBack - clampedEndOffset}
              onChange={(e) => setEndOffset(maxPanBack - Number(e.target.value))}
              className="flex-1 accent-[#18181B]"
            />
            <span className="tabular-mono text-[var(--text-muted)] shrink-0">
              {visibleSlice.items[0]?.time} to{' '}
              {visibleSlice.items[visibleSlice.items.length - 1]?.time}
            </span>
          </div>

          <div className="flex items-center gap-2">
            <label htmlFor={`window-zoom-${symbol}`} className="text-[var(--text-secondary)]">
              Window:
            </label>
            <select
              id={`window-zoom-${symbol}`}
              value={windowSize}
              onChange={(e) => setWindowSize(Number(e.target.value))}
              className="h-7 px-2 rounded-[4px] border border-[var(--border-control)] bg-[var(--bg-surface)] text-xs tabular-mono"
            >
              <option value={36}>36 bars</option>
              <option value={64}>64 bars</option>
              <option value={120}>120 bars</option>
              <option value={240}>240 bars</option>
            </select>
            {!isViewingLatest && (
              <button
                type="button"
                onClick={() => setEndOffset(0)}
                className="btn-secondary btn-compact"
              >
                Latest
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
