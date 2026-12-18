---
title: "_common — useModalFocusTrap hook"
purpose: |
  Modal focus trap + escape-key + auto-focus management. Hoisted above
  the `if (loading) return` early return in PR #150 (commit 2caddc2)
  to fix Rules-of-Hooks #310 — the original placement after the early
  return meant the FIRST render registered fewer hooks than the SECOND
  render once loading flipped false.

  Extracted from tenant-manager.jsx in PR-2d Phase 2 (#153). Owns
  `modalRef` and the focus-trap effects. Returns the ref for the
  caller to attach to the modal-content `<div ref={modalRef}>`.

  Closure dependencies (received via params):
    - modalType:    null | 'maintenance' | 'silent' | etc. — when
                    truthy, the trap activates (auto-focuses, traps
                    Tab cycling, handles Esc).
    - setModalType: ESC closes the modal by calling setModalType(null).
                    Read through a ref, so the latest one is called even
                    when the caller passes a new function every render.

  Behavior contract: identical to the inline version. ARIA / keyboard
  semantics preserved — Esc closes, Tab cycles within focusable
  descendants of modalRef.current, focus auto-applies on open.

  Focus restoration (TRK-335, WCAG 2.4.3 Focus Order): on open the hook
  remembers the element that had focus (the trigger that launched the
  modal), and on close/unmount it hands focus back to it — so keyboard
  and screen-reader users return to where they were instead of being
  dropped at the top of the document. The restore is guarded: if the
  trigger unmounted while the modal was open it is skipped, never thrown.

  Timing (#4928): focus and the Esc/Tab listener are set in a layout
  effect, so they hold from the commit that shows the modal (a passive
  effect left a window, after a lazy chunk resolved, in which Esc did
  nothing); focus goes back in a passive cleanup, after the commit, where
  React's own focus restore cannot undo it. Both follow open/closed, not
  the modalType value.
---

import { useRef, useEffect, useLayoutEffect } from "react";  // TRK-233 ESM import

function useModalFocusTrap(modalType, setModalType) {
  const modalRef = useRef(null);
  const triggerRef = useRef(null);
  // Esc reads the latest close callback through a ref: the listener below is
  // set once per open, so a callback captured in its closure would be the
  // one from the render that opened the modal, not the current one.
  const setModalTypeRef = useRef(setModalType);
  setModalTypeRef.current = setModalType;
  // Both effects follow open/closed, not the value: switching from one modal
  // type to another keeps the modal open, so neither re-runs (a re-run would
  // let the old passive cleanup hand focus back to the trigger while open).
  const open = Boolean(modalType);

  // Focus and Esc: a layout effect, not useEffect (#4928). It runs in the
  // same task as the commit that puts the modal on screen. A passive effect
  // can run a task later (a render outside act(), such as a modal resolving
  // from its lazy chunk), and in between the modal was visible while focus
  // was still outside it and Esc did nothing.
  useLayoutEffect(() => {
    if (open && modalRef.current) {
      // Capture the trigger BEFORE we steal focus into the modal, so the
      // passive cleanup below can return focus to it on close.
      triggerRef.current = document.activeElement;
      modalRef.current.focus();
      const handleKeyDown = (e) => {
        if (e.key === 'Escape') {
          setModalTypeRef.current(null);
          return;
        }
        // Focus trap: cycle Tab within modal
        if (e.key === 'Tab' && modalRef.current) {
          // :not([disabled]) on the disable-able elements — a disabled control
          // is not focusable, so including it would make document.activeElement
          // never equal `last`/`first` and let Tab escape the trap.
          const focusable = modalRef.current.querySelectorAll(
            'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"]):not([disabled])'
          );
          if (focusable.length === 0) return;
          const first = focusable[0];
          const last = focusable[focusable.length - 1];
          if (e.shiftKey) {
            if (document.activeElement === first) { e.preventDefault(); last.focus(); }
          } else {
            if (document.activeElement === last) { e.preventDefault(); first.focus(); }
          }
        }
      };
      document.addEventListener('keydown', handleKeyDown);
      return () => document.removeEventListener('keydown', handleKeyDown);
    }
  }, [open]);

  // Returning focus: a passive cleanup, after the commit. React saves the
  // focused element before a commit and puts it back after (restoreSelection);
  // a focus() from a layout cleanup runs inside that span and is undone.
  useEffect(() => {
    if (open) {
      const trigger = triggerRef.current;
      return () => {
        // WCAG 2.4.3: return focus to the launching trigger. Guard for the
        // trigger having unmounted while the modal was open (e.g. the list
        // row that opened it got filtered away) — only refocus a real,
        // still-connected, focusable element, and never document.body.
        if (
          trigger &&
          trigger !== document.body &&
          typeof trigger.focus === 'function' &&
          document.contains(trigger)
        ) {
          trigger.focus();
        }
      };
    }
  }, [open]);

  return modalRef;
}

export { useModalFocusTrap };
