---
description: Visual direction, design tokens, layout geometry, data visualization standards, and anti-slop rules for all SequenceAlpha UI work.
globs: ["frontend/**/*", "**/*.tsx", "**/*.ts", "**/*.css", "**/*.html"]
---

# DESIGN.md

> **Purpose:** Single source of truth for visual direction, design tokens, layout geometry, and component rules for SequenceAlpha. Pair this file with `antislop` so every UI change eliminates generic AI tropes while building toward an intentional, cohesive, high-signal interface.

---

## 1. Visual Direction & North Star
- **Aesthetic Tone:** Tactile, restrained, precision editorial-utility (inspired by Braun industrial instruments and high-craft developer/analytical workspaces).
- **Density:** High-signal, comfortable medium density. Every border, badge, and container must earn its space through functional grouping, never decoration.
- **Surface Philosophy:** Crisp, flat tonal layering using hairline 1px borders (`--border-subtle`) instead of heavy drop shadows, blur effects, glowing gradients, or CRT/terminal gimmicks.
- **Antislop Dials:** `ENERGY: 1` (calm, authoritative) | `RHYTHM: 2` (consistent structure with purposeful hierarchy breaks) | `MOTION: 1` (minimal, functional transitions only; respect `prefers-reduced-motion`).

---

## 2. Design Tokens (`:root`)

```css
:root {
  /* Surfaces & Neutrals (Warm Stone / Carbon Slate) */
  --bg-canvas: #F9F9F8;
  --bg-surface: #FFFFFF;
  --bg-surface-muted: #F2F1EE;
  --bg-surface-hover: #EAE9E4;

  /* Typography Colors (WCAG AA Verified >= 4.5:1 on surfaces & tints) */
  --text-primary: #141413;         /* 18.4:1 on surface, 17.5:1 on canvas */
  --text-secondary: #575652;       /* 7.35:1 on surface, 6.50:1 on muted */
  --text-muted: #6B6963;           /* 5.49:1 on surface, 4.86:1 on muted */
  --text-inverse: #FFFFFF;

  /* Borders & Dividers */
  --border-subtle: #E4E3DE;        /* Structural card/table hairlines */
  --border-strong: #C9C7BF;        /* Emphasized structural dividers */
  --border-control: #85837D;       /* >= 3.3:1 interactive input/button boundaries */
  --border-focus: #141413;

  /* Brand & Semantic Accents (Strictly Limited & Contrast Verified) */
  --accent-primary: #18181B;       /* Primary action fill */
  --accent-primary-hover: #2E2E33;
  --accent-signal: #D94E28;        /* Warm vermilion highlight for CVaR strokes & active markers */
  --accent-signal-text: #B83B1A;   /* >= 5.1:1 vermilion for small text labels */
  --status-success: #1E7E48;       /* >= 4.6:1 positive PnL, filled orders, healthy state */
  --status-warning: #8F5106;       /* >= 5.8:1 caution, quarantine, elevated cash buffer */
  --status-error: #C53030;         /* >= 4.8:1 negative PnL, stop cuts, rejected/offline state */

  /* Subtle Semantic Tints (Data tables, callouts, chart fills) */
  --tint-success: #EDF7F1;
  --tint-warning: #FDF5E8;
  --tint-error: #FCEEEE;
  --tint-signal: #FBF0EC;

  /* Typography Scale */
  --font-sans: 'Plus Jakarta Sans', 'Satoshi', -apple-system, BlinkMacSystemFont, sans-serif;
  --font-mono: 'JetBrains Mono', 'IBM Plex Mono', ui-monospace, monospace;

  --text-xs: 0.75rem;      /* 12px - metadata, table headers (minimum floor) */
  --text-sm: 0.875rem;     /* 14px - body, controls, dense UI */
  --text-base: 1rem;       /* 16px - primary reading copy */
  --text-lg: 1.125rem;     /* 18px - card titles */
  --text-xl: 1.5rem;       /* 24px - section headers */
  --text-2xl: 2.25rem;     /* 36px - page display title */

  /* Spacing Scale (4px Base Grid) */
  --space-1: 0.25rem;      /* 4px */
  --space-2: 0.5rem;       /* 8px */
  --space-3: 0.75rem;      /* 12px */
  --space-4: 1rem;         /* 16px */
  --space-6: 1.5rem;       /* 24px */
  --space-8: 2rem;         /* 32px */
  --space-12: 3rem;        /* 48px */

  /* Radii (Crisp & Architectural) */
  --radius-sm: 4px;        /* Inputs, badges, small buttons */
  --radius-md: 6px;        /* Cards, dropdowns, panels */
  --radius-lg: 8px;        /* Modals, outer containers */
  --radius-full: 9999px;   /* Status dots and avatars only */

  /* Elevation */
  --shadow-none: none;
  --shadow-popover: 0 4px 12px rgba(20, 20, 19, 0.06), 0 1px 2px rgba(20, 20, 19, 0.04);
}
```

