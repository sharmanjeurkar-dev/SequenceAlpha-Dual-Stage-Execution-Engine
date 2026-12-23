import React, { useEffect, useRef, useState } from 'react';
import type { MonteCarloPayload } from '../types/telemetry';
import { formatInr } from '../utils/format';

interface MonteCarloCanvasProps {
  symbol: string;
  mcEntry?: MonteCarloPayload;
  mcExit?: MonteCarloPayload;
  isHeld: boolean;
}

interface SimulatedPath {
  points: Float32Array;
  metric: number; // min price for entry MC, terminal price for exit MC
  isCvar: boolean;
}

function createSeededRng(seedStr: string) {
  let h = 2166136261 >>> 0;
  for (let i = 0; i < seedStr.length; i++) {
    h ^= seedStr.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  let a = h >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export const MonteCarloCanvas: React.FC<MonteCarloCanvasProps> = ({
  symbol,
  mcEntry,
  mcExit,
  isHeld,
}) => {
  const [selectedMode, setSelectedMode] = useState<'entry' | 'exit'>(isHeld ? 'exit' : 'entry');
  const [renderedCount, setRenderedCount] = useState<number>(0);
  const [resizeTick, setResizeTick] = useState<number>(0);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const overlayCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const batchFrameRef = useRef<number | null>(null);
  const overlayCursorRef = useRef<{ x: number; y: number } | null>(null);
  const overlayRafRef = useRef<number | null>(null);
  const mcGeomRef = useRef<{
    steps: number;
    padL: number;
    padR: number;
    padT: number;
    padB: number;
    plotW: number;
    plotH: number;
    minY: number;
    maxY: number;
    stepLabels: string[];
    chosenPoints: number[];
    realizedPath: number[];
    pWait: number;
    cvar: number;
    fMean: number;
  } | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    let lastW = el.clientWidth;
    const ro = new ResizeObserver((entries) => {
      const nw = Math.round(entries[0]?.contentRect.width || 0);
      if (nw > 0 && Math.abs(nw - lastW) >= 4) {
        lastW = nw;
        setResizeTick((t) => t + 1);
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    if (isHeld && mcExit?.available) {
      setSelectedMode('exit');
    } else if (mcEntry?.available) {
      setSelectedMode('entry');
    } else if (mcExit?.available) {
      setSelectedMode('exit');
    }
  }, [symbol, isHeld, mcEntry?.available, mcExit?.available]);

  const activeMc = selectedMode === 'entry' ? mcEntry : mcExit;

  useEffect(() => {
    if (batchFrameRef.current !== null) {
      window.cancelAnimationFrame(batchFrameRef.current);
      batchFrameRef.current = null;
    }

    if (!activeMc || !activeMc.available) {
      setRenderedCount(0);
      return;
    }

    const canvas = canvasRef.current;
    const container = containerRef.current;
    if (!canvas || !container) return;
    const rect = container.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const w = rect.width;
    const h = rect.height;

    const N = activeMc.n_simulations || 10000;
    const steps = Math.max(2, activeMc.steps || 8);
    const startP = activeMc.start_price || 100;
    const mu = activeMc.mu || 0;
    const sigma = Math.max(activeMc.sigma || 0.004, 0.0005);
    const alpha = activeMc.alpha || (selectedMode === 'entry' ? 0.1 : 0.25);
    const K = Math.max(1, Math.floor(alpha * N));

    // Generate all 10,000 GBM paths (Float32Array keeps memory compact < 400KB)
    // and draw them in progressive main-thread batches of 1,250 paths/frame so UI stays 60fps.
    const rng = createSeededRng(`${symbol}:${selectedMode}:${startP}:${mu}:${sigma}`);
    const paths: SimulatedPath[] = new Array(N);
    const sampleStepVals: number[] = [];

    for (let i = 0; i < N; i++) {
      const arr = new Float32Array(steps + 1);
      arr[0] = startP;
      let cur = startP;
      let minP = startP;
      for (let s = 1; s <= steps; s++) {
        const u1 = Math.max(1e-7, rng());
        const u2 = rng();
        const z = Math.sqrt(-2.0 * Math.log(u1)) * Math.cos(2.0 * Math.PI * u2);
        cur = cur * Math.exp(mu + sigma * z);
        arr[s] = cur;
        if (cur < minP) minP = cur;
      }
      if (i % 10 === 0) {
        sampleStepVals.push(arr[steps], minP);
      }
      paths[i] = {
        points: arr,
        metric: selectedMode === 'entry' ? minP : arr[steps],
        isCvar: false,
      };
    }

    // Tag exact K CVaR tail paths matching monte_carlo.py
    // Also mark evenly stratified quantile trajectories (110 standard + 44 CVaR)
    // so concrete, crisp trajectory lines remain clearly visible on top of the 10k density envelope.
    const indices = Array.from({ length: N }, (_, idx) => idx);
    if (selectedMode === 'entry') {
      // Top K upside path minimums (sort descending)
      indices.sort((a, b) => paths[b].metric - paths[a].metric);
    } else {
      // Bottom K downside terminal prices (sort ascending)
      indices.sort((a, b) => paths[a].metric - paths[b].metric);
    }
    const concreteCvarSet = new Set<number>();
    const concreteStdSet = new Set<number>();
    const cvarStride = Math.max(1, Math.floor(K / 44));
    const stdCount = Math.max(1, N - K);
    const stdStride = Math.max(1, Math.floor(stdCount / 110));

    for (let j = 0; j < K; j++) {
      const pIdx = indices[j];
      paths[pIdx].isCvar = true;
      if (j % cvarStride === 0) {
        concreteCvarSet.add(pIdx);
      }
    }
    for (let j = K; j < N; j++) {
      const pIdx = indices[j];
      if ((j - K) % stdStride === 0) {
        concreteStdSet.add(pIdx);
      }
    }

    // Tight, accommodated Y-axis bounds (1st to 99th percentile + thresholds) so paths don't spread wildly
    sampleStepVals.sort((a, b) => a - b);
    const pLow = sampleStepVals[Math.floor(sampleStepVals.length * 0.01)] ?? startP * 0.97;
    const pHigh = sampleStepVals[Math.floor(sampleStepVals.length * 0.99)] ?? startP * 1.03;
    const pWait = activeMc.p_wait || startP;
    const cvarVal = activeMc.cvar || startP;

    let minY = Math.min(pLow, startP, pWait, cvarVal);
    let maxY = Math.max(pHigh, startP, pWait, cvarVal);
    if (activeMc.realized_path && activeMc.realized_path.length > 0) {
      minY = Math.min(minY, ...activeMc.realized_path);
      maxY = Math.max(maxY, ...activeMc.realized_path);
    }
    const padY = Math.max((maxY - minY) * 0.08, startP * 0.0025);
    minY -= padY;
    maxY += padY;
    const spanY = Math.max(maxY - minY, 0.01);

    const padL = 70;
    const padR = 16;
    const padT = 12;
    const padB = 26;
    const plotW = Math.max(40, w - padL - padR);
    const plotH = Math.max(40, h - padT - padB);

    const xOf = (s: number) => padL + (s / steps) * plotW;
    const yOf = (val: number) => {
      const clamped = Math.max(minY, Math.min(maxY, val));
      return padT + plotH - ((clamped - minY) / spanY) * plotH;
    };

    // Base grid & background
    ctx.fillStyle = '#FFFFFF';
    ctx.fillRect(0, 0, w, h);

    ctx.strokeStyle = '#E4E3DE';
    ctx.lineWidth = 1;
    for (let r = 0; r <= 3; r++) {
      const y = Math.round(padT + (plotH / 3) * r) + 0.5;
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(padL + plotW, y);
      ctx.stroke();

      const lbl = maxY - (spanY / 3) * r;
      ctx.fillStyle = '#6B6963';
      ctx.font = '12px "JetBrains Mono", monospace';
      ctx.textAlign = 'right';
      ctx.fillText(`₹${lbl.toFixed(lbl >= 1000 ? 0 : 1)}`, padL - 6, y + 3.5);
    }

    for (let c = 0; c <= steps; c++) {
      if (steps <= 10 || c % Math.ceil(steps / 6) === 0 || c === steps) {
        const x = Math.round(xOf(c)) + 0.5;
        ctx.beginPath();
        ctx.moveTo(x, padT);
        ctx.lineTo(x, padT + plotH);
        ctx.stroke();

        const stepLabel = activeMc.step_labels?.[c] ?? `t+${c}`;
        ctx.fillStyle = '#6B6963';
        ctx.font = '12px "JetBrains Mono", monospace';
        ctx.textAlign = c === 0 ? 'left' : c === steps ? 'right' : 'center';
        ctx.fillText(stepLabel, x, padT + plotH + 15);
      }
    }

    // Identify the single simulated path that best matches the validated / chosen trajectory
    const targetRef =
      activeMc.fill_price ||
      (activeMc.realized_path && activeMc.realized_path[activeMc.realized_path.length - 1]) ||
      pWait;
    let chosenPathIdx = 0;
    let bestDist = Infinity;
    const checkStep = Math.min(steps, Math.max(1, activeMc.chosen_offset || steps));
    for (let i = 0; i < N; i++) {
      const dist = Math.abs(paths[i].points[checkStep] - targetRef);
      if (dist < bestDist) {
        bestDist = dist;
        chosenPathIdx = i;
      }
    }

    mcGeomRef.current = {
      steps,
      padL,
      padR,
      padT,
      padB,
      plotW,
      plotH,
      minY,
      maxY,
      stepLabels: Array.from({ length: steps + 1 }, (_, s) => activeMc.step_labels?.[s] ?? `t+${s}`),
      chosenPoints: Array.from(paths[chosenPathIdx].points),
      realizedPath: activeMc.realized_path || [],
      pWait,
      cvar: cvarVal,
      fMean: activeMc.f_mean || startP,
    };

    // Progressive batched rendering of all 10,000 paths on main thread
    const BATCH_SIZE = 1250;
    let cursor = 0;

    const drawOverlays = () => {
      // P_wait horizontal threshold line
      const wy = Math.round(yOf(pWait)) + 0.5;
      ctx.save();
      ctx.strokeStyle = '#8F5106';
      ctx.lineWidth = 1.25;
      ctx.setLineDash([4, 3]);
      ctx.beginPath();
      ctx.moveTo(padL, wy);
      ctx.lineTo(padL + plotW, wy);
      ctx.stroke();
      ctx.restore();

      // Highlighted chosen / validated path out of the 10,000 simulations (white halo + bold green stroke)
      const chosen = paths[chosenPathIdx];
      ctx.save();
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      ctx.beginPath();
      for (let s = 0; s <= steps; s++) {
        const x = xOf(s);
        const y = yOf(chosen.points[s]);
        if (s === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.92)';
      ctx.lineWidth = 4.2;
      ctx.stroke();

      ctx.beginPath();
      for (let s = 0; s <= steps; s++) {
        const x = xOf(s);
        const y = yOf(chosen.points[s]);
        if (s === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.strokeStyle = '#1E7E48';
      ctx.lineWidth = 2.6;
      ctx.stroke();
      ctx.restore();

      // Realized market trajectory overlay if available
      if (activeMc.realized_path && activeMc.realized_path.length >= 2) {
        ctx.beginPath();
        const rLen = Math.min(activeMc.realized_path.length - 1, steps);
        for (let s = 0; s <= rLen; s++) {
          const x = xOf(s);
          const y = yOf(activeMc.realized_path[s]);
          if (s === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.strokeStyle = '#141413';
        ctx.lineWidth = 1.8;
        ctx.stroke();
      }

      // Paint P_wait label pill above path strokes so text remains crisp
      const pWaitLbl = `P_wait ₹${pWait.toFixed(2)}`;
      ctx.font = '600 12px "JetBrains Mono", monospace';
      const pwWidth = ctx.measureText(pWaitLbl).width;
      const pwY = Math.max(padT + 12, wy - 4);
      ctx.fillStyle = 'rgba(255, 255, 255, 0.90)';
      ctx.fillRect(padL + plotW - pwWidth - 8, pwY - 11, pwWidth + 6, 14);
      ctx.fillStyle = '#8F5106';
      ctx.textAlign = 'right';
      ctx.fillText(pWaitLbl, padL + plotW - 4, pwY);

      // Decision / validation anchor dot
      const markStep = Math.min(steps, Math.max(0, activeMc.chosen_offset ?? steps));
      const mx = xOf(markStep);
      const my = yOf(chosen.points[markStep]);
      ctx.beginPath();
      ctx.arc(mx, my, 4, 0, Math.PI * 2);
      ctx.fillStyle = '#1E7E48';
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = '#FFFFFF';
      ctx.stroke();
    };

    const renderBatch = () => {
      const end = Math.min(N, cursor + BATCH_SIZE);

      // 1. Subtle 10k manifold wash for non-highlighted paths in this batch
      ctx.beginPath();
      for (let i = cursor; i < end; i++) {
        if (paths[i].isCvar || concreteStdSet.has(i)) continue;
        const pts = paths[i].points;
        ctx.moveTo(xOf(0), yOf(pts[0]));
        for (let s = 1; s <= steps; s++) {
          ctx.lineTo(xOf(s), yOf(pts[s]));
        }
      }
      ctx.strokeStyle = 'rgba(138, 136, 130, 0.015)';
      ctx.lineWidth = 0.7;
      ctx.stroke();

      ctx.beginPath();
      for (let i = cursor; i < end; i++) {
        if (!paths[i].isCvar || concreteCvarSet.has(i)) continue;
        const pts = paths[i].points;
        ctx.moveTo(xOf(0), yOf(pts[0]));
        for (let s = 1; s <= steps; s++) {
          ctx.lineTo(xOf(s), yOf(pts[s]));
        }
      }
      ctx.strokeStyle = 'rgba(217, 78, 40, 0.025)';
      ctx.lineWidth = 0.75;
      ctx.stroke();

      // 2. Concrete, clearly visible stratified standard MC path lines in this batch
      ctx.beginPath();
      for (let i = cursor; i < end; i++) {
        if (!concreteStdSet.has(i)) continue;
        const pts = paths[i].points;
        ctx.moveTo(xOf(0), yOf(pts[0]));
        for (let s = 1; s <= steps; s++) {
          ctx.lineTo(xOf(s), yOf(pts[s]));
        }
      }
      ctx.strokeStyle = 'rgba(87, 86, 82, 0.36)';
      ctx.lineWidth = 1.15;
      ctx.stroke();

      // 3. Concrete, clearly visible stratified CVaR tail path lines in this batch
      ctx.beginPath();
      for (let i = cursor; i < end; i++) {
        if (!concreteCvarSet.has(i)) continue;
        const pts = paths[i].points;
        ctx.moveTo(xOf(0), yOf(pts[0]));
        for (let s = 1; s <= steps; s++) {
          ctx.lineTo(xOf(s), yOf(pts[s]));
        }
      }
      ctx.strokeStyle = 'rgba(217, 78, 40, 0.65)';
      ctx.lineWidth = 1.3;
      ctx.stroke();

      cursor = end;
      setRenderedCount(cursor);

      if (cursor < N) {
        batchFrameRef.current = window.requestAnimationFrame(renderBatch);
      } else {
        drawOverlays();
        batchFrameRef.current = null;
      }
    };

    batchFrameRef.current = window.requestAnimationFrame(renderBatch);

    return () => {
      if (batchFrameRef.current !== null) {
        window.cancelAnimationFrame(batchFrameRef.current);
        batchFrameRef.current = null;
      }
    };
  }, [activeMc, resizeTick, selectedMode, symbol]);

  // Draw smooth free-floating TradingView crosshair + axis price/step tags + tooltip on lightweight overlay canvas
  const drawOverlay = useRef<() => void>(() => {});
  drawOverlay.current = () => {
    const overlay = overlayCanvasRef.current;
    const container = containerRef.current;
    const geom = mcGeomRef.current;
    if (!overlay || !container) return;

    const rect = container.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    if (overlay.width !== Math.round(rect.width * dpr) || overlay.height !== Math.round(rect.height * dpr)) {
      overlay.width = Math.round(rect.width * dpr);
      overlay.height = Math.round(rect.height * dpr);
    }
    const ctx = overlay.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, rect.width, rect.height);

    const cursor = overlayCursorRef.current;
    if (!geom || !cursor) return;
    const { steps, padL, padT, plotW, plotH, minY, maxY, stepLabels, chosenPoints, realizedPath, pWait } = geom;
    const spanY = Math.max(maxY - minY, 0.01);
    const xOf = (s: number) => padL + (s / steps) * plotW;
    const yOf = (val: number) => {
      const clamped = Math.max(minY, Math.min(maxY, val));
      return padT + plotH - ((clamped - minY) / spanY) * plotH;
    };

    const cx = Math.max(padL, Math.min(padL + plotW, cursor.x));
    const cy = Math.max(padT, Math.min(padT + plotH, cursor.y));
    const drawX = Math.round(cx) + 0.5;
    const drawY = Math.round(cy) + 0.5;

    const ratio = (cx - padL) / Math.max(plotW, 1);
    const sIdx = Math.max(0, Math.min(steps, Math.round(ratio * steps)));
    const chosenVal = chosenPoints[sIdx] ?? pWait;
    const realizedVal = sIdx < realizedPath.length ? realizedPath[sIdx] : null;
    const cursorPrice = maxY - ((cy - padT) / plotH) * spanY;

    // Free-floating crosshair lines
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

    // Dot on validated path at nearest step
    const dotX = xOf(sIdx);
    const dotY = yOf(chosenVal);
    ctx.beginPath();
    ctx.arc(dotX, dotY, 4, 0, Math.PI * 2);
    ctx.fillStyle = '#1E7E48';
    ctx.fill();
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = '#FFFFFF';
    ctx.stroke();

    // TradingView Y-axis Price Tag (tracks exact cursor Y)
    ctx.font = '600 12px "JetBrains Mono", monospace';
    const yLbl = formatInr(cursorPrice, cursorPrice >= 10000 ? 0 : 2);
    const yTagW = Math.min(padL - 2, Math.max(54, ctx.measureText(yLbl).width + 10));
    const yTagH = 20;
    const yTagTop = Math.max(padT, Math.min(padT + plotH - yTagH, cy - yTagH / 2));
    ctx.fillStyle = '#18181B';
    ctx.fillRect(padL - yTagW - 2, yTagTop, yTagW, yTagH);
    ctx.fillStyle = '#FFFFFF';
    ctx.textAlign = 'right';
    ctx.fillText(yLbl, padL - 6, yTagTop + 14);

    // TradingView X-axis Step Tag (smoothly tracks cursor X)
    const xLbl = stepLabels[sIdx] || `t+${sIdx}`;
    const xTagW = Math.max(52, ctx.measureText(xLbl).width + 14);
    const xTagH = 20;
    const xTagLeft = Math.max(padL, Math.min(padL + plotW - xTagW, cx - xTagW / 2));
    ctx.fillStyle = '#18181B';
    ctx.fillRect(xTagLeft, padT + plotH + 4, xTagW, xTagH);
    ctx.fillStyle = '#FFFFFF';
    ctx.textAlign = 'center';
    ctx.fillText(xLbl, xTagLeft + xTagW / 2, padT + plotH + 18);

    // Compact floating tooltip card
    const tipLines = [
      { text: `${xLbl} · Validated ${formatInr(chosenVal)}`, color: '#1E7E48', bold: true },
      ...(realizedVal !== null ? [{ text: `Realized ${formatInr(realizedVal)}`, color: '#141413' }] : []),
      { text: `P_wait ${formatInr(pWait)}`, color: '#8F5106' },
    ];
    ctx.font = '12px "JetBrains Mono", monospace';
    const boxW = Math.max(...tipLines.map((l) => ctx.measureText(l.text).width)) + 18;
    const boxH = tipLines.length * 16 + 10;
    const preferRight = cx + 12 + boxW <= padL + plotW;
    const boxX = preferRight ? cx + 12 : Math.max(padL + 6, cx - 12 - boxW);
    const boxY = Math.max(padT + 4, Math.min(padT + plotH - boxH - 4, cy - boxH / 2));

    ctx.fillStyle = '#FFFFFF';
    ctx.fillRect(boxX, boxY, boxW, boxH);
    ctx.strokeStyle = '#C9C7BF';
    ctx.lineWidth = 1;
    ctx.strokeRect(boxX + 0.5, boxY + 0.5, boxW - 1, boxH - 1);

    tipLines.forEach((ln, idx) => {
      ctx.font = `${ln.bold ? '600 ' : ''}12px "JetBrains Mono", monospace`;
      ctx.fillStyle = ln.color;
      ctx.textAlign = 'left';
      ctx.fillText(ln.text, boxX + 9, boxY + 16 + idx * 16);
    });
  };

  useEffect(() => {
    drawOverlay.current();
  }, [renderedCount, resizeTick, selectedMode, symbol]);

  useEffect(() => {
    return () => {
      if (overlayRafRef.current !== null) {
        window.cancelAnimationFrame(overlayRafRef.current);
      }
    };
  }, []);

  const scheduleOverlayDraw = () => {
    if (overlayRafRef.current !== null) return;
    overlayRafRef.current = window.requestAnimationFrame(() => {
      overlayRafRef.current = null;
      drawOverlay.current();
    });
  };

  const handleOverlayPointer = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const overlay = overlayCanvasRef.current;
    if (!overlay || !mcGeomRef.current) return;
    const rect = overlay.getBoundingClientRect();
    overlayCursorRef.current = { x: e.clientX - rect.left, y: e.clientY - rect.top };
    scheduleOverlayDraw();
  };

  const signalText = activeMc?.signal || 'Unavailable';
  const isActionSignal =
    signalText.startsWith('BUY_NOW') || signalText.startsWith('EXIT_NOW');

  return (
    <div className="surface-card p-3.5 space-y-2.5">
      {/* Compact Header & Mode Toggle */}
      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-[var(--text-primary)] whitespace-nowrap">
            Monte Carlo Minimax Simulation
          </h3>
          <div
            role="group"
            aria-label="Monte Carlo stage mode"
            className="inline-flex shrink-0 bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-0.5"
          >
            <button
              type="button"
              aria-pressed={selectedMode === 'entry'}
              onClick={() => setSelectedMode('entry')}
              className={`inline-flex items-center h-7 px-2.5 rounded-[3px] text-xs font-medium whitespace-nowrap ${
                selectedMode === 'entry'
                  ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] border border-[var(--border-control)]'
                  : 'text-[var(--text-secondary)]'
              }`}
            >
              Entry (5m)
            </button>
            <button
              type="button"
              aria-pressed={selectedMode === 'exit'}
              onClick={() => setSelectedMode('exit')}
              className={`inline-flex items-center h-7 px-2.5 rounded-[3px] text-xs font-medium whitespace-nowrap ${
                selectedMode === 'exit'
                  ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] border border-[var(--border-control)]'
                  : 'text-[var(--text-secondary)]'
              }`}
            >
              Exit (Daily)
            </button>
          </div>
        </div>

        {activeMc?.available && (
          <div className="flex flex-wrap items-center gap-2">
            {activeMc.session_date && (
              <span
                className={`inline-flex items-center tabular-mono text-xs px-2 py-0.5 rounded-[4px] border whitespace-nowrap shrink-0 ${
                  activeMc.is_live_queue
                    ? 'bg-[var(--tint-success)] text-[var(--status-success)] border-[#B8DEC6] font-medium'
                    : 'bg-[var(--bg-surface-muted)] text-[var(--text-secondary)] border-[var(--border-subtle)]'
                }`}
              >
                {activeMc.is_live_queue ? `Live · ${activeMc.session_date}` : `Replay · ${activeMc.session_date}`}
              </span>
            )}
            <span
              className={`inline-flex items-center tabular-mono text-xs px-2 py-0.5 rounded-[4px] border font-medium ${
                isActionSignal
                  ? 'bg-[var(--tint-success)] text-[var(--status-success)] border-[#B8DEC6]'
                  : 'bg-[var(--tint-warning)] text-[var(--status-warning)] border-[#E6CEA8]'
              }`}
            >
              {signalText}
            </span>
          </div>
        )}
      </div>

      {/* Explicit Empty / Absent State (e.g., Account/Symbol without 5m MC, missing intraday data, or unheld stock for Exit MC) */}
      {!activeMc || !activeMc.available || (activeMc as any).has_intraday_data === false ? (
        <div className="bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-4 text-xs text-[var(--text-secondary)] space-y-1">
          <div className="font-medium text-[var(--text-primary)]">
            {(activeMc as any)?.has_intraday_data === false
              ? 'No Intraday Data Available'
              : selectedMode === 'entry'
              ? 'Entry Monte Carlo not active'
              : 'Exit Monte Carlo not active'}
          </div>
          <p>{activeMc?.reason || 'Simulation inputs are not available for this symbol and account.'}</p>
        </div>
      ) : (
        <>
          {/* Compact 184px Canvas + Interactive Crosshair Overlay */}
          <div
            ref={containerRef}
            className="w-full h-[184px] relative border border-[var(--border-subtle)] rounded-[4px] overflow-hidden bg-[var(--bg-surface)]"
          >
            <canvas
              ref={canvasRef}
              role="img"
              aria-label={`${selectedMode} Monte Carlo 10,000 path simulation for ${symbol}`}
              className="absolute inset-0 w-full h-full block"
            />
            <canvas
              ref={overlayCanvasRef}
              onPointerMove={handleOverlayPointer}
              onPointerDown={handleOverlayPointer}
              onPointerLeave={() => {
                overlayCursorRef.current = null;
                scheduleOverlayDraw();
              }}
              className="absolute inset-0 w-full h-full block cursor-crosshair"
            />
          </div>

          {/* Compact Readout Footer */}
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-xs text-[var(--text-secondary)]">
            <div className="flex flex-wrap items-center gap-3">
              <span className="flex items-center gap-1.5">
                <span className="inline-block w-2.5 h-0.5 bg-[#8A8882]" />
                <span>Paths ({renderedCount.toLocaleString('en-IN')}/10,000)</span>
              </span>
              <span className="flex items-center gap-1.5">
                <span className="inline-block w-2.5 h-0.5 bg-[var(--accent-signal)]" />
                <span>CVaR Tail (α={((activeMc.alpha || 0.1) * 100).toFixed(0)}%)</span>
              </span>
              <span className="flex items-center gap-1.5">
                <span className="inline-block w-2.5 h-0.5 bg-[var(--status-success)]" />
                <span>Validated Path</span>
              </span>
            </div>

            <div className="tabular-mono flex flex-wrap items-center gap-3 text-[var(--text-primary)]">
              <span>Mean {formatInr(activeMc.f_mean)}</span>
              <span>CVaR {formatInr(activeMc.cvar)}</span>
              <span>
                P_wait {formatInr(activeMc.p_wait)}
                {(activeMc as any).last_p_wait_ts ? ` @ ${String((activeMc as any).last_p_wait_ts).slice(11, 16)} IST` : ''}
              </span>
              {activeMc.is_bps !== undefined && (
                <span>
                  IS {activeMc.is_bps >= 0 ? '+' : ''}
                  {activeMc.is_bps.toFixed(1)} bps
                </span>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
};
