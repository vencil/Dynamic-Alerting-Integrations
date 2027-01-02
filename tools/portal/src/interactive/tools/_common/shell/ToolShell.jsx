---
title: "_common — ToolShell"
purpose: |
  The page around every portal tool (entries/mount-tool.jsx wraps each one):
    - one header row: a link back to the Hub (its own item, never laid over
      the tool's title), the tool's name, and the help / language / theme
      buttons. The buttons run the loader's own functions
      (`window.__daChrome`, docs/assets/jsx-loader.html), so the keyboard
      shortcuts and the buttons do the same thing;
    - one capability banner, at most: what the tool reported with
      useReportCapability (live / read-only / offline / demo), the reasons
      folded under "Details";
    - `#tool-content` round the tool itself, where the loader's skip link goes;
    - the confirmation dialog (useConfirm) and the undo toast (useUndoToast).
  The hooks are in shell-context.js.
---

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { BANNER_ID, CapabilityContext, ConfirmContext, UndoContext, MODES } from './shell-context.js';
import { ConfirmDialog } from './ConfirmDialog.jsx';
import { UndoToast } from './UndoToast.jsx';

const t = (zh, en) => (window.__t || ((_z, e) => e))(zh, en);
const chrome = () => window.__daChrome || {};

// How long the Undo offer stays, and the "undone" note after it.
const UNDO_MS = 10000;
const DONE_MS = 6000;

const THEME_ICONS = { light: '☀️', dark: '🌙', system: '💻' };
const themeLabel = (mode) => ({
  light: t('主題：淺色（點擊切換）', 'Theme: light (click to change)'),
  dark: t('主題：深色（點擊切換）', 'Theme: dark (click to change)'),
  system: t('主題：跟隨系統（點擊切換）', 'Theme: system (click to change)'),
}[mode] || t('切換主題', 'Change theme'));

const header = {
  display: 'flex', alignItems: 'center', justifyContent: 'space-between',
  gap: 'var(--da-space-3)', flexWrap: 'wrap',
  padding: 'var(--da-space-2) var(--da-space-4)',
  borderBottom: '1px solid var(--da-color-surface-border)',
  backgroundColor: 'var(--da-color-surface)',
  color: 'var(--da-color-fg)',
  fontSize: 'var(--da-font-size-sm)',
};
const crumbs = { display: 'flex', alignItems: 'center', gap: 'var(--da-space-2)', minWidth: 0, flexWrap: 'wrap' };
const backLink = {
  display: 'inline-flex', alignItems: 'center', gap: 'var(--da-space-1)', minHeight: '1.75rem',
  padding: 'var(--da-space-1) var(--da-space-2)',
  borderRadius: 'var(--da-radius-sm)',
  color: 'var(--da-color-accent)', textDecoration: 'none',
  fontWeight: 'var(--da-font-weight-medium)',
};
const current = { color: 'var(--da-color-muted)', fontWeight: 'var(--da-font-weight-medium)' };
const toolbar = { display: 'flex', alignItems: 'center', gap: 'var(--da-space-1)' };
const toolButton = {
  minHeight: '2rem', minWidth: '2rem',
  padding: '0 var(--da-space-2)',
  borderRadius: 'var(--da-radius-md)',
  border: '1px solid var(--da-color-surface-border)',
  backgroundColor: 'var(--da-color-surface)',
  color: 'var(--da-color-fg)',
  fontSize: 'var(--da-font-size-xs-sm)',
  cursor: 'pointer',
};

const bannerBase = {
  margin: 'var(--da-space-3) var(--da-space-4) 0',
  padding: 'var(--da-space-2) var(--da-space-4)',
  borderRadius: 'var(--da-radius-md)',
  fontSize: 'var(--da-font-size-sm-md)',
  color: 'var(--da-color-fg)',
};
const BANNER_STYLE = {
  live: { ...bannerBase, backgroundColor: 'var(--da-color-success-soft)', border: '1px solid var(--da-color-success)' },
  readonly: { ...bannerBase, backgroundColor: 'var(--da-color-warning-soft)', border: '1px solid var(--da-color-warning)' },
  offline: { ...bannerBase, backgroundColor: 'var(--da-color-warning-soft)', border: '1px solid var(--da-color-warning)' },
  demo: { ...bannerBase, backgroundColor: 'var(--da-color-info-soft)', border: '1px solid var(--da-color-accent)' },
};
const headline = (mode) => ({
  live: t('即時資料：變更會直接寫入 tenant-api。', 'Live data: changes are written to tenant-api.'),
  readonly: t('唯讀：可以檢視，寫入功能已停用。', 'Read-only: you can look, but writing is off.'),
  offline: t('離線資料：不是即時狀態，寫入功能已停用。', 'Offline data: not live, and writing is off.'),
  demo: t('示範資料：內容不是真的，寫入功能已停用。', 'Demo data: nothing here is real, and writing is off.'),
}[mode]);

function CapabilityBanner({ capability }) {
  if (!capability || !MODES.includes(capability.mode)) return null;
  const { mode } = capability;
  const reasons = capability.reasons || [];
  return (
    <div id={BANNER_ID} role="status" data-testid="capability-banner" data-mode={mode} style={BANNER_STYLE[mode]}>
      <strong style={{ fontWeight: 'var(--da-font-weight-semibold)' }}>{headline(mode)}</strong>
      {reasons.length > 0 && (
        <details style={{ marginTop: 'var(--da-space-1)' }}>
          <summary style={{ cursor: 'pointer' }}>{t('詳情', 'Details')}</summary>
          <ul style={{ margin: 'var(--da-space-1) 0 0', paddingLeft: 'var(--da-space-5)' }}>
            {reasons.map((r) => <li key={r}>{r}</li>)}
          </ul>
        </details>
      )}
    </div>
  );
}

function ShellHeader({ title, titleRef }) {
  const [theme, setTheme] = useState(() => window.__DA_THEME_PREF || 'system');
  useEffect(() => {
    const onChange = (e) => setTheme(e.detail || window.__DA_THEME_PREF || 'system');
    window.addEventListener('da:themechange', onChange);
    return () => window.removeEventListener('da:themechange', onChange);
  }, []);
  const name = title && typeof title === 'object' ? t(title.zh || title.en, title.en || title.zh) : title;
  const zh = window.__DA_LANG === 'zh';
  return (
    <header data-testid="tool-shell-header" style={header}>
      <nav aria-label={t('頁面位置', 'Breadcrumb')} style={crumbs}>
        <a href="../interactive/index.html" style={backLink}>
          <span aria-hidden="true">←</span>
          {window.__FLOW_NAME ? t('結束導覽', 'Exit flow') : t('所有工具', 'All tools')}
        </a>
        {name && (
          <>
            <span aria-hidden="true" style={current}>/</span>
            {/* tabIndex -1: where focus goes when the undo toast it was in closes. */}
            <span ref={titleRef} tabIndex={-1} aria-current="page" style={current}>{name}</span>
          </>
        )}
      </nav>
      <div role="toolbar" aria-label={t('頁面設定', 'Page settings')} style={toolbar}>
        <button type="button" id="kbd-hint" style={toolButton} aria-label={t('說明：鍵盤快捷鍵', 'Help: keyboard shortcuts')}
          title={t('鍵盤快捷鍵（?）', 'Keyboard shortcuts (?)')} onClick={() => chrome().showShortcuts?.()}>?</button>
        <button type="button" id="lang-toggle" style={toolButton} lang={zh ? 'en' : 'zh'}
          aria-label={zh ? 'EN – Switch to English' : '中文 – 切換成中文'} onClick={() => chrome().toggleLang?.()}>
          {zh ? 'EN' : '中文'}
        </button>
        <button type="button" id="theme-toggle" style={toolButton} aria-label={themeLabel(theme)} title={themeLabel(theme)}
          onClick={() => { const next = chrome().cycleTheme?.(); if (next) setTheme(next); }}>
          <span aria-hidden="true">{THEME_ICONS[theme] || THEME_ICONS.system}</span>
        </button>
      </div>
    </header>
  );
}

function useConfirmHost() {
  const [request, setRequest] = useState(null);
  const resolver = useRef(null);
  const confirm = useCallback((opts) => new Promise((resolve) => {
    if (resolver.current) resolver.current(false); // a newer question replaces an open one
    resolver.current = resolve;
    setRequest({ ...opts });
  }), []);
  const resolve = useCallback((ok) => {
    const r = resolver.current;
    resolver.current = null;
    setRequest(null);
    if (r) r(ok);
  }, []);
  return { request, confirm, resolve };
}

function useUndoHost(titleRef) {
  const [toast, setToast] = useState(null);
  const timer = useRef(null);
  const offer = useRef(null);
  // Each toast's number: an Undo that answers after a newer toast came up
  // leaves that toast alone (its own offer is still open).
  const generation = useRef(0);
  // The toast's box, so closing it can tell whether focus was inside.
  const boxRef = useRef(null);
  // Pointer over the toast, or focus in it, holds the countdown; leaving
  // both resumes it with the time that was left (WCAG 2.2.1).
  const holds = useRef({ hover: false, focus: false });
  const deadline = useRef(0);
  const remaining = useRef(null);
  const held = () => holds.current.hover || holds.current.focus;
  const clear = () => { clearTimeout(timer.current); timer.current = null; };
  const close = () => {
    clear();
    remaining.current = null;
    // Focus inside the toast goes to the tool's name, not to <body>.
    if (boxRef.current && boxRef.current.contains(document.activeElement) && titleRef.current) {
      titleRef.current.focus();
    }
    holds.current = { hover: false, focus: false };
    setToast(null);
  };
  const closeRef = useRef(close);
  closeRef.current = close;
  const closeAfter = (ms) => {
    clear();
    if (held()) { remaining.current = ms; return; }
    remaining.current = null;
    deadline.current = Date.now() + ms;
    timer.current = setTimeout(() => { timer.current = null; closeRef.current(); }, ms);
  };
  useEffect(() => clear, []);

  const hold = useCallback((what, on) => {
    const was = held();
    holds.current = { ...holds.current, [what]: on };
    const now = held();
    if (!was && now && timer.current) {
      remaining.current = Math.max(0, deadline.current - Date.now());
      clear();
    } else if (was && !now && remaining.current !== null) {
      closeAfter(remaining.current);
    }
  }, []);

  const showUndo = useCallback((opts) => {
    generation.current += 1;
    offer.current = opts;
    holds.current = { hover: false, focus: false };
    setToast({ id: generation.current, phase: 'offer', text: opts.message, undoLabel: opts.undoLabel });
    closeAfter(UNDO_MS);
  }, []);
  const undo = useCallback(async () => {
    const opts = offer.current;
    if (!opts) return;
    offer.current = null;
    clear();
    remaining.current = null;
    const mine = generation.current;
    setToast({ id: mine, phase: 'running', text: t('正在復原…', 'Undoing…') });
    let r;
    try {
      r = await opts.onUndo();
    } catch (e) {
      r = { ok: false, message: String((e && e.message) || e) };
    }
    if (generation.current !== mine) return;
    if (r && r.ok) {
      setToast({ id: mine, phase: 'done', text: opts.undoneMessage || t('已復原。', 'Undone.') });
      closeAfter(DONE_MS);
    } else {
      const why = r && r.message ? ` ${r.message}` : '';
      setToast({ id: mine, phase: 'failed', text: (opts.failedMessage || t('復原失敗：剛才的動作仍然有效。', 'Undo failed: what you did still stands.')) + why });
    }
  }, []);
  const dismiss = useCallback(() => { offer.current = null; closeRef.current(); }, []);
  return { toast, showUndo, undo, dismiss, hold, boxRef };
}

function ToolShell({ title, children }) {
  const [capability, setCapability] = useState(null);
  const capabilityValue = useMemo(() => ({ capability, report: setCapability }), [capability]);
  const { request, confirm, resolve } = useConfirmHost();
  const titleRef = useRef(null);
  const { toast, showUndo, undo, dismiss, hold, boxRef } = useUndoHost(titleRef);
  const failed = toast && toast.phase === 'failed';
  const toastEl = toast && <UndoToast toast={toast} onUndo={undo} onDismiss={dismiss} onHold={hold} boxRef={boxRef} />;
  return (
    <CapabilityContext.Provider value={capabilityValue}>
      <ConfirmContext.Provider value={confirm}>
        <UndoContext.Provider value={showUndo}>
          <ShellHeader title={title} titleRef={titleRef} />
          <CapabilityBanner capability={capability} />
          {/* Where the loader's skip link puts focus (page-loader.js). */}
          <div id="tool-content">{children}</div>
          {request && <ConfirmDialog request={request} onResolve={resolve} />}
          {/* The live region is always in the page and only its content
              changes: a region inserted together with its text is often not
              read. A failed undo is an alert of its own instead. */}
          <div role="status" aria-live="polite" data-testid="undo-live">{!failed && toastEl}</div>
          {failed && toastEl}
        </UndoContext.Provider>
      </ConfirmContext.Provider>
    </CapabilityContext.Provider>
  );
}

export { ToolShell };
