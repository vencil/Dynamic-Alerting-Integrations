---
title: "Getting Started"
lang: en
---

import React, { useState, useEffect, useRef, useCallback } from "react";
import { useWizard } from "../interactive/tools/_common/hooks/useWizard.js";
import { WizardShell } from "../interactive/tools/_common/components/WizardShell.jsx";
import { GOALS, stepHref, findGoal } from "./wizard/journeys.js";
import { ROLES, findRole } from "./wizard/roles.js";
import { readInitialState, writeUrl, loadProgress, saveProgress, doneKey } from "./wizard/state.js";

// The one onboarding entry point: who you are → what you want to do → the
// one to three tools or documents to open next. Everything it routes is data:
// the roles are the tool registry's (./wizard/roles.js), the goals and steps
// are in ./wizard/journeys.js; this file only renders that table.

const t = window.__t || ((zh, en) => en);

const STEPS = [
  { id: "role", label: () => t("角色", "Role") },
  { id: "goal", label: () => t("目標", "Goal") },
  { id: "next", label: () => t("下一步", "Next steps") },
];

const CARD = "w-full text-left p-4 rounded-lg border-2 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--da-color-focus-ring)]";
const CARD_ON = "border-[color:var(--da-color-accent)] bg-[color:var(--da-color-accent-soft)]";
const CARD_OFF = "border-[color:var(--da-color-surface-border)] bg-[color:var(--da-color-surface)] hover:border-[color:var(--da-color-accent)]";
const QUIET_BUTTON = "px-3 py-2 text-sm rounded border border-[color:var(--da-color-surface-border)] text-[color:var(--da-color-muted)] hover:text-[color:var(--da-color-fg)]";

function ChoiceCard({ selected, onSelect, icon, label, desc, testId }) {
  return (
    <button type="button" onClick={onSelect} aria-pressed={selected} data-testid={testId} className={`${CARD} ${selected ? CARD_ON : CARD_OFF}`}>
      {icon && <span className="block text-2xl mb-2" aria-hidden="true">{icon}</span>}
      <span className="block text-base font-semibold text-[color:var(--da-color-fg)]">{label}</span>
      <span className="block mt-1 text-sm text-[color:var(--da-color-muted)]">{desc}</span>
    </button>
  );
}

function NextStep({ step, index, done, onToggle }) {
  const isTool = !!step.tool;
  const checkboxId = `gs-done-${step.id}`;
  return (
    <li className={`p-4 rounded-lg border ${done ? "border-[color:var(--da-color-success)] bg-[color:var(--da-color-success-soft)]" : "border-[color:var(--da-color-surface-border)] bg-[color:var(--da-color-surface)]"}`}>
      <div className="flex items-start gap-3">
        <input
          id={checkboxId}
          type="checkbox"
          checked={done}
          onChange={onToggle}
          className="mt-1 w-5 h-5 shrink-0 cursor-pointer"
          aria-label={t(`標記第 ${index + 1} 步已完成：${step.label}`, `Mark step ${index + 1} done: ${step.label}`)}
        />
        <div className="flex-1 min-w-0">
          <a
            href={stepHref(step, window.__DA_LANG)}
            target={isTool ? undefined : "_blank"}
            rel={isTool ? undefined : "noopener noreferrer"}
            data-testid={`gs-link-${step.id}`}
            className="text-base font-semibold text-[color:var(--da-color-accent)] hover:underline underline-offset-4"
          >
            {index + 1}. {step.label}<span aria-hidden="true"> →</span>
          </a>
          <span className="ml-2 text-xs text-[color:var(--da-color-muted)]">
            {isTool ? t("互動工具", "Interactive tool") : t("文件（另開分頁）", "Document (opens a new tab)")}
          </span>
          <p className="mt-1 text-sm text-[color:var(--da-color-muted)]">{step.why}</p>
          {step.note && (
            <p className="mt-2 text-xs p-2 rounded bg-[color:var(--da-color-warning-soft)] text-[color:var(--da-color-warning-text)]">{step.note}</p>
          )}
        </div>
      </div>
    </li>
  );
}

