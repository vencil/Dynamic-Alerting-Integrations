/**
 * Unit tests for useVirtualGrid hook — Vitest next-batch (PR-2 of expansion).
 *
 * Hook contract from `_common/hooks/useVirtualGrid.js`:
 *   - Given items[], rowHeight, columnCount, returns
 *     { visibleItems, totalHeight, startRow, endRow, containerRef }
 *     (containerRef is a callback ref for the scrolling container).
 *   - visibleItems is the windowed slice (overscan-padded) plus
 *     positioning info (top px, left as CSS percentage).
 *   - totalHeight = ceil(items.length / columnCount) * rowHeight.
 *   - Subscribes to container scroll + ResizeObserver for height updates.
 *
 * jsdom limitations:
 *   - ResizeObserver is NOT in jsdom by default — we stub it where needed.
 *   - container.scrollTop is settable but doesn't trigger native scroll —
 *     we dispatch the scroll event manually.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, render, screen, act, fireEvent } from '@testing-library/react';
import { useRef, useLayoutEffect } from 'react';
import { useVirtualGrid } from '../src/interactive/tools/_common/hooks/useVirtualGrid.js';

/** Build a flat items array of N strings 'item-0', 'item-1', ... */
function makeItems(n: number): string[] {
  return Array.from({ length: n }, (_, i) => `item-${i}`);
}

/**
 * Build a wrapper hook that attaches a real DOM element (jsdom) through the
 * hook's callback ref, so the production effects can call addEventListener
 * + read clientHeight without crashing.
 */
function useGridHarness(opts: {
  items: string[];
  rowHeight?: number;
  columnCount?: number;
  overscan?: number;
  clientHeight?: number;
}) {
  const grid = useVirtualGrid({
    items: opts.items,
    rowHeight: opts.rowHeight ?? 100,
    columnCount: opts.columnCount ?? 3,
    overscan: opts.overscan,
  });
  const attached = useRef(false);
  useLayoutEffect(() => {
    if (attached.current) return;
    attached.current = true;
    const div = document.createElement('div');
    Object.defineProperty(div, 'clientHeight', {
      configurable: true,
      get: () => opts.clientHeight ?? 800,
    });
    grid.containerRef(div);
  });
  return { grid };
}

/**
 * The tenant-manager shape: the first render is a loading screen, so the
 * scroll container mounts only on a LATER render. Tracking must bind then.
 */
function LateContainerGrid({ loading, items }: { loading: boolean; items: string[] }) {
  const grid = useVirtualGrid({ items, rowHeight: 100, columnCount: 1, overscan: 0 });
  if (loading) return <p>loading</p>;
  return (
    <div ref={grid.containerRef} data-testid="scroller" style={{ height: 300, overflowY: 'auto' }}>
      <div style={{ height: grid.totalHeight }}>
        {grid.visibleItems.map(({ item }) => <span key={item}>{item}</span>)}
      </div>
    </div>
  );
}

