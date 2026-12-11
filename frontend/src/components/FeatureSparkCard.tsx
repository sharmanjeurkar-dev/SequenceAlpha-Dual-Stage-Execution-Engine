import React, { useEffect, useState } from 'react';
import type { FeatureMetric } from '../types/telemetry';
import { formatFeatureValue } from '../utils/format';

interface FeatureSparkCardProps {
  feature: FeatureMetric;
}

export const FeatureSparkCard: React.FC<FeatureSparkCardProps> = ({ feature }) => {
  const [expanded, setExpanded] = useState(false);
  const [panBack, setPanBack] = useState(0);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  useEffect(() => {
    if (!expanded) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setExpanded(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [expanded]);

  const pts = feature.series || [];
  const winLen = expanded ? Math.min(pts.length, 65) : Math.min(pts.length, 45);
  const maxPan = Math.max(0, pts.length - winLen);
  const clampedPan = expanded ? Math.min(panBack, maxPan) : 0;
  const sliceEnd = pts.length - clampedPan;
  const sliceStart = Math.max(0, sliceEnd - winLen);
  const visible = pts.slice(sliceStart, sliceEnd);

  const hoveredPoint =
    hoverIdx !== null && visible[hoverIdx] ? visible[hoverIdx] : null;
  const displayValue = hoveredPoint ? hoveredPoint.value : feature.latest;

  const handlePointer = (e: React.PointerEvent<HTMLDivElement>) => {
    if (visible.length < 2) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(rect.width, 1)));
    setHoverIdx(Math.round(ratio * (visible.length - 1)));
  };

  const renderInteractiveChart = (height: number, showGrid: boolean) => {
    if (visible.length < 2) {
      return (
        <div className="h-full flex items-center justify-center text-xs text-[var(--text-muted)]">
          Insufficient series history
        </div>
      );
    }

    const vals = visible.map((p) => p.value);
    let minV = Math.min(...vals);
    let maxV = Math.max(...vals);
    if (Math.abs(maxV - minV) < 1e-8) {
      minV -= 1;
      maxV += 1;
    }

    const w = 320;
    const h = height;
    const padX = showGrid ? 8 : 4;
    const padY = showGrid ? 10 : 6;
    const plotW = w - padX * 2;
    const plotH = h - padY * 2;

    const xOf = (idx: number) => padX + (idx / (visible.length - 1)) * plotW;
    const yOf = (v: number) => padY + plotH - ((v - minV) / (maxV - minV)) * plotH;

    const coords = visible.map((p, idx) => `${xOf(idx).toFixed(1)},${yOf(p.value).toFixed(1)}`);

    const zeroInBounds = minV < 0 && maxV > 0;
    const zeroY = zeroInBounds ? yOf(0) : null;

    const hx = hoverIdx !== null && visible[hoverIdx] ? xOf(hoverIdx) : null;
    const hy = hoverIdx !== null && visible[hoverIdx] ? yOf(visible[hoverIdx].value) : null;
    const hxPct = hx !== null ? (hx / w) * 100 : null;
    const hyPct = hy !== null ? (hy / h) * 100 : null;

    return (
      <div
        onPointerMove={handlePointer}
        onPointerDown={handlePointer}
        onPointerLeave={() => setHoverIdx(null)}
        className="relative w-full h-full cursor-crosshair select-none"
      >
        <svg
          viewBox={`0 0 ${w} ${h}`}
          preserveAspectRatio="none"
          className="w-full h-full block"
          aria-hidden="true"
        >
          {showGrid && (
            <>
              <line x1={padX} y1={padY} x2={w - padX} y2={padY} stroke="#E4E3DE" strokeWidth="1" />
              <line x1={padX} y1={h / 2} x2={w - padX} y2={h / 2} stroke="#E4E3DE" strokeWidth="1" />
              <line
                x1={padX}
                y1={h - padY}
                x2={w - padX}
                y2={h - padY}
                stroke="#E4E3DE"
                strokeWidth="1"
              />
            </>
          )}
          {zeroY !== null && (
            <line
              x1={padX}
              y1={zeroY}
              x2={w - padX}
              y2={zeroY}
              stroke="#C9C7BF"
              strokeDasharray="3 3"
              strokeWidth="1"
            />
          )}
          <polyline
            fill="none"
            stroke="#141413"
            strokeWidth={showGrid ? '1.8' : '1.5'}
            points={coords.join(' ')}
          />
          {hx !== null && hy !== null && (
            <>
              <line
                x1={hx}
                y1={0}
                x2={hx}
                y2={h}
                stroke="#575652"
                strokeDasharray="2 2"
                strokeWidth="1"
              />
              <line
                x1={0}
                y1={hy}
                x2={w}
                y2={hy}
                stroke="#575652"
                strokeDasharray="2 2"
                strokeWidth="1"
              />
            </>
          )}
        </svg>

        {/* TradingView-style active dot + value/date badge on hover */}
        {hoveredPoint && hxPct !== null && hyPct !== null && (
          <>
            <span
              style={{
                left: `${hxPct}%`,
                top: `${hyPct}%`,
              }}
              className="pointer-events-none absolute -translate-x-1/2 -translate-y-1/2 w-2 h-2 rounded-full bg-[var(--accent-signal)] border border-white"
            />
            <div
              style={{
                left: hxPct > 55 ? '6px' : 'auto',
                right: hxPct > 55 ? 'auto' : '6px',
                top: '4px',
              }}
              className="pointer-events-none absolute px-1.5 py-0.5 rounded-[3px] bg-[var(--accent-primary)] text-[var(--text-inverse)] tabular-mono text-xs leading-tight"
            >
              {formatFeatureValue(hoveredPoint.value, feature.format)} · {hoveredPoint.time}
            </div>
          </>
        )}
      </div>
    );
  };

  return (
    <div
      className={`surface-card p-3 transition-all duration-200 ${
        expanded ? 'sm:col-span-2 lg:col-span-2 border-[var(--border-control)]' : ''
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="text-xs font-semibold text-[var(--text-primary)] leading-snug">
            {feature.label}
          </div>
          {feature.subtitle && (
            <div className="text-xs text-[var(--text-muted)] leading-snug mt-0.5 line-clamp-2">
              {feature.subtitle}
            </div>
          )}
        </div>
        <div className="text-right shrink-0">
          <div className="tabular-mono text-sm font-semibold text-[var(--text-primary)]">
            {formatFeatureValue(displayValue, feature.format)}
          </div>
          <button
            type="button"
            aria-expanded={expanded}
            onClick={() => {
              setExpanded((v) => !v);
              setPanBack(0);
              setHoverIdx(null);
            }}
            className="text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] underline underline-offset-2"
          >
            {expanded ? 'Collapse' : 'Expand'}
          </button>
        </div>
      </div>

      <div
        style={{ height: expanded ? '164px' : '58px' }}
        className="mt-2 w-full expand-transition bg-[var(--bg-canvas)] border border-[var(--border-subtle)] rounded-[4px] overflow-hidden"
      >
        {renderInteractiveChart(expanded ? 164 : 58, expanded)}
      </div>

      {expanded && visible.length >= 2 && (
        <div className="mt-2 pt-2 border-t border-[var(--border-subtle)] space-y-2 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 tabular-mono text-[var(--text-secondary)]">
            <span>
              Range: {formatFeatureValue(Math.min(...visible.map((p) => p.value)), feature.format)} to{' '}
              {formatFeatureValue(Math.max(...visible.map((p) => p.value)), feature.format)}
            </span>
            <span>
              {visible[0].time} to {visible[visible.length - 1].time}
            </span>
          </div>
          {maxPan > 0 && (
            <div className="flex items-center gap-2">
              <label
                htmlFor={`feat-pan-${feature.key}`}
                className="text-[var(--text-secondary)] shrink-0"
              >
                Scroll history:
              </label>
              <input
                id={`feat-pan-${feature.key}`}
                type="range"
                min={0}
                max={maxPan}
                value={maxPan - clampedPan}
                onChange={(e) => setPanBack(maxPan - Number(e.target.value))}
                className="flex-1 accent-[#18181B]"
              />
            </div>
          )}
        </div>
      )}
    </div>
  );
};
