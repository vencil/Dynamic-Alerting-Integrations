---
title: "Tenant Manager — TenantGrid"
purpose: |
  The tenant cards. Up to VIRTUAL_GRID_THRESHOLD cards are a plain CSS
  grid; above it only the rows in view (plus overscan) are in the DOM,
  absolutely placed inside a spacer as tall as the whole grid
  (useVirtualGrid), so the scrollbar stands for the whole list. Columns
  follow the container's width (one on a phone); every row is as tall as
  the tallest card measured, so a tall card never overlaps the next row.
  `data-testid="tenant-grid-virtual"` lets e2e tests see which path ran.
---

import { styles } from '../styles.js';
import { useVirtualGrid } from '../../_common/hooks/useVirtualGrid.js';
import { TenantCard } from './TenantCard.jsx';

const t = window.__t || ((zh, en) => en);

const VIRTUAL_GRID_THRESHOLD = 50;
// Starting row pitch, before any card is measured.
const VIRTUAL_GRID_ROW_HEIGHT = 380;
// The plain grid's 300px card minimum plus the cell's padding on both sides.
const VIRTUAL_GRID_MIN_COLUMN_WIDTH = 316;

const MODE_COLORS = {
  normal: 'var(--da-color-mode-normal)',
  silent: 'var(--da-color-mode-silent)',
  maintenance: 'var(--da-color-mode-maintenance)',
  unknown: 'var(--da-color-muted)',
};

// Hover and keyboard focus lift a card in CSS, not in React state: moving
// the pointer across the grid re-renders nothing.
const cardCss = (
  <style>{`
.da-tm-grid article { box-shadow: var(--da-shadow-subtle); transition: box-shadow var(--da-transition-base), transform var(--da-transition-base); }
.da-tm-grid article:hover, .da-tm-grid article:focus-visible, .da-tm-grid article:has(:focus-visible) { box-shadow: var(--da-shadow-hover); transform: translateY(calc(var(--da-space-1) / -2)); }
@media (prefers-reduced-motion: reduce) { .da-tm-grid article, .da-tm-grid article:hover, .da-tm-grid article:focus-visible, .da-tm-grid article:has(:focus-visible) { transition: none; transform: none; } }
`}</style>
);

const virtualContainerStyle = {
  height: '70vh',
  overflowY: 'auto',
  position: 'relative',
  marginBottom: 'var(--da-space-6)',
  border: '1px solid var(--da-color-surface-border)',
  borderRadius: 'var(--da-radius-lg)',
};

function TenantGrid({ items, selected, prByTenant, onToggleSelect }) {
  // Called on every render (Rules of Hooks); its result is used only above
  // the threshold.
  const virtualGrid = useVirtualGrid({
    items,
    rowHeight: VIRTUAL_GRID_ROW_HEIGHT,
    minColumnWidth: VIRTUAL_GRID_MIN_COLUMN_WIDTH,
  });

  // The same props for an unchanged card on every render, so the memoised
  // TenantCard skips it.
  const card = (name, data) => (
    <TenantCard
      key={name}
      name={name}
      data={data}
      isSelected={selected.has(name)}
      pendingPR={prByTenant[name] || null}
      modeColors={MODE_COLORS}
      onToggleSelect={onToggleSelect}
    />
  );

  if (items.length <= VIRTUAL_GRID_THRESHOLD) {
    return (
      <div className="da-tm-grid" style={styles.grid} role="region" aria-label={t('租戶列表', 'Tenant list')}>
        {cardCss}
        {items.map(([name, data]) => card(name, data))}
      </div>
    );
  }

  return (
    <div
      className="da-tm-grid"
      ref={virtualGrid.containerRef}
      data-testid="tenant-grid-virtual"
      data-virtual-row-count={virtualGrid.endRow - virtualGrid.startRow + 1}
      data-virtual-columns={virtualGrid.columnCount}
      style={virtualContainerStyle}
      role="region"
      aria-label={t('租戶列表', 'Tenant list')}
    >
      {cardCss}
      <div style={{ position: 'relative', height: virtualGrid.totalHeight, width: '100%' }}>
        {virtualGrid.visibleItems.map(({ item: [name, data], top, left }) => (
          <div
            key={name}
            ref={virtualGrid.measureRef}
            data-testid="tenant-grid-cell"
            style={{
              position: 'absolute',
              top,
              left,
              width: (100 / virtualGrid.columnCount).toFixed(4) + '%',
              padding: 'var(--da-space-2)',
              boxSizing: 'border-box',
            }}
          >
            {card(name, data)}
          </div>
        ))}
      </div>
    </div>
  );
}

export { TenantGrid };
