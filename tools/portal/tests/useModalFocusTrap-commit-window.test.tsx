/**
 * #4928: Esc closes a modal from the moment it is on screen.
 *
 * The trap used to install its keydown listener (and move focus) in a passive
 * effect. A render that React does not run inside act() — the batch dialog
 * resolving from its lazy chunk, in the browser and in tests — commits the
 * DOM first and runs passive effects in a later task, so there was a window
 * in which the dialog was visible and Esc did nothing. The tenant-manager
 * lifecycle test pressed Esc in that window in 6 of 240 runs on main.
 *
 * This test opens the window on purpose: it renders outside act() and
 * presses Esc from a MutationObserver callback, i.e. as soon as the dialog
 * is in the DOM and before any later task runs.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createRoot, type Root } from 'react-dom/client';
import { useModalFocusTrap } from '../src/interactive/tools/_common/hooks/useModalFocusTrap.js';

function Dialog({ onClose }: { onClose: () => void }) {
  const ref = useModalFocusTrap(true, onClose);
  return (
    <div role="dialog" aria-modal="true">
      <div ref={ref} tabIndex={-1}><button type="button">ok</button></div>
    </div>
  );
}

describe('useModalFocusTrap — the commit window (#4928)', () => {
  let host: HTMLDivElement;
  let root: Root;
  let actEnv: unknown;

  beforeEach(() => {
    // Outside act(), as the browser runs it: React may defer passive effects.
    actEnv = (globalThis as any).IS_REACT_ACT_ENVIRONMENT;
    (globalThis as any).IS_REACT_ACT_ENVIRONMENT = false;
    host = document.createElement('div');
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(() => {
    root.unmount();
    host.remove();
    (globalThis as any).IS_REACT_ACT_ENVIRONMENT = actEnv;
  });

  it('Esc pressed as soon as the dialog is in the DOM closes it, and focus is already inside', async () => {
    const onClose = vi.fn();
    const seen = new Promise<{ focusInside: boolean }>((resolveSeen) => {
      const observer = new MutationObserver(() => {
        const dialog = host.querySelector('[role="dialog"]');
        if (!dialog) return;
        observer.disconnect();
        const focusInside = dialog.contains(document.activeElement);
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
        resolveSeen({ focusInside });
      });
      observer.observe(host, { childList: true, subtree: true });
    });
    root.render(<Dialog onClose={onClose} />);
    const { focusInside } = await seen;
    expect(focusInside).toBe(true);
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
