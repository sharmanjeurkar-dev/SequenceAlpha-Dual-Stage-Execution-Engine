import React, { useEffect, useState } from 'react';
import type { AccountMode, ViewId } from '../types/telemetry';

interface TopBarProps {
  activeView: ViewId;
  onSelectView: (view: ViewId) => void;
  accountMode: AccountMode;
  onSelectAccountMode: (mode: AccountMode) => void;
  selectedSymbol: string | null;
}

const NAV_ITEMS: Array<{ id: ViewId; label: string }> = [
  { id: 'portfolio', label: 'Portfolio' },
  { id: 'stock', label: 'Stock Detail' },
  { id: 'multichart', label: 'Multi-Chart' },
  { id: 'search', label: 'Daily Search' },
  { id: 'ledger', label: 'Orders & Trades' },
  { id: 'logs', label: 'Action Logs' },
];

export const TopBar: React.FC<TopBarProps> = ({
  activeView,
  onSelectView,
  accountMode,
  onSelectAccountMode,
  selectedSymbol,
}) => {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  useEffect(() => {
    if (!mobileMenuOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setMobileMenuOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [mobileMenuOpen]);

  return (
    <header className="bg-[var(--bg-surface)] border-b border-[var(--border-subtle)] sticky top-0 z-30">
      <div className="max-w-[1400px] mx-auto px-3 sm:px-4 md:px-6 min-h-14 py-1.5 flex flex-wrap items-center justify-between gap-2 sm:gap-4">
        {/* Brand Wordmark */}
        <div className="flex items-center gap-4 md:gap-6 min-w-0">
          <button
            type="button"
            onClick={() => onSelectView('portfolio')}
            className="text-left font-semibold tracking-tight text-sm sm:text-base text-[var(--text-primary)] shrink-0 touch-target flex items-center"
          >
            SequenceAlpha
          </button>

          {/* Desktop Navigation */}
          <nav aria-label="Primary views" className="hidden lg:flex items-center gap-1">
            {NAV_ITEMS.map((item) => {
              const isActive = activeView === item.id;
              const label =
                item.id === 'stock' && selectedSymbol
                  ? `Stock (${selectedSymbol.replace(/^NSE:/, '').split('-')[0]})`
                  : item.label;
              return (
                <button
                  key={item.id}
                  type="button"
                  aria-current={isActive ? 'page' : undefined}
                  onClick={() => onSelectView(item.id)}
                  className={`h-8 px-3 rounded-[4px] text-sm font-medium transition-colors ${
                    isActive
                      ? 'bg-[var(--accent-primary)] text-[var(--text-inverse)]'
                      : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface-muted)]'
                  }`}
                >
                  {label}
                </button>
              );
            })}
          </nav>
        </div>

        {/* Account Switcher & Mobile Menu Button */}
        <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
          <div
            role="group"
            aria-label="Account selection"
            className="inline-flex items-center bg-[var(--bg-surface-muted)] border border-[var(--border-subtle)] rounded-[4px] p-0.5"
          >
            {(
              [
                { id: '1', shortLabel: '5Y', fullLabel: '5Y Account' },
                { id: '2', shortLabel: '10Y', fullLabel: '10Y Account' },
                { id: 'compare', shortLabel: 'Dual', fullLabel: 'Compare' },
              ] as const
            ).map((acc) => {
              const active = accountMode === acc.id;
              return (
                <button
                  key={acc.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => onSelectAccountMode(acc.id)}
                  className={`h-7 px-2 sm:px-2.5 rounded-[3px] text-xs font-medium transition-colors touch-target ${
                    active
                      ? 'bg-[var(--bg-surface)] text-[var(--text-primary)] border border-[var(--border-control)]'
                      : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] border border-transparent'
                  }`}
                >
                  <span className="sm:hidden">{acc.shortLabel}</span>
                  <span className="hidden sm:inline">{acc.fullLabel}</span>
                </button>
              );
            })}
          </div>

          <button
            type="button"
            aria-expanded={mobileMenuOpen}
            aria-controls="mobile-primary-nav"
            onClick={() => setMobileMenuOpen((v) => !v)}
            className="lg:hidden btn-secondary btn-compact touch-target"
          >
            {mobileMenuOpen ? 'Close' : 'Views'}
          </button>
        </div>
      </div>

      {/* Responsive Tablet / Mobile Navigation Panel */}
      {mobileMenuOpen && (
        <nav
          id="mobile-primary-nav"
          aria-label="Mobile primary views"
          className="lg:hidden border-t border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 py-3 grid grid-cols-2 sm:grid-cols-3 gap-2"
        >
          {NAV_ITEMS.map((item) => {
            const isActive = activeView === item.id;
            return (
              <button
                key={item.id}
                type="button"
                aria-current={isActive ? 'page' : undefined}
                onClick={() => {
                  onSelectView(item.id);
                  setMobileMenuOpen(false);
                }}
                className={`min-h-[44px] px-3 rounded-[4px] text-sm font-medium text-left border transition-colors ${
                  isActive
                    ? 'bg-[var(--accent-primary)] text-[var(--text-inverse)] border-[var(--accent-primary)]'
                    : 'bg-[var(--bg-surface)] text-[var(--text-primary)] border-[var(--border-subtle)] hover:bg-[var(--bg-surface-muted)]'
                }`}
              >
                {item.label}
              </button>
            );
          })}
        </nav>
      )}
    </header>
  );
};
