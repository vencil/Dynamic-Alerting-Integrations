---
title: "_common — lazyChunk"
purpose: |
  How the portal loads code on demand (#4868 P5). Every `import()` in the
  bundled source sits in a tool's `lazy-parts.js`, as the body of
  `lazyChunk(() => import(...), name)`; eslint.config.mjs refuses `import()`
  anywhere else, and tests/no-direct-dynamic-import.test.ts checks the shape
  of every lazy-parts.js.

  Why: a chunk's file name carries a content hash, and a rolling update
  (two pods on two versions) or an old tab opened before a deploy asks for
  a chunk the server no longer has: the import() rejects. Before this
  helper React.lazy rethrew, and the tool's ErrorBoundary replaced the
  whole tool, form included. Now the part that failed to load renders a
  notice instead: the portal may have been updated (or could not be
  reached), with a Reload button. It never reloads by itself (owner ruling 2026-12-15: an
  automatic reload drops unsaved input).

  Usage: <tool>/lazy-parts.js exports one const per part, set to
    lazyChunk(() => import('./components/Modal.jsx'), 'Modal')
  (the shape is in that file's header), and the tool imports it:
    import { Modal } from './<tool>/lazy-parts.js';
    <Suspense fallback={...}>{open && <Modal onClose={close} />}</Suspense>
  *name* is the module's named export to render. The notice gets the props
  the real part would have: Close hides it and calls `onClose` when one is
  given, so a dialog that could not load is dismissed too. It is a
  role="alert" region and does not move focus (WAI-ARIA alert pattern).
  Known limit: two parts that fail at once show two notices in the same
  place, one over the other.

  Closure deps: none.
---

import { lazy, useState } from 'react';

const BOX_STYLE = {
  position: 'fixed',
  insetInline: 0,
  bottom: 'var(--da-space-4)',
  margin: '0 auto',
  maxWidth: '32rem',
  zIndex: 1000,
  display: 'flex',
  flexWrap: 'wrap',
  alignItems: 'center',
  gap: 'var(--da-space-2)',
  padding: 'var(--da-space-3) var(--da-space-4)',
  border: 'thin solid var(--da-color-error)',
  borderRadius: 'var(--da-radius-md)',
  background: 'var(--da-color-surface)',
  color: 'var(--da-color-fg)',
  fontSize: 'var(--da-font-size-base)',
};
const TEXT_STYLE = { flex: '1 1 16rem' };
const BUTTON_STYLE = {
  padding: 'var(--da-space-1) var(--da-space-3)',
  border: 'thin solid var(--da-color-accent)',
  borderRadius: 'var(--da-radius-md)',
  cursor: 'pointer',
  fontSize: 'var(--da-font-size-base)',
};
const RELOAD_STYLE = {
  ...BUTTON_STYLE,
  background: 'var(--da-color-accent)',
  color: 'var(--da-color-accent-fg)',
};
const CLOSE_STYLE = {
  ...BUTTON_STYLE,
  background: 'transparent',
  color: 'var(--da-color-accent)',
};

/**
 * What renders in place of a part whose code could not be loaded. Close hides
 * the notice (and closes the dialog, when the part has an onClose), so an
 * inline part with no onClose cannot leave it stuck over the page. It does not
 * take focus: an inline part mounts on a plain selection, and moving focus
 * there would pull the user out of what they were typing.
 */
function ChunkLoadFailed({ onClose }) {
  const t = window.__t || ((zh, en) => en);
  const [open, setOpen] = useState(true);
  if (!open) return null;
  const close = () => { setOpen(false); if (onClose) onClose(); };
  return (
    <div role="alert" data-testid="chunk-load-failed" style={BOX_STYLE}>
      <span style={TEXT_STYLE}>
        {t('入口網站可能已更新，或暫時連不上，這個畫面無法載入。請先保存手上的內容，再重新整理頁面。',
          'The portal may have been updated, or could not be reached, and this view could not load. Save any unsaved input, then reload the page.')}
      </span>
      <button type="button" style={RELOAD_STYLE} onClick={() => window.location.reload()}>
        {t('重新整理', 'Reload')}
      </button>
      <button type="button" style={CLOSE_STYLE} onClick={close}>
        {t('關閉', 'Close')}
      </button>
    </div>
  );
}

/**
 * React.lazy over *load* (a `() => import(...)`), rendering the module's
 * export *name*. When the import rejects, ChunkLoadFailed renders instead.
 * A chunk that 404s (a deploy renamed it), a network failure and a chunk
 * that threw while it started all reject the import; this code does not tell
 * them apart, so all three get the notice. React.lazy keeps the result, so
 * only a reload retries.
 * A module that loads but lacks *name* is a bug in the caller: it throws.
 */
function lazyChunk(load, name) {
  return lazy(() => load().then(
    (m) => {
      if (!(name in m)) throw new Error(`lazyChunk: the module has no export "${name}"`);
      return { default: m[name] };
    },
    (err) => {
      console.error('[DA] Could not load part of the page (the portal may have been updated):', err);
      return { default: ChunkLoadFailed };
    },
  ));
}

export { lazyChunk };