describe('useVirtualGrid', () => {
  let originalRO: any;

  beforeEach(() => {
    // Stub ResizeObserver to a no-op so the production effect doesn't
    // crash in jsdom. Tests that need to exercise the resize path
    // dispatch their own setContainerHeight via re-render.
    originalRO = (globalThis as any).ResizeObserver;
    (globalThis as any).ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  });

  afterEach(() => {
    (globalThis as any).ResizeObserver = originalRO;
  });

  // ─────────────────────────────────────────────────────────────────
  // totalHeight
  // ─────────────────────────────────────────────────────────────────

  it('totalHeight = ceil(items / columnCount) * rowHeight', () => {
    const { result } = renderHook(() =>
      useGridHarness({ items: makeItems(10), rowHeight: 100, columnCount: 3 }),
    );
    // 10 items / 3 cols = 4 rows (ceil) → 400
    expect(result.current.grid.totalHeight).toBe(400);
  });

  it('totalHeight is 0 for empty items', () => {
    const { result } = renderHook(() =>
      useGridHarness({ items: [], rowHeight: 100, columnCount: 3 }),
    );
    expect(result.current.grid.totalHeight).toBe(0);
  });

  it('handles single column (columnCount=1) — every item is a row', () => {
    const { result } = renderHook(() =>
      useGridHarness({ items: makeItems(5), rowHeight: 50, columnCount: 1 }),
    );
    expect(result.current.grid.totalHeight).toBe(250);
  });

  // ─────────────────────────────────────────────────────────────────
  // visibleItems window
  // ─────────────────────────────────────────────────────────────────

  it('initial render at scrollTop=0 shows the top window + overscan', () => {
    // 100 items, 3 cols → 34 rows. clientHeight=300 / row=100 → 3 visible rows
    // + overscan=2 → up to row 4 (5 rows total). 5 rows × 3 cols = 15 cards.
    const { result } = renderHook(() =>
      useGridHarness({
        items: makeItems(100),
        rowHeight: 100,
        columnCount: 3,
        clientHeight: 300,
        overscan: 2,
      }),
    );
    // Initial container measure happens after the effect; default
    // effectiveHeight=800 from the conservative-fallback branch.
    expect(result.current.grid.startRow).toBe(0);
    // visibleItems should be a contiguous prefix.
    const indices = result.current.grid.visibleItems.map((v) => v.index);
    expect(indices[0]).toBe(0);
    // Indices monotonic.
    for (let i = 1; i < indices.length; i++) {
      expect(indices[i]).toBe(indices[i - 1] + 1);
    }
  });

  it('visibleItems carry top + left positioning info', () => {
    const { result } = renderHook(() =>
      useGridHarness({ items: makeItems(6), rowHeight: 100, columnCount: 3 }),
    );
    const first = result.current.grid.visibleItems[0];
    expect(first).toMatchObject({
      item: 'item-0',
      index: 0,
      top: 0,
    });
    // left is "0.0000%" formatted (rounded to 4 decimals).
    expect(first.left).toBe('0.0000%');
  });

  it('visibleItems left positions are evenly spaced across columns', () => {
    const { result } = renderHook(() =>
      useGridHarness({ items: makeItems(3), rowHeight: 100, columnCount: 3 }),
    );
    const lefts = result.current.grid.visibleItems.map((v) => v.left);
    expect(lefts).toEqual([
      '0.0000%',
      '33.3333%',
      '66.6667%',
    ]);
  });

  it('visibleItems top advances by rowHeight per row', () => {
    const { result } = renderHook(() =>
      useGridHarness({ items: makeItems(6), rowHeight: 100, columnCount: 3 }),
    );
    const tops = Array.from(
      new Set(result.current.grid.visibleItems.map((v) => v.top)),
    );
    expect(tops).toEqual([0, 100]);
  });

  // ─────────────────────────────────────────────────────────────────
  // Defensive math (Math.max(1, …))
  // ─────────────────────────────────────────────────────────────────

  it('clamps columnCount=0 to 1 (defensive — every item becomes its own row)', () => {
    const { result } = renderHook(() =>
      useGridHarness({ items: makeItems(3), rowHeight: 100, columnCount: 0 }),
    );
    // safeColumnCount=1 → 3 rows of 1.
    expect(result.current.grid.totalHeight).toBe(300);
  });

  it('clamps rowHeight=0 to 1 (defensive — totalHeight = rowCount × 1)', () => {
    const { result } = renderHook(() =>
      useGridHarness({ items: makeItems(5), rowHeight: 0, columnCount: 2 }),
    );
    // safeRowHeight=1 → 3 rows × 1 = 3.
    expect(result.current.grid.totalHeight).toBe(3);
  });

  // ─────────────────────────────────────────────────────────────────
  // Window bounds — endRow caps at last row
  // ─────────────────────────────────────────────────────────────────

  it('endRow capped at last row (does not over-render past items)', () => {
    const { result } = renderHook(() =>
      useGridHarness({
        items: makeItems(6),
        rowHeight: 100,
        columnCount: 3,
        // 6 items / 3 cols = 2 rows. clientHeight=800 + overscan=2 would
        // ask for row 9, but the cap brings it back to row 1 (last).
      }),
    );
    expect(result.current.grid.endRow).toBe(1);
    expect(result.current.grid.visibleItems).toHaveLength(6);
  });

  it('startRow never goes negative (overscan can ask for row -2 at scrollTop=0)', () => {
    const { result } = renderHook(() =>
      useGridHarness({
        items: makeItems(60),
        rowHeight: 100,
        columnCount: 3,
        overscan: 5,
      }),
    );
    expect(result.current.grid.startRow).toBe(0);
  });

  // ─────────────────────────────────────────────────────────────────
  // Returned items match input by reference
  // ─────────────────────────────────────────────────────────────────

  it('returned visibleItems[].item references same objects as input array', () => {
    const items = [{ id: 'a' }, { id: 'b' }, { id: 'c' }];
    const { result } = renderHook(() =>
      useGridHarness({ items, rowHeight: 100, columnCount: 3 }),
    );
    expect(result.current.grid.visibleItems[0].item).toBe(items[0]);
    expect(result.current.grid.visibleItems[1].item).toBe(items[1]);
    expect(result.current.grid.visibleItems[2].item).toBe(items[2]);
  });

  // ─────────────────────────────────────────────────────────────────
  // ResizeObserver-absent fallback
  // ─────────────────────────────────────────────────────────────────

  it('no crash when ResizeObserver is undefined (older-browser fallback)', () => {
    delete (globalThis as any).ResizeObserver;
    expect(() => {
      renderHook(() =>
        useGridHarness({ items: makeItems(3), rowHeight: 100, columnCount: 3 }),
      );
    }).not.toThrow();
  });

  // ─────────────────────────────────────────────────────────────────
  // Scroll tracking binds to a container that mounts after a loading
  // screen (the container is absent from the first render)
  // ─────────────────────────────────────────────────────────────────

  it('a container mounted after a loading render still tracks scroll', () => {
    const items = makeItems(100);
    const { rerender } = render(<LateContainerGrid loading items={items} />);
    rerender(<LateContainerGrid loading={false} items={items} />);
    expect(screen.queryByText('item-0')).not.toBeNull();
    expect(screen.queryByText('item-60')).toBeNull();
    const scroller = screen.getByTestId('scroller');
    act(() => {
      scroller.scrollTop = 6000;
      fireEvent.scroll(scroller);
    });
    // Row 60 is now in the window; row 0 has left it.
    expect(screen.queryByText('item-60')).not.toBeNull();
    expect(screen.queryByText('item-0')).toBeNull();
  });
});

