import React, { useEffect, useState } from 'react';
import type { FeatureMetric } from '../types/telemetry';
import { formatFeatureValue } from '../utils/format';

interface FeatureSparkCardProps {
  feature: FeatureMetric;
}

export const FeatureSparkCard: React.FC<FeatureSparkCardProps> = ({ feature }) => {
  const [expanded, setExpanded] = useState(false);
  const [panBack, setPanBack] = useState(0);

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

  const renderSvg = (height: number, showGrid: boolean) => {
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
    const pad = showGrid ? 10 : 4;
    const plotW = w - pad * 2;
    const plotH = h - pad * 2;

    const coords = visible.map((p, idx) => {
      const x = pad + (idx / (visible.length - 1)) * plotW;
      const y = pad + plotH - ((p.value - minV) / (maxV - minV)) * plotH;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });

    const zeroInBounds = minV < 0 && maxV > 0;
    const zeroY = zeroInBounds ? pad + plotH - ((0 - minV) / (maxV - minV)) * plotH : null;

    return (
      <svg
        viewBox={`0 0 ${w} ${h}`}
        preserveAspectRatio="none"
        className="w-full h-full block"
        aria-hidden="true"
      >
        {showGrid && (
          <>
            <line x1={pad} y1={pad} x2={w - pad} y2={pad} stroke="#E4E3DE" strokeWidth="1" />
            <line x1={pad} y1={h / 2} x2={w - pad} y2={h / 2} stroke="#E4E3DE" strokeWidth="1" />
            <line x1={pad} y1={h - pad} x2={w - pad} y2={h - pad} stroke="#E4E3DE" strokeWidth="1" />
          </>
        )}
        {zeroY !== null && (
          <line
            x1={pad}
            y1={zeroY}
            x2={w - pad}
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
      </svg>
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
            {formatFeatureValue(feature.latest, feature.format)}
          </div>
          <button
            type="button"
            aria-expanded={expanded}
            onClick={() => {
              setExpanded((v) => !v);
              setPanBack(0);
            }}
            className="text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)] underline underline-offset-2"
          >
            {expanded ? 'Collapse' : 'Expand'}
          </button>
        </div>
      </div>

      <div
        style={{ height: expanded ? '156px' : '52px' }}
        className="mt-2 w-full expand-transition bg-[var(--bg-canvas)] border border-[var(--border-subtle)] rounded-[4px] overflow-hidden"
      >
        {renderSvg(expanded ? 156 : 52, expanded)}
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
