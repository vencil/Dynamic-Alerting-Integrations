/**
 * What a tool asks of the page around it (ToolShell.jsx): which capability
 * banner to show, a confirmation dialog, and an undo toast. Each hook works
 * outside a ToolShell too (a unit test rendering the tool alone, or a tool
 * mounted inside another tool's modal): no banner, `canWrite` true, and a
 * confirm / undo that says it has no page to show itself on.
 *
 *   useCapabilities()  -> { mode, canWrite, reasons, describedBy }
 *       mode: 'live' | 'readonly' | 'offline' | 'demo', or null when the
 *       tool has reported nothing (most tools: they write nowhere).
 *       canWrite: mode is null or 'live'. A write control sets
 *       `disabled={!canWrite}` and `aria-describedby={describedBy}`, which
 *       names the banner that says why.
 *   useReportCapability(cap)
 *       cap = { mode, reasons: [string] } | null. The banner shows the last
 *       reported value while the reporting component is mounted.
 *   useConfirm() -> confirm(opts) -> Promise<boolean>
 *       opts = { title, body, consequence, confirmLabel, cancelLabel,
 *                tone: 'danger' | 'default' }. Resolves false on cancel / Esc.
 *   useUndoToast() -> showUndo(opts)
 *       opts = { message, undoLabel, onUndo: async () => ({ ok, message }),
 *                undoneMessage }. onUndo runs the reverse request; a result
 *       that is not ok is shown as a failure that stays until dismissed.
 */
import { createContext, useContext, useEffect, useMemo } from 'react';

const BANNER_ID = 'da-capability-banner';
const MODES = ['live', 'readonly', 'offline', 'demo'];

const CapabilityContext = createContext({ capability: null, report: () => {} });

function noShell(what) {
  // Outside a ToolShell there is no dialog to ask with: refuse, never assume yes.
  console.error(`[DA] ${what} needs the page's ToolShell; the action was not taken.`);
}
const ConfirmContext = createContext(async () => {
  noShell('useConfirm');
  return false;
});
const UndoContext = createContext(() => noShell('useUndoToast'));

function useCapabilities() {
  const { capability } = useContext(CapabilityContext);
  const mode = capability && MODES.includes(capability.mode) ? capability.mode : null;
  return {
    mode,
    canWrite: mode === null || mode === 'live',
    reasons: (capability && capability.reasons) || [],
    describedBy: mode && mode !== 'live' ? BANNER_ID : undefined,
  };
}

function useReportCapability(cap) {
  const { report } = useContext(CapabilityContext);
  // The value, not the object's identity: a caller builds a new one each render.
  const key = cap ? JSON.stringify([cap.mode, cap.reasons || []]) : '';
  const stable = useMemo(() => (key ? JSON.parse(key) : null), [key]);
  useEffect(() => {
    report(stable ? { mode: stable[0], reasons: stable[1] } : null);
    return () => report(null);
  }, [stable, report]);
}

function useConfirm() {
  return useContext(ConfirmContext);
}

function useUndoToast() {
  return useContext(UndoContext);
}

export {
  BANNER_ID, MODES,
  CapabilityContext, ConfirmContext, UndoContext,
  useCapabilities, useReportCapability, useConfirm, useUndoToast,
};