export default function GettingStartedWizard() {
  const [initial] = useState(() => readInitialState(ROLES, GOALS));
  const [role, setRole] = useState(initial.role);
  const [goal, setGoal] = useState(initial.goal);
  const [done, setDone] = useState(() => loadProgress().done);

  const canAdvance = (i) => (i === 0 ? !!findRole(role) : i === 1 ? !!findGoal(role, goal) : true);
  const startAt = initial.goal ? 2 : initial.role ? 1 : 0;
  const wizard = useWizard(STEPS, canAdvance, startAt);

  // Picking a card moves on once the choice has rendered (next() reads the
  // check of the render it was created in).
  const advancePending = useRef(false);
  useEffect(() => {
    if (advancePending.current && wizard.canNext) {
      advancePending.current = false;
      wizard.next();
    }
  });

  useEffect(() => {
    writeUrl(role, goal);
    saveProgress({ role, goal, done });
  }, [role, goal, done]);

  // Keyboard and screen-reader users land on the new step's heading.
  const headingRef = useRef(null);
  const firstPaint = useRef(true);
  useEffect(() => {
    if (firstPaint.current) { firstPaint.current = false; return; }
    if (headingRef.current) headingRef.current.focus();
  }, [wizard.index]);

  const pickRole = (id) => {
    if (id !== role) setGoal(null);
    setRole(id);
    advancePending.current = true;
    if (window.__flowSave) window.__flowSave({ role: id });
  };
  const pickGoal = (id) => {
    setGoal(id);
    advancePending.current = true;
  };
  const startOver = useCallback(() => {
    setRole(null);
    setGoal(null);
    wizard.reset();
  }, [wizard]);

  const roleObj = findRole(role);
  const goalObj = findGoal(role, goal);
  const goalSteps = goalObj ? goalObj.steps : [];
  const doneCount = goalSteps.filter((s) => done[doneKey(role, goal, s.id)]).length;
  const toggleDone = (stepId) => {
    const key = doneKey(role, goal, stepId);
    setDone((prev) => {
      const next = { ...prev };
      if (next[key]) delete next[key]; else next[key] = true;
      return next;
    });
  };
  const clearDone = () => setDone((prev) => {
    const prefix = doneKey(role, goal, "");
    return Object.fromEntries(Object.entries(prev).filter(([k]) => !k.startsWith(prefix)));
  });

  const heading = "text-xl font-bold text-[color:var(--da-color-fg)] focus:outline-none";
  let body = null;
  if (wizard.step.id === "role") {
    body = (
      <section className="space-y-4">
        <h2 ref={headingRef} tabIndex={-1} className={heading}>{t("你的角色是？", "What is your role?")}</h2>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          {ROLES.map((r) => (
            <ChoiceCard key={r.id} selected={role === r.id} onSelect={() => pickRole(r.id)} icon={r.icon} label={r.label} desc={r.desc} testId={`gs-role-${r.id}`} />
          ))}
        </div>
      </section>
    );
  } else if (wizard.step.id === "goal") {
    body = (
      <section className="space-y-4">
        <h2 ref={headingRef} tabIndex={-1} className={heading}>{t("你想完成什麼？", "What do you want to get done?")}</h2>
        <p className="text-sm text-[color:var(--da-color-muted)]">{roleObj && roleObj.label}</p>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {(GOALS[role] || []).map((g) => (
            <ChoiceCard key={g.id} selected={goal === g.id} onSelect={() => pickGoal(g.id)} label={g.label} desc={g.desc} testId={`gs-goal-${g.id}`} />
          ))}
        </div>
      </section>
    );
  } else if (goalObj) {
    body = (
      <section className="space-y-4">
        <h2 ref={headingRef} tabIndex={-1} className={heading}>{goalObj.label}</h2>
        <p className="text-sm text-[color:var(--da-color-muted)]" data-testid="gs-progress">
          {t(`依序完成下面幾步；已完成 ${doneCount}／${goalSteps.length}。勾選會記在這個瀏覽器。`, `Work through these in order; ${doneCount} of ${goalSteps.length} done. Your ticks are kept in this browser.`)}
        </p>
        <ol className="space-y-3">
          {goalSteps.map((s, i) => (
            <NextStep key={s.id} step={s} index={i} done={!!done[doneKey(role, goal, s.id)]} onToggle={() => toggleDone(s.id)} />
          ))}
        </ol>
        {doneCount > 0 && (
          <button type="button" onClick={clearDone} className={QUIET_BUTTON}>{t("清除這個目標的勾選", "Clear the ticks for this goal")}</button>
        )}
      </section>
    );
  }

  return (
    <div className="max-w-4xl mx-auto px-4 py-8 space-y-6">
      <header>
        <h1 className="text-2xl sm:text-3xl font-bold text-[color:var(--da-color-fg)]">{t("從這裡開始", "Getting started")}</h1>
        <p className="mt-2 text-[color:var(--da-color-muted)]">
          {t("回答兩個問題，取得接下來該開的工具或文件。", "Answer two questions and get the tools or documents to open next.")}
        </p>
      </header>
      <div className="bg-[color:var(--da-color-surface)] rounded-lg border border-[color:var(--da-color-surface-border)] p-4 sm:p-6 space-y-6">
        <WizardShell
          wizard={wizard}
          steps={STEPS}
          testIdPrefix="gs"
          navLabel={t("入門進度", "Getting started progress")}
          boundaryScope="wizard"
          // Picking a card moves on by itself: Back on the first step and a
          // disabled Next before a pick could only ever be inert.
          hideBackOnFirst
          nextHint={t("選一張卡片繼續", "Pick a card to continue")}
          footerStart={wizard.isFirst ? null : (
            <button type="button" onClick={startOver} className={QUIET_BUTTON}>{t("重新開始", "Start over")}</button>
          )}
        >
          {body}
        </WizardShell>
      </div>
    </div>
  );
}
