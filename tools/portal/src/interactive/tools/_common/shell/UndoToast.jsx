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
---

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

function UndoToast({ toast, onUndo, onDismiss }) {
  const failed = toast.phase === 'failed';
  return (
    <div
      role={failed ? 'alert' : 'status'}
      aria-live={failed ? 'assertive' : 'polite'}
      data-testid="undo-toast"
      data-phase={toast.phase}
      style={failed ? failedBox : box}
    >
      <span>{toast.text}</span>
      {toast.phase === 'offer' && (
        <button type="button" style={action} onClick={onUndo}>{toast.undoLabel || t('復原', 'Undo')}</button>
      )}
      {toast.phase !== 'running' && (
        <button type="button" style={action} aria-label={t('關閉通知', 'Dismiss')} onClick={onDismiss}>✕</button>
      )}
    </div>
  );
}

export { UndoToast };