// The column count follows the container's width, and a cell taller than
// the starting row height raises every row's pitch, so cards never overlap.
describe('useVirtualGrid — columns from width, rows from measured cells', () => {
  let originalRO: any;
  let observers: Array<{ cb: (e: any[]) => void; targets: Element[]; released: Element[] }>;
  beforeEach(() => {
    originalRO = (globalThis as any).ResizeObserver;
    observers = [];
    (globalThis as any).ResizeObserver = class {
      rec: { cb: (e: any[]) => void; targets: Element[]; released: Element[] };
      constructor(cb: (e: any[]) => void) { this.rec = { cb, targets: [], released: [] }; observers.push(this.rec); }
      observe(t: Element) { this.rec.targets.push(t); }
      unobserve(t: Element) { this.rec.released.push(t); }
      disconnect() {}
    };
  });
  afterEach(() => { (globalThis as any).ResizeObserver = originalRO; });

  function useWidthHarness(width: number, items: string[]) {
    const grid = useVirtualGrid({ items, rowHeight: 100, minColumnWidth: 300 });
    const attached = useRef(false);
    useLayoutEffect(() => {
      if (attached.current) return;
      attached.current = true;
      const div = document.createElement('div');
      Object.defineProperty(div, 'clientHeight', { configurable: true, get: () => 600 });
      Object.defineProperty(div, 'clientWidth', { configurable: true, get: () => width });
      grid.containerRef(div);
    });
    return grid;
  }

  it.each([[350, 1], [610, 2], [960, 3], [1300, 4]])('width %i → %i column(s)', (width, cols) => {
    const { result } = renderHook(() => useWidthHarness(width, makeItems(20)));
    expect(result.current.columnCount).toBe(cols);
    const lefts = new Set(result.current.visibleItems.map((v) => v.left));
    expect(lefts.size).toBe(cols);
  });

  it('a container resize changes the column count', () => {
    const { result } = renderHook(() => useWidthHarness(960, makeItems(20)));
    expect(result.current.columnCount).toBe(3);
    const containerObserver = observers[0];
    act(() => { containerObserver.cb([{ contentRect: { width: 400, height: 600 } }]); });
    expect(result.current.columnCount).toBe(1);
  });

  it('a measured cell taller than rowHeight sets every row\'s pitch', () => {
    const { result } = renderHook(() => useWidthHarness(960, makeItems(9)));
    expect(result.current.rowHeight).toBe(100);
    const cell = document.createElement('div');
    Object.defineProperty(cell, 'offsetHeight', { configurable: true, get: () => 237.4 });
    act(() => { result.current.measureRef(cell); });
    expect(result.current.rowHeight).toBe(238);
    expect(result.current.totalHeight).toBe(3 * 238);
    expect(result.current.visibleItems[3].top).toBe(238);
  });

  it('a later resize of a cell is reported too; a shorter one never lowers the pitch', () => {
    const { result } = renderHook(() => useWidthHarness(960, makeItems(9)));
    const cell = document.body.appendChild(document.createElement('div'));
    act(() => { result.current.measureRef(cell); });
    const cellObserver = observers[observers.length - 1];
    act(() => { cellObserver.cb([{ target: cell, borderBoxSize: [{ blockSize: 300 }] }]); });
    expect(result.current.rowHeight).toBe(300);
    act(() => { cellObserver.cb([{ target: cell, borderBoxSize: [{ blockSize: 150 }] }]); });
    expect(result.current.rowHeight).toBe(300);
    cell.remove();
  });

  // React 18 calls a callback ref with null on unmount, never with the node,
  // so a scrolled-past cell would stay observed for the grid's lifetime.
  it('a cell that leaves the document is unobserved, and its 0 height is not reported', () => {
    const { result } = renderHook(() => useWidthHarness(960, makeItems(9)));
    const kept = document.body.appendChild(document.createElement('div'));
    const gone = document.body.appendChild(document.createElement('div'));
    act(() => { result.current.measureRef(kept); result.current.measureRef(gone); });
    const cellObserver = observers[observers.length - 1];
    gone.remove();
    act(() => {
      cellObserver.cb([
        { target: gone, borderBoxSize: [{ blockSize: 0 }] },
        { target: kept, borderBoxSize: [{ blockSize: 260 }] },
      ]);
    });
    expect(cellObserver.released).toEqual([gone]);
    expect(result.current.rowHeight).toBe(260);
    kept.remove();
  });
});