> **Theme Policy:** Default to the Warm Stone light palette above. If a dark theme is explicitly introduced later, define a full parallel token set (carbon slate `#111110` canvas, `#1A1A18` surface, `#E8E7E3` text, muted semantic tones, zero neon) and verify contrast and every component in both modes.

---

## 3. Typography Rules
- **Hierarchy via Weight & Scale:** Rely on font weight (`500` medium, `600` semibold) and tight tracking (`-0.02em` on headings `>= 24px`) rather than oversized display text.
- **Tabular Numerals:** Apply `font-variant-numeric: tabular-nums` (and `--font-mono` where precision alignment matters) to all metrics, timestamps, prices, PnL values, percentages, basis points, quantities, and table columns.
- **Readable Floor:** Never use sub-12px micro-text (`text-[10px]`, `text-[11px]`). Keep `12px` (`--text-xs`) as the strict minimum.
- **Line Lengths:** Constrain prose paragraphs to `62ch`–`68ch` max width for effortless scanning.
- **Banned Fonts:** Do not fall back to `Inter`, `Roboto`, or `Arial` unless explicitly overridden.

---

## 4. Layout & Spatial Architecture
- **Container Width:** Max `1400px` for dense multi-panel trading workspaces (or `1200px` for focused analytical views), centered with `24px` (`--space-6`) horizontal padding on desktop and `16px` (`--space-4`) on mobile.
- **Grid System:** Use a 12-column CSS Grid with `20px`–`24px` gutters for dashboards and asymmetric editorial splits (e.g., `4fr 8fr` or `3fr 9fr`). Avoid uniform 3-column or 6-column identical KPI card walls unless presenting genuinely parallel data.
- **Alignment:** Left-align all headings, body copy, and form labels. Right-align numeric columns and tabular values. Center alignment is reserved strictly for empty states or single-action dialogs.

---

## 5. Component Specifications
- **Buttons:**
  - Height: `36px` default (`32px` compact), horizontal padding `14px`, radius `--radius-sm` (`4px`).
  - Primary button uses solid `--accent-primary` with `--text-inverse`. Secondary button uses `--bg-surface` with `1px solid --border-strong`.
  - No multi-stop gradients, outer glows, or scale-up hover animations.
  - Every button must perform a real, wired action (no dead or simulated-only controls).
- **Cards & Panels:**
  - Background `--bg-surface`, border `1px solid --border-subtle`, radius `--radius-md` (`6px`), padding `20px`–`24px`.
  - Use `--shadow-none` at rest. Reserve `--shadow-popover` exclusively for floating menus, tooltips, and modals.
- **Forms & Inputs:**
  - Visible `<label>` positioned above every input (`6px` gap). Never rely on placeholder text as a label.
  - Focus state: `2px solid --border-focus` with `2px` offset for clear keyboard accessibility.
- **Tables & Data Lists:**
  - Right-align numeric columns; left-align text columns.
  - Row height `40px`–`44px` minimum with subtle bottom dividers (`--border-subtle`) and `--bg-surface-muted` row hover.
  - Sticky headers on scrollable tables with clear sorting/filtering indicators when interactive.

---

