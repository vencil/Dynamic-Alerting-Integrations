---
title: "_common — useWizard hook"
purpose: |
  The step mechanism every step wizard shares (alert-builder, routing-trace,
  cicd-setup-wizard, deployment-wizard, operator-setup-wizard,
  rbac-setup-wizard, and the getting-started wizard). Rendering is <WizardShell> in
  ../components/WizardShell.jsx.

  The rule it holds: a step is reached forward only through next(), which
  asks canAdvance(index) first; the step bar goes back only, to a step at
  or before the current one. A step after the current one cannot be
  reached by goTo — not even one visited earlier, because going back may
  have changed an answer that step depends on, and only next() re-checks
  it. (A step bar that could jump to any step skipped every check and
  reached Review with an empty selection.)

  Params:
    steps        array of { id, label }; may change between renders
                 (deployment-wizard hides a step) — the index is clamped
    canAdvance   (index) => bool, the check next() asks; default: always
    initialIndex optional step to open on (a deep link); the wizard opens
                 on the furthest step at or before it whose earlier steps
                 all pass canAdvance, so a link cannot skip a check either

  Returns:
    index, step, isFirst, isLast, canNext,
    next()       advance one step when canNext; returns whether it moved
    back()       one step back (no-op on the first)
    goTo(i)      move to step i only when 0 <= i <= index
    canGoTo(i)   whether goTo(i) would move (the step bar disables the rest)
    reset()      back to the first step
---

import { useState, useCallback } from 'react';

// Whether the step bar may move from `current` to `target`: back (or stay)
// only.
function canGoToStep(target, current) {
  return Number.isInteger(target) && target >= 0 && target <= current;
}

// The furthest step at or before `target` that next() could have reached.
function reachableStart(target, steps, canAdvance) {
  const last = Math.max(0, steps.length - 1);
  const want = Number.isInteger(target) ? Math.min(Math.max(0, target), last) : 0;
  let i = 0;
  while (i < want && (canAdvance ? !!canAdvance(i) : true)) i += 1;
  return i;
}

function useWizard(steps, canAdvance, initialIndex) {
  const [raw, setRaw] = useState(() => reachableStart(initialIndex, steps, canAdvance));
  const last = Math.max(0, steps.length - 1);
  const index = Math.min(raw, last);
  const canNext = index < last && (canAdvance ? !!canAdvance(index) : true);

  const next = useCallback(() => {
    if (!canNext) return false;
    setRaw(index + 1);
    return true;
  }, [canNext, index]);
  const back = useCallback(() => setRaw(Math.max(0, index - 1)), [index]);
  const goTo = useCallback((i) => { if (canGoToStep(i, index)) setRaw(i); }, [index]);
  const reset = useCallback(() => setRaw(0), []);

  return {
    index,
    step: steps[index],
    isFirst: index === 0,
    isLast: index === last,
    canNext,
    next,
    back,
    goTo,
    canGoTo: (i) => canGoToStep(i, index),
    reset,
  };
}

export { useWizard };
