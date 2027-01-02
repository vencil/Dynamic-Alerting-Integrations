---
title: "_common — WizardShell"
purpose: |
  The chrome every step wizard shares: the step bar, the current step's
  content (inside a per-step ErrorBoundary when `boundaryScope` is given)
  and the Back / Next row. The step rule lives in ../hooks/useWizard.js;
  this component only renders it, so a wizard cannot draw a step bar that
  jumps ahead.

  Props:
    wizard         the object useWizard returns
    steps          the same steps array passed to useWizard ({ id, label() })
    testIdPrefix   `<prefix>-step-<id>` on each step button, `<prefix>-next`
                   on Next
    navLabel       accessible name of the step bar (default "Wizard progress")
    boundaryScope  optional; wraps the content in
                   <ErrorBoundary scope="<boundaryScope>/step/<id>">, keyed by
                   step id, so a render error in one step leaves the chrome
                   (and Back) working
    footerStart    optional node at the start of the button row (Reset)
    onNext         optional; replaces next() on the Next button, which then
                   stays enabled (deployment-wizard explains a blocked Next
                   instead of disabling it). It must call wizard.next() itself.
    finish         optional { label, onClick }: the button shown on the last
                   step in place of Next
    lastStepNote   optional node shown on the last step when there is no
                   `finish`
    hideBackOnFirst optional; no Back button on the first step (where it
                   could only ever be disabled)
    nextHint       optional node shown in place of a Next that cannot be
                   used yet (`<prefix>-next-hint`), for a wizard whose step
                   moves on by itself once a choice is made
    children       the current step's content

  Closure deps: window.__t for the Back / Next labels.
---

import React from 'react';
import { ErrorBoundary } from './ErrorBoundary.jsx';

const t = window.__t || ((zh, en) => en);

const STEP_BASE = 'px-3 py-1.5 text-xs font-medium rounded-full border transition-colors';
const STEP_ACTIVE = 'border-[color:var(--da-color-accent)] bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)]';
const STEP_DONE = 'border-[color:var(--da-color-success)] bg-[color:var(--da-color-success-soft)] text-[color:var(--da-color-success)]';
const STEP_TODO = 'border-[color:var(--da-color-surface-border)] bg-[color:var(--da-color-surface)] text-[color:var(--da-color-muted)]';
const NEXT_CLASS = 'px-4 py-2 text-sm font-medium rounded bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)] hover:bg-[color:var(--da-color-accent-hover)] disabled:opacity-40 disabled:cursor-not-allowed';

function WizardShell({
  wizard, steps, testIdPrefix, navLabel, boundaryScope,
  footerStart, onNext, finish, lastStepNote, hideBackOnFirst, nextHint, children,
}) {
  const { index, step, isFirst, isLast } = wizard;

  const content = boundaryScope ? (
    <ErrorBoundary key={step.id} scope={`${boundaryScope}/step/${step.id}`}>{children}</ErrorBoundary>
  ) : children;

  const back = isFirst && hideBackOnFirst ? null : (
    <button
      type="button"
      onClick={wizard.back}
      disabled={isFirst}
      className="px-4 py-2 text-sm text-[color:var(--da-color-muted)] hover:text-[color:var(--da-color-fg)] disabled:opacity-40"
    >
      <span aria-hidden="true">← </span>{t('上一步', 'Back')}
    </button>
  );

  let forward = null;
  if (!isLast && nextHint && !onNext && !wizard.canNext) {
    forward = (
      <span className="text-sm text-[color:var(--da-color-muted)]" data-testid={testIdPrefix ? `${testIdPrefix}-next-hint` : undefined}>
        {nextHint}
      </span>
    );
  } else if (!isLast) {
    forward = (
      <button
        type="button"
        onClick={onNext || wizard.next}
        disabled={!onNext && !wizard.canNext}
        data-testid={testIdPrefix ? `${testIdPrefix}-next` : undefined}
        className={NEXT_CLASS}
      >
        {t('下一步', 'Next')}<span aria-hidden="true"> →</span>
      </button>
    );
  } else if (finish) {
    forward = (
      <button type="button" onClick={finish.onClick} className={NEXT_CLASS}>
        {finish.label}<span aria-hidden="true"> →</span>
      </button>
    );
  } else if (lastStepNote) {
    forward = <span className="text-sm text-[color:var(--da-color-muted)]">{lastStepNote}</span>;
  }

  return (
    <>
      <nav aria-label={navLabel || t('精靈進度', 'Wizard progress')} className="flex flex-wrap gap-2">
        {steps.map((s, i) => (
          <button
            key={s.id}
            type="button"
            onClick={() => wizard.goTo(i)}
            disabled={!wizard.canGoTo(i)}
            aria-current={i === index ? 'step' : undefined}
            data-testid={testIdPrefix ? `${testIdPrefix}-step-${s.id}` : undefined}
            className={`${STEP_BASE} ${i === index ? STEP_ACTIVE : i < index ? STEP_DONE : STEP_TODO} disabled:opacity-60`}
          >
            {s.label()}
          </button>
        ))}
      </nav>

      {content}

      <div className="flex justify-between items-center pt-2">
        {footerStart ? (
          <>
            {footerStart}
            <div className="flex items-center gap-2">{back}{forward}</div>
          </>
        ) : (
          // An empty start keeps Next (or its hint) at the end of the row.
          <>{back || <span />}{forward}</>
        )}
      </div>
    </>
  );
}

export { WizardShell };
