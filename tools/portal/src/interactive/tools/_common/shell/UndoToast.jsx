---
title: "_common — UndoToast"
purpose: |
  The toast useUndoToast() shows after a destructive action succeeded:
  "<what was done> | Undo". ToolShell owns its state and timer; this only
  draws one of four phases:
    offer    the action is done; Undo runs the reverse request
    running  the reverse request is in flight
    done     it was undone
    failed   undoing failed: says so, with what the user can do, and stays
             until dismissed (role="alert")
  Outside the failed phase it has no role of its own: ToolShell puts it in a
  role="status" region that stays in the page. Pointer over it or focus in
  it holds the countdown (onHold); focus that has nowhere to be lands on it.
---

import { useEffect, useRef } from 'react';

const t = (zh, en) => (window.__t || ((_z, e) => e))(zh, en);

const box = {
  position: 'fixed', bottom: 'var(--da-space-6)', left: '50%', transform: 'translateX(-50%)',
  zIndex: 1900,
  display: 'flex', alignItems: 'center', gap: 'var(--da-space-3)', flexWrap: 'wrap',
  maxWidth: 'calc(100vw - 2rem)',
  padding: 'var(--da-space-3) var(--da-space-4)',
  borderRadius: 'var(--da-radius-md)',
  backgroundColor: 'var(--da-color-toast-bg)',
  color: 'var(--da-color-toast-fg)',
  boxShadow: 'var(--da-shadow-modal)',
  fontSize: 'var(--da-font-size-sm-md)',
};
const failedBox = { ...box, backgroundColor: 'var(--da-color-error-soft)', color: 'var(--da-color-error-text)', border: '1px solid var(--da-color-error)' };
const action = {
  minHeight: '1.75rem', minWidth: '1.75rem',
  padding: 'var(--da-space-1) var(--da-space-3)',
  borderRadius: 'var(--da-radius-sm)',
  border: '1px solid currentColor',
  background: 'transparent', color: 'inherit',
  fontWeight: 'var(--da-font-weight-semibold)',
  cursor: 'pointer',
};

function UndoToast({ toast, onUndo, onDismiss, onHold, boxRef }) {
  const failed = toast.phase === 'failed';
  const undoRef = useRef(null);
  const dismissRef = useRef(null);
  // A new toast, or a new phase, whose trigger is gone (focus fell to
  // <body>, or the focused element was removed: the deleted row's button)
  // takes focus itself, so a keyboard user can still reach Undo. So does
  // focus left on the box after the running phase.
  useEffect(() => {
    const a = document.activeElement;
    if (a && a !== document.body && a.isConnected && a !== boxRef.current) return;
    (undoRef.current || dismissRef.current || boxRef.current)?.focus();
  }, [toast.id, toast.phase, boxRef]);
  const hold = onHold || (() => {});
  return (
    <div
      ref={boxRef}
      // Focusable only while it has no button (running), so focus that was
      // on Undo stays in the toast; never a click target of its own.
      tabIndex={toast.phase === 'running' ? -1 : undefined}
      role={failed ? 'alert' : undefined}
      data-testid="undo-toast"
      data-phase={toast.phase}
      style={failed ? failedBox : box}
      onMouseEnter={() => hold('hover', true)}
      onMouseLeave={() => hold('hover', false)}
      onFocus={() => hold('focus', true)}
      onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) hold('focus', false); }}
    >
      <span>{toast.text}</span>
      {toast.phase === 'offer' && (
        <button ref={undoRef} type="button" style={action} onClick={onUndo}>{toast.undoLabel || t('復原', 'Undo')}</button>
      )}
      {toast.phase !== 'running' && (
        <button ref={dismissRef} type="button" style={action} aria-label={t('關閉通知', 'Dismiss')} onClick={onDismiss}>✕</button>
      )}
    </div>
  );
}

export { UndoToast };
