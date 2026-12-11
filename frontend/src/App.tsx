import React, { useState } from 'react';
import { ActionLogsView } from './components/ActionLogsView';
import { MultiChartView } from './components/MultiChartView';
import { OrdersLedgerView } from './components/OrdersLedgerView';
import { PortfolioView } from './components/PortfolioView';
import { SearchAnalysisView } from './components/SearchAnalysisView';
import { StockDeepDiveView } from './components/StockDeepDiveView';
import { TopBar } from './components/TopBar';
import { useEngineState } from './hooks/useSequenceAlphaData';
import type { AccountMode, ViewId } from './types/telemetry';

export const App: React.FC = () => {
  const [activeView, setActiveView] = useState<ViewId>('portfolio');
  const [accountMode, setAccountMode] = useState<AccountMode>('1');
  const [selectedSymbol, setSelectedSymbol] = useState<string | null>(null);

  const engine = useEngineState();

  const handleOpenSymbol = (symbol: string) => {
    setSelectedSymbol(symbol);
    setActiveView('stock');
  };

  return (
    <div className="min-h-screen flex flex-col bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <a
        href="#main-workspace"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 btn-primary"
      >
        Skip to main workspace
      </a>

      <TopBar
        activeView={activeView}
        onSelectView={setActiveView}
        accountMode={accountMode}
        onSelectAccountMode={setAccountMode}
        selectedSymbol={selectedSymbol}
      />

      <main
        id="main-workspace"
        className="flex-1 w-full max-w-[1400px] mx-auto px-4 md:px-6 py-5 md:py-6"
      >
        {engine.loading && !engine.account1 ? (
          <div role="status" className="surface-card p-6 text-sm text-[var(--text-secondary)]">
            Loading live portfolio and telemetry state...
          </div>
        ) : engine.error && !engine.account1 ? (
          <div role="alert" className="surface-card p-6 space-y-3 border-[var(--status-error)]">
            <h1 className="text-lg font-semibold text-[var(--status-error)]">
              Execution server unreachable
            </h1>
            <p className="text-sm text-[var(--text-secondary)] max-w-[65ch]">
              Could not connect to the SequenceAlpha backend ({engine.error}). Start{' '}
              <code className="tabular-mono bg-[var(--bg-surface-muted)] px-1.5 py-0.5 rounded">
                ./venv/bin/python utility/paper_trade/dashboard_server.py
              </code>{' '}
              and retry.
            </p>
            <button type="button" onClick={() => void engine.refresh()} className="btn-primary">
              Retry Connection
            </button>
          </div>
        ) : activeView === 'portfolio' ? (
          <PortfolioView
            accountMode={accountMode}
            account1={engine.account1}
            account2={engine.account2}
            paperDualDaily={engine.paperDualDaily}
            onSelectSymbol={handleOpenSymbol}
          />
        ) : activeView === 'stock' ? (
          <StockDeepDiveView
            symbol={selectedSymbol}
            accountMode={accountMode}
            account1={engine.account1}
            account2={engine.account2}
            onSelectSymbol={handleOpenSymbol}
            onBackToPortfolio={() => setActiveView('portfolio')}
          />
        ) : activeView === 'multichart' ? (
          <MultiChartView
            accountMode={accountMode}
            account1={engine.account1}
            account2={engine.account2}
            onOpenStockDetail={handleOpenSymbol}
          />
        ) : activeView === 'search' ? (
          <SearchAnalysisView accountMode={accountMode} />
        ) : activeView === 'ledger' ? (
          <OrdersLedgerView
            accountMode={accountMode}
            account1={engine.account1}
            account2={engine.account2}
            onSelectSymbol={handleOpenSymbol}
          />
        ) : (
          <ActionLogsView
            accountMode={accountMode}
            wsConnected={engine.wsConnected}
            onSelectSymbol={handleOpenSymbol}
          />
        )}
      </main>
    </div>
  );
};

export default App;
