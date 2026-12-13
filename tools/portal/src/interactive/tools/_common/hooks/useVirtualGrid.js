---
title: "_common — useVirtualGrid"
purpose: |
  Grid virtualizer: given a flat `items` array laid out in rows, returns
  the visible slice (with overscan) and the total scroll height, so the
  caller renders a spacer-padded subset rather than every card.

    - columns: `columnCount` when given, else as many `minColumnWidth`-px
      columns as the container's width holds (at least one), re-measured
      when the container resizes.
    - rows: `rowHeight` is the starting height; cells hooked up with
      `measureRef` report their own height, and every row takes the
      tallest seen (re-measured when the column count changes), so a tall
      card never overlaps the row below — shorter ones get whitespace.
      A cell that leaves the document stops being observed.
    - `containerRef` is a callback ref: the scroll / resize tracking
      binds when the container mounts, which is often after a loading
      screen, and unbinds when it unmounts.
---

import { useState, useEffect, useMemo, useCallback, useRef } from "react";

/**
 * useVirtualGrid — grid windowing.
 *
 * @param {Object}   opts
 * @param {Array}    opts.items            Flat items, laid out left-to-right, top-to-bottom.
 * @param {number}   opts.rowHeight        Starting row height in px (incl. gap); measured
 *                                         cells can only raise it.
 * @param {number}  [opts.columnCount]     Fixed number of columns.
 * @param {number}  [opts.minColumnWidth]  Without columnCount: the narrowest column
 *                                         (px, incl. gap); columns = width / this.
 * @param {number}  [opts.overscan=2]      Extra rows above/below the visible window.
 *
 * @returns {{
 *   visibleItems: Array<{ item: any, index: number, top: number, left: string }>,
 *   totalHeight: number, startRow: number, endRow: number,
 *   columnCount: number, rowHeight: number,
 *   containerRef: (node: Element | null) => void,
 *   measureRef: (node: Element | null) => void,
 * }}
 *   `left` is a CSS percentage, `top` px inside a spacer `totalHeight` tall;
 *   each cell is `100 / columnCount` % wide.
 */
function useVirtualGrid({ items, rowHeight, columnCount, minColumnWidth, overscan = 2 }) {
  const [scrollTop, setScrollTop] = useState(0);
  const [containerHeight, setContainerHeight] = useState(0);
  const [containerWidth, setContainerWidth] = useState(0);
  // The container node, set by the callback ref: the effects depend on it,
  // so they bind whenever it mounts and rebind if it is replaced.
  const [el, containerRef] = useState(null);

  useEffect(() => {
    if (!el) return;
    setScrollTop(el.scrollTop); // a scroll position the browser restored
    const onScroll = () => setScrollTop(el.scrollTop);
    el.addEventListener('scroll', onScroll, { passive: true });
    return () => el.removeEventListener('scroll', onScroll);
  }, [el]);

  useEffect(() => {
    if (!el) return;
    setContainerHeight(el.clientHeight);
    setContainerWidth(el.clientWidth);
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        setContainerHeight(entry.contentRect.height);
        setContainerWidth(entry.contentRect.width);
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [el]);

  let columns = 1;
  if (columnCount !== undefined) columns = Math.max(1, columnCount);
  else if (minColumnWidth > 0 && containerWidth > 0) columns = Math.max(1, Math.floor(containerWidth / minColumnWidth));

  // The tallest cell seen at this column count (a change re-measures).
  const [measured, setMeasured] = useState({ columns, height: 0 });
  const measuredHeight = measured.columns === columns ? measured.height : 0;
  const columnsRef = useRef(columns);
  columnsRef.current = columns;
  const report = useCallback((height) => {
    const h = Math.ceil(height);
    if (!(h > 0)) return;
    setMeasured((prev) => {
      const cols = columnsRef.current;
      const base = prev.columns === cols ? prev.height : 0;
      return h > base ? { columns: cols, height: h } : prev;
    });
  }, []);
  const cellObserver = useRef(null);
  useEffect(() => () => { if (cellObserver.current) cellObserver.current.disconnect(); }, []);
  const measureRef = useCallback((node) => {
    if (!node) return;
    report(node.offsetHeight);
    if (typeof ResizeObserver === 'undefined') return;
    if (!cellObserver.current) {
      const observer = new ResizeObserver((entries) => {
        for (const entry of entries) {
          // React 18 calls this ref with null on unmount, not with the node,
          // so the node is let go here: leaving the document shrinks its box
          // to 0x0, which reports it once more.
          if (!entry.target.isConnected) { observer.unobserve(entry.target); continue; }
          const box = entry.borderBoxSize && entry.borderBoxSize[0];
          report(box ? box.blockSize : entry.target.offsetHeight);
        }
      });
      cellObserver.current = observer;
    }
    cellObserver.current.observe(node);
  }, [report]);

  const safeRowHeight = Math.max(1, rowHeight, measuredHeight);

  const grid = useMemo(() => {
    const rowCount = Math.ceil(items.length / columns);
    const totalHeight = rowCount * safeRowHeight;
    // Before the container is measured, render a typical viewport's worth.
    const effectiveHeight = containerHeight > 0 ? containerHeight : 800;
    const startRow = Math.max(0, Math.floor(scrollTop / safeRowHeight) - overscan);
    const endRow = Math.min(rowCount - 1, Math.ceil((scrollTop + effectiveHeight) / safeRowHeight) + overscan);

    const visibleItems = [];
    for (let row = startRow; row <= endRow; row++) {
      for (let col = 0; col < columns; col++) {
        const index = row * columns + col;
        if (index >= items.length) break;
        visibleItems.push({
          item: items[index],
          index,
          top: row * safeRowHeight,
          left: ((col / columns) * 100).toFixed(4) + '%',
        });
      }
    }
    return { visibleItems, totalHeight, startRow, endRow, columnCount: columns, rowHeight: safeRowHeight };
  }, [items, columns, safeRowHeight, scrollTop, containerHeight, overscan]);

  return useMemo(() => ({ ...grid, containerRef, measureRef }), [grid, measureRef]);
}

export { useVirtualGrid };