## 6. Quantitative Data & Charting Rules (SequenceAlpha)
- **Real Data Only:** Never fabricate metrics, synthetic live ticks, fake order fills, or hardcoded placeholder statistics disguised as live data. Every number must come from the backend/state files or be explicitly marked as unavailable.
- **Mandatory Data States:** Every panel, chart, and table must cleanly handle **Loading**, **Empty**, **Offline/Disconnected**, and **Error** states.
- **Chart Discipline:**
  - Use hairline gridlines (`--border-subtle`), crisp `1.5px`–`2px` data strokes, and flat or very low-opacity area fills (`<= 12%`).
  - Limit each chart to 2–3 distinct series using `--accent-primary`, `--accent-signal`, `--status-success`, or `--text-muted`.
  - Always format currency (`₹` with Indian grouping where applicable), percentages with explicit `+`/`-` signs, and exact dates/timestamps in tooltips.
- **No Fake Terminal Chrome:** Do not add decorative command prompts (`ALPHA <GO>`), CRT scanlines, marquee ticker tapes, or synthetic audio beeps unless explicitly requested for a real functional workflow.
- **Price Chart Conventions:**
  - Use clean line charts with **strict horizontal and vertical gridlines** (`1px solid --border-subtle`).
  - In compact mode, anchor the latest point near the right edge with comfortable margin. In expanded mode, position the latest point past the 40% minimum threshold and well short of 90% (targeting ~65%–75% of chart width) so history is never cramped and the right side retains clean reading room.
  - **Approved Exception (Live Price Endpoint Dot):** A subtle pulsing dot is permitted **strictly** on the live price line chart's current-price endpoint when the live feed is active; it must switch to a solid static dot when the market is closed or the feed is offline, and stop pulsing under `prefers-reduced-motion: reduce`. Pulsing dots remain banned on navbar items, status pills, or static cards.
  - **Entry & Exit Markers:** Indicate entry and exit points using faint vertical and horizontal dashed/dotted reference lines (`1px`, muted stroke) rather than heavy banners or oversized markers.
  - **Monte Carlo Chart (Option B — Dedicated Compact Panel):** Keep MC in its own compact stacked panel below the price chart with an independent Y-axis. Render all `N = 10,000` simulated paths via progressive batched `<canvas>` frames (avoiding main-thread freeze), distinguishing CVaR tail paths in `--accent-signal` (`#D94E28`) and highlighting the chosen/validated path cleanly on top.
  - **Expanded Chart Interactions:** Expanding/collapsing charts should use smooth, restrained layout transitions (`200ms`–`280ms`, `cubic-bezier(0.22, 1, 0.36, 1)`) and support horizontal scrolling/panning across all available history.
  - **Top Bar Restraint:** Keep the top bar strictly for primary navigation and account switching. System health telemetry (Fyers token status, WS latency, macro regime diagnostics, sync timestamps) belongs in the dedicated **Action Logs** screen, never in the top bar.

---

## 7. Explicit Anti-Patterns (Hard Bans)
1. **No AI Clichés:** Zero purple/indigo gradients, neon borders, glowing text, glassmorphism (`backdrop-filter: blur` on static cards), pulsing status badges/dots on cards or navbars (see Price Chart Exception above), colored left-border stripes on cards, or decorative sparkle/lightning icons.
2. **No Pill Overload:** Never use `border-radius: 9999px` on buttons, inputs, status tags, or alert banners.
3. **No Filler Copy:** Replace vague marketing hype ("Supercharge your workflow", "Next-gen AI") and em dashes (`—`) with concrete, factual domain labels.
4. **No Decorative Icons:** Omit icons next to section headers or list items unless they communicate distinct state or action.
5. **No Dead Controls:** Every link, tab, filter, and button must execute real behavior or not be rendered.

---

## 8. Responsive & Accessibility Baseline
- **Contrast:** Maintain WCAG AA minimum (`4.5:1` for normal text, `3:1` for large text and UI borders).
- **Keyboard & Focus:** Every interactive element must be reachable via `Tab`, activatable via `Enter`/`Space`, and show a visible focus ring (never `outline: none` without a replacement). Modals/drawers close on `Escape`.
- **Touch Targets:** Minimum `40px x 40px` interactive hit area on mobile viewports (`< 768px`).
- **Reflow:** Multi-column grids collapse cleanly to single-column stacks below `768px` with zero horizontal overflow.
