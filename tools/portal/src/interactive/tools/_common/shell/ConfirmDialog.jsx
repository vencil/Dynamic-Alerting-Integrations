---
title: "_common — ConfirmDialog"
purpose: |
  The one confirmation dialog of the portal (useConfirm() opens it; ToolShell
  renders it). It always says what will happen (`consequence`, including when
  it takes effect); a destructive action has tone 'danger' and a verb on its
  button ("Delete group"), never "OK".

  Focus: on open it goes to Cancel for 'danger' and to the confirm button
  otherwise; Tab stays inside; Esc cancels; on close it goes back to the
  element that had it. Keys are handled on the dialog itself and stopped
  there, not on `document` (useModalFocusTrap's way): the dialog can open over
  another modal (the custom-alerts editor) whose own document listener would
  otherwise also see the Esc and the Tab.
---

import { useEffect, useRef } from 'react';

const t = (zh, en) => (window.__t || ((_z, e) => e))(zh, en);

const FOCUSABLE = 'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

const backdrop = {
  position: 'fixed', inset: 0, zIndex: 2000,
  backgroundColor: 'var(--da-color-modal-backdrop)',
  display: 'flex', alignItems: 'center', justifyContent: 'center',
  padding: 'var(--da-space-4)',
};
const panel = {
  backgroundColor: 'var(--da-color-surface)',
  color: 'var(--da-color-fg)',
  border: '1px solid var(--da-color-surface-border)',
  borderRadius: 'var(--da-radius-lg)',
  boxShadow: 'var(--da-shadow-modal)',
  padding: 'var(--da-space-6)',
  width: '100%', maxWidth: '28rem',
};
const titleStyle = { fontSize: 'var(--da-font-size-lg)', fontWeight: 'var(--da-font-weight-bold)', marginBottom: 'var(--da-space-3)' };
const textStyle = { fontSize: 'var(--da-font-size-sm-md)', lineHeight: 1.5, marginBottom: 'var(--da-space-3)' };
const consequenceStyle = {
  ...textStyle,
  padding: 'var(--da-space-3)',
  borderRadius: 'var(--da-radius-md)',
  backgroundColor: 'var(--da-color-warning-soft)',
  color: 'var(--da-color-fg)',
  borderLeft: 'var(--da-space-1) solid var(--da-color-warning)',
};
const dangerConsequence = { ...consequenceStyle, backgroundColor: 'var(--da-color-error-soft)', borderLeftColor: 'var(--da-color-error)' };
const actions = { display: 'flex', justifyContent: 'flex-end', gap: 'var(--da-space-2)', flexWrap: 'wrap', marginTop: 'var(--da-space-4)' };
const button = {
  minHeight: '2.25rem',
  padding: 'var(--da-space-2) var(--da-space-4)',
  borderRadius: 'var(--da-radius-md)',
  fontSize: 'var(--da-font-size-sm-md)',
  fontWeight: 'var(--da-font-weight-medium)',
  cursor: 'pointer',
};
const cancelStyle = { ...button, backgroundColor: 'var(--da-color-tag-bg)', color: 'var(--da-color-tag-fg)', border: '1px solid var(--da-color-surface-border)' };
const confirmStyle = { ...button, backgroundColor: 'var(--da-color-accent)', color: 'var(--da-color-accent-fg)', border: '1px solid var(--da-color-accent)' };
const dangerStyle = { ...button, backgroundColor: 'var(--da-color-error-soft)', color: 'var(--da-color-error-text)', border: '1px solid var(--da-color-error)' };

function ConfirmDialog({ request, onResolve }) {
  const panelRef = useRef(null);
  const cancelRef = useRef(null);
  const confirmRef = useRef(null);
  const danger = request.tone === 'danger';

  useEffect(() => {
    const trigger = document.activeElement;
    (danger ? cancelRef : confirmRef).current?.focus();
    return () => {
      if (trigger && trigger !== document.body && typeof trigger.focus === 'function' && document.contains(trigger)) {
        trigger.focus();
      }
    };
  }, [danger]);

  const onKeyDown = (e) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      e.preventDefault();
      onResolve(false);
      return;
    }
    if (e.key !== 'Tab') return;
    e.stopPropagation();
    const items = panelRef.current ? Array.from(panelRef.current.querySelectorAll(FOCUSABLE)) : [];
    if (items.length === 0) return;
    const first = items[0];
    const last = items[items.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  };

  return (
    <div style={backdrop} onMouseDown={(e) => { if (e.target === e.currentTarget) onResolve(false); }}>
      <div
        ref={panelRef}
        role={danger ? 'alertdialog' : 'dialog'}
        aria-modal="true"
        aria-labelledby="da-confirm-title"
        aria-describedby={request.body ? 'da-confirm-body da-confirm-consequence' : 'da-confirm-consequence'}
        data-testid="confirm-dialog"
        data-tone={danger ? 'danger' : 'default'}
        style={panel}
        onKeyDown={onKeyDown}
      >
        <h2 id="da-confirm-title" style={titleStyle}>{request.title}</h2>
        {request.body && <p id="da-confirm-body" style={textStyle}>{request.body}</p>}
        <p id="da-confirm-consequence" data-testid="confirm-consequence" style={danger ? dangerConsequence : consequenceStyle}>
          {request.consequence}
        </p>
        <div style={actions}>
          <button ref={cancelRef} type="button" style={cancelStyle} onClick={() => onResolve(false)}>
            {request.cancelLabel || t('取消', 'Cancel')}
          </button>
          <button ref={confirmRef} type="button" style={danger ? dangerStyle : confirmStyle} onClick={() => onResolve(true)}>
            {request.confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

export { ConfirmDialog };
