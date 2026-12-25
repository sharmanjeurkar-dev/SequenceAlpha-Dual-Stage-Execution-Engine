import { useCallback, useEffect, useRef, useState } from 'react';
import type {
  AccountBundle,
  PaperDualDailyRow,
} from '../types/telemetry';

export const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:8765';
export const WS_URL = import.meta.env.VITE_WS_URL || 'ws://localhost:8765/ws';

export interface EngineStateSnapshot {
  loading: boolean;
  error: string | null;
  wsConnected: boolean;
  lastUpdated: string | null;
  account1: AccountBundle | null;
  account2: AccountBundle | null;
  paperDualDaily: PaperDualDailyRow[];
  refresh: () => Promise<void>;
}

export function useEngineState(): EngineStateSnapshot {
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [wsConnected, setWsConnected] = useState<boolean>(false);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);
  const [account1, setAccount1] = useState<AccountBundle | null>(null);
  const [account2, setAccount2] = useState<AccountBundle | null>(null);
  const [paperDualDaily, setPaperDualDaily] = useState<PaperDualDailyRow[]>([]);

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectRef = useRef<number | null>(null);

  const fetchInitial = useCallback(async () => {
    try {
      const [stateResult, dualResult] = await Promise.allSettled([
        fetch(`${API_BASE}/api/state`),
        fetch(`${API_BASE}/api/dual-summary`),
      ]);
      if (stateResult.status !== 'fulfilled' || !stateResult.value.ok) {
        const status = stateResult.status === 'fulfilled' ? stateResult.value.status : 'network';
        throw new Error(`Backend state request failed (${status})`);
      }
      const stateJson = await stateResult.value.json();
      let dualJson: Record<string, unknown> = {};
      if (dualResult.status === 'fulfilled' && dualResult.value.ok) {
        try {
          dualJson = await dualResult.value.json();
        } catch {
          dualJson = {};
        }
      }

      if (stateJson.account_1) setAccount1(stateJson.account_1);
      if (stateJson.account_2) setAccount2(stateJson.account_2);
      if (Array.isArray(dualJson.paper_dual_daily)) {
        setPaperDualDaily(dualJson.paper_dual_daily);
      }
      setLastUpdated(new Date().toLocaleTimeString('en-IN', { hour12: false }));
      setError(null);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Unable to reach dashboard server';
      setError(msg);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchInitial();
  }, [fetchInitial]);

  useEffect(() => {
    let unmounted = false;

    const connectWs = () => {
      if (unmounted) return;
      try {
        const ws = new WebSocket(WS_URL);
        wsRef.current = ws;

        ws.onopen = () => {
          if (!unmounted) {
            setWsConnected(true);
            setError(null);
          }
        };

        ws.onmessage = (evt) => {
          if (unmounted) return;
          try {
            const payload = JSON.parse(evt.data);
            if (payload.account_1) setAccount1(payload.account_1);
            if (payload.account_2) setAccount2(payload.account_2);
            setLastUpdated(
              payload.timestamp || new Date().toLocaleTimeString('en-IN', { hour12: false })
            );
            setLoading(false);
          } catch {
            // Ignore malformed individual frame
          }
        };

        ws.onclose = () => {
          if (!unmounted) {
            setWsConnected(false);
            reconnectRef.current = window.setTimeout(connectWs, 3500);
          }
        };

        ws.onerror = () => {
          ws.close();
        };
      } catch {
        if (!unmounted) {
          setWsConnected(false);
          reconnectRef.current = window.setTimeout(connectWs, 3500);
        }
      }
    };

    connectWs();

    return () => {
      unmounted = true;
      if (reconnectRef.current !== null) {
        window.clearTimeout(reconnectRef.current);
      }
      if (wsRef.current) {
        wsRef.current.close();
      }
    };
  }, []);

  return {
    loading,
    error,
    wsConnected,
    lastUpdated,
    account1,
    account2,
    paperDualDaily,
    refresh: fetchInitial,
  };
}
