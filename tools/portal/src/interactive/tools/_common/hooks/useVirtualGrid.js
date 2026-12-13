---
title: "_common — useVirtualGrid"
purpose: |
  Minimal fixed-row-height grid virtualizer. Given a flat `items` array
  laid out as a CSS grid with `columnCount` columns and `rowHeight` px
  per row, returns the visible slice (with overscan) and the total
  scroll height so the orchestrator can render a spacer-padded subset
  rather than every card.

  PR-2c (v1) scope:
    - fixed `rowHeight` (caller passes 380, matches the tallest card
      in the wild — taller cards just get more whitespace below, never
      clipped)
    - fixed `columnCount` (caller passes 3 — matches the 300px-min
      auto-fill at typical desktop widths; mobile fallback handled
      by orchestrator switching virtualization off below threshold)
    - returns `containerRef`, a callback ref: attach it to the scrolling
      container. The scroll / resize listeners bind when that node
      mounts and unbind when it unmounts — the container is often NOT
      in the first render (the caller shows a loading screen first), so
      a ref object read once in an effect would never bind.
    - tracks container clientHeight via ResizeObserver (with a
      `clientHeight` fallback for older browsers)

  Defer to v2:
    - variable row heights (would need per-row measure cache)
    - dynamic `columnCount` from container width (responsive)
    - windowed key reuse (current impl gives each visible card its
      stable [name] key from `items`, which is what TenantCard wants)

  Matches the sibling `_common/hooks/*` convention: `purpose:` frontmatter
  plus a single tail ESM export. See `docs/internal/jsx-multi-file-pattern.md`
  for the multi-file split pattern and the gates that enforce it.
---

import { useState, useEffect, useMemo } from "react";  // TRK-233 ESM import

// Defensive explicit imports (per S#70 self-review): no shared
// globals needed — this hook is pure-DOM + React state.

/**
 * useVirtualGrid — fixed-row-height grid windowing.
 *
 * @param {Object}   opts
 * @param {Array}    opts.items          Flat items array; rendered grid is
 *                                       items laid out left-to-right, top-to-bottom.
 * @param {number}   opts.rowHeight      Pixel height of each row (incl. gap).
 * @param {number}   opts.columnCount    Number of grid columns.
 * @param {number}  [opts.overscan=2]    Extra rows rendered above/below
 *                                       the visible window to mask scroll-tear.
 *
 * @returns {{
 *   visibleItems: Array<{ item: any, index: number, top: number, left: string }>,
 *   totalHeight: number,
 *   startRow: number,
 *   endRow: number,
 *   containerRef: (node: Element | null) => void,
 * }}
 *   - `visibleItems`: subset of `items` that should be rendered, with
 *     absolute `top` (px) + `left` (CSS percentage) to position inside
 *     a `position: relative` spacer of `totalHeight` px.
 *   - `totalHeight`: full grid height — set on the inner spacer so the
 *     scrollbar size matches what would exist if everything rendered.
 *   - `containerRef`: callback ref for the scrolling container.
 */
function useVirtualGrid({ items, rowHeight, columnCount, overscan = 2 }) {
  const [scrollTop, setScrollTop] = useState(0);
  const [containerHeight, setContainerHeight] = useState(0);
  // The container node itself, set by the callback ref below: the effects
  // depend on it, so they bind whenever the node mounts (also after a
  // loading screen) and rebind if it is replaced.
  const [el, containerRef] = useState(null);

  // Subscribe to container scroll.
  useEffect(() => {
    if (!el) return;
    // Seed once in case the container already has scrollTop on mount
    // (e.g. browser restored scroll position on refresh).
    setScrollTop(el.scrollTop);
    const onScroll = () => setScrollTop(el.scrollTop);
    el.addEventListener('scroll', onScroll, { passive: true });
    return () => el.removeEventListener('scroll', onScroll);
  }, [el]);

  // Track container height. ResizeObserver covers viewport + container
  // size changes; clientHeight initial read covers first paint.
  useEffect(() => {
    if (!el) return;
    setContainerHeight(el.clientHeight);
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        // contentRect.height excludes scrollbar but includes padding —
        // close enough for windowing math (overscan absorbs the rest).
        setContainerHeight(entry.contentRect.height);
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [el]);

  const grid = useMemo(() => {
    const safeColumnCount = Math.max(1, columnCount);
    const safeRowHeight = Math.max(1, rowHeight);
    const rowCount = Math.ceil(items.length / safeColumnCount);
    const totalHeight = rowCount * safeRowHeight;

    // If we don't have a measured container yet (initial mount), render
    // the first viewport-worth conservatively so SSR/first-paint isn't
    // blank. 800px is roughly typical desktop viewport minus chrome.
    const effectiveHeight = containerHeight > 0 ? containerHeight : 800;

    const startRow = Math.max(0, Math.floor(scrollTop / safeRowHeight) - overscan);
    const endRow = Math.min(
      rowCount - 1,
      Math.ceil((scrollTop + effectiveHeight) / safeRowHeight) + overscan
    );

    const visibleItems = [];
    for (let row = startRow; row <= endRow; row++) {
      for (let col = 0; col < safeColumnCount; col++) {
        const index = row * safeColumnCount + col;
        if (index >= items.length) break;
        visibleItems.push({
          item: items[index],
          index,
          top: row * safeRowHeight,
          // CSS percentage so inner cells stretch with container width.
          // (left is rounded to avoid sub-pixel CSS string jitter.)
          left: ((col / safeColumnCount) * 100).toFixed(4) + '%',
        });
      }
    }

    return { visibleItems, totalHeight, startRow, endRow };
  }, [items, rowHeight, columnCount, scrollTop, containerHeight, overscan]);

  return useMemo(() => ({ ...grid, containerRef }), [grid]);
}

export { useVirtualGrid };
