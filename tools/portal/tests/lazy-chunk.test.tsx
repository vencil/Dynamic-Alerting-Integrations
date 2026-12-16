/**
 * lazyChunk (#4868 P5): a chunk that loads renders its export; one that
 * cannot be fetched renders the reload prompt in its place, never reloads by
 * itself, and still lets a dialog close; a module without the named export
 * is a bug and throws.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import React, { Suspense, Component } from 'react';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { lazyChunk } from '../src/interactive/tools/_common/components/lazy-chunk.jsx';

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

class Catch extends Component<{ children: React.ReactNode }, { err: string | null }> {
  state = { err: null as string | null };
  static getDerivedStateFromError(e: Error) { return { err: e.message }; }
  render() { return this.state.err ? <div data-testid="caught">{this.state.err}</div> : this.props.children; }
}

const mount = (Lazy: React.ComponentType<Record<string, unknown>>, props: Record<string, unknown> = {}) =>
  render(<Catch><Suspense fallback={<div>loading</div>}><Lazy {...props} /></Suspense></Catch>);

describe('lazyChunk', () => {
  it('renders the named export of a chunk that loads', async () => {
    const Hello = ({ who }: { who: string }) => <p>hello {who}</p>;
    mount(lazyChunk(() => Promise.resolve({ Hello }), 'Hello'), { who: 'tenant' });
    expect(await screen.findByText('hello tenant')).toBeTruthy();
    expect(screen.queryByTestId('chunk-load-failed')).toBeNull();
  });

  it('renders the reload prompt when the chunk cannot be fetched, and does not reload', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const reload = vi.fn();
    vi.stubGlobal('location', { ...window.location, reload });
    const onClose = vi.fn();
    mount(lazyChunk(() => Promise.reject(new TypeError('Failed to fetch dynamically imported module')), 'X'), { onClose });
    const box = await screen.findByTestId('chunk-load-failed');
    expect(box.getAttribute('role')).toBe('alert');
    expect(screen.queryByTestId('caught')).toBeNull();
    expect(reload).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Reload' }));
    expect(reload).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId('chunk-load-failed')).toBeNull();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('does not take focus, and Close hides it with no onClose (an inline part)', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    render(<><input data-testid="filter" /><Catch><Suspense fallback={null}>
      {React.createElement(lazyChunk(() => Promise.reject(new Error('404')), 'X'))}</Suspense></Catch></>);
    screen.getByTestId('filter').focus();
    await screen.findByTestId('chunk-load-failed');
    expect(document.activeElement).toBe(screen.getByTestId('filter'));
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByTestId('chunk-load-failed')).toBeNull();
  });

  it('throws when the module lacks the named export (a bug, not a deploy)', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    mount(lazyChunk(() => Promise.resolve({ Other: () => null }), 'Missing'));
    expect((await screen.findByTestId('caught')).textContent).toContain('no export "Missing"');
    expect(screen.queryByTestId('chunk-load-failed')).toBeNull();
  });
});
