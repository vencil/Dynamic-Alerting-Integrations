---
title: "Tenant Manager — ThresholdAdd"
purpose: |
  What ThresholdsModal puts beside a base key so a tenant can write a key it
  has not written yet: its critical tier, or a threshold for one app version.
  Which keys may have either comes from the threshold registry
  (threshold-rows.js addCritical / versions).

  AddThreshold({ row, drafts, observed, onAdd, onOpenVersions })
    the buttons, and the reason beside a button that cannot be used now.
  VersionStatus({ versions })
    GET /tenants/{id}/versions: whether the version thresholds in effect
    match the versions the tenant's pods run. A deployment that gives
    tenant-api no Prometheus address answers 503 FEDERATION_NOT_CONFIGURED: said as "cannot tell",
    never as "nothing is wrong".
---

import React, { useId, useState } from 'react';
import { addBlockedReason, versionKey, versionProblem } from '../utils/threshold-rows.js';

const t = window.__t || ((zh, en) => en);

const btn = 'px-2 py-1 text-xs rounded-md border border-[color:var(--da-color-surface-border)] disabled:opacity-50';
const muted = 'text-xs text-[color:var(--da-color-muted)]';
const warn = 'text-xs text-[color:var(--da-color-warning-text)]';

const LINE = { muted, warn };

const REPO_BASE = 'https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main';
const GUIDE = { zh: 'docs/scenarios/version-aware-thresholds.md', en: 'docs/scenarios/version-aware-thresholds.en.md' };

const BLOCKED = {
  base_off: (key) => t(`不能加：${key} 已關閉，會連同它的其他閾值一起關閉。`, `Cannot add: ${key} is off, which also turns off its other thresholds.`),
  base_critical: (key) => t(`不能加：${key} 已寫成「數字:critical」，本身就是 critical 閾值。先改成只填數字。`,
    `Cannot add: ${key} is written as "number:critical", so it already is the critical threshold. Change it to a plain number first.`),
};

const VERSION_PROBLEM = {
  format: () => t('版本只能用小寫英數與 . _ -，而且要以英數開頭。', 'A version is lowercase letters, digits and . _ -, starting with a letter or digit.'),
  reserved: () => t('default 是保留字：不分版本的閾值就是上面那個鍵。', 'default is reserved: the threshold for every other version is the key above.'),
  exists: () => t('這個版本已經有閾值了。', 'This version already has a threshold.'),
};

function VersionForm({ row, observed, onAdd, onClose }) {
  const id = useId();
  const [text, setText] = useState('');
  const version = text.trim();
  const problem = version ? versionProblem(row.versions, version) : '';
  const unseen = version && !problem && observed && !observed.includes(version);
  function submit(e) {
    e.preventDefault();
    e.stopPropagation();
    if (!version || problem) return;
    onAdd(row, versionKey(row.key, version));
    onClose();
  }
  return (
    <form className="mt-1 flex flex-wrap items-center gap-2" onSubmit={submit} data-testid={`version-form-${row.key}`}>
      <label className="text-xs flex flex-wrap items-center gap-2">
        {t('版本（app.kubernetes.io/version）', 'Version (app.kubernetes.io/version)')}
        <input
          className="w-32 px-2 py-1 text-sm font-mono rounded-md border border-[color:var(--da-color-surface-border)] bg-[color:var(--da-color-surface)]"
          value={text}
          list={observed ? `${id}-seen` : undefined}
          aria-invalid={Boolean(problem) || undefined}
          aria-describedby={`${id}-hint`}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      {observed && <datalist id={`${id}-seen`}>{observed.map((v) => <option key={v} value={v} />)}</datalist>}
      <button type="submit" className={btn} disabled={!version || Boolean(problem)}>{t('加入', 'Add')}</button>
      <button type="button" className={btn} onClick={onClose}>{t('取消', 'Cancel')}</button>
      <span id={`${id}-hint`} className={problem || unseen ? warn : muted}>
        {problem && VERSION_PROBLEM[problem]()}
        {unseen && t(`現在沒有 Pod 在跑 ${version}：確認沒有打錯，或等它上線。`, `No pod runs ${version} now: check the spelling, or expect it to take effect at rollout.`)}
      </span>
    </form>
  );
}

function AddThreshold({ row, drafts, observed, onAdd, onOpenVersions }) {
  const [open, setOpen] = useState(false);
  if (!row.addCritical && !row.versions) return null;
  const criticalBlocked = row.addCritical ? addBlockedReason(row, drafts, 'critical') : '';
  const versionBlocked = row.versions ? addBlockedReason(row, drafts, 'version') : '';
  const blocked = criticalBlocked || versionBlocked;
  return (
    <div className="mt-1">
      <div className="flex flex-wrap items-center gap-2">
        {row.addCritical && (
          <button type="button" className={btn} disabled={Boolean(criticalBlocked)}
            aria-label={t(`替 ${row.key} 加上 critical`, `Add critical for ${row.key}`)}
            aria-describedby={criticalBlocked ? `th-${row.key}-blocked` : undefined}
            onClick={() => onAdd(row, row.addCritical.key)}>
            {t('加上 critical', 'Add critical')}
          </button>
        )}
        {row.versions && !open && (
          <button type="button" className={btn} disabled={Boolean(versionBlocked)}
            aria-label={t(`替 ${row.key} 加上版本閾值`, `Add version threshold for ${row.key}`)}
            aria-describedby={versionBlocked ? `th-${row.key}-blocked` : undefined}
            onClick={() => { setOpen(true); onOpenVersions(); }}>
            {t('加上版本閾值', 'Add version threshold')}
          </button>
        )}
        {blocked && <span id={`th-${row.key}-blocked`} className={muted} data-testid={`blocked-${row.key}`}>{BLOCKED[blocked](row.key)}</span>}
      </div>
      {open && !versionBlocked && <VersionForm row={row} observed={observed} onAdd={onAdd} onClose={() => setOpen(false)} />}
    </div>
  );
}

const NO_VERDICT = {
  no_pods: () => t('這個租戶目前沒有任何 Pod，無法判斷。', 'This tenant has no pod now, so there is nothing to compare.'),
  pod_labels_absent: () => t('平台沒有送出 Pod 的標籤，版本閾值全部不會生效，請找平台團隊處理。',
    'The platform sends no pod labels, so no version threshold takes effect. Ask the platform team.'),
  pods_unversioned: () => t('沒有任何 Pod 帶 app.kubernetes.io/version，版本閾值不會生效。請在 Pod template 加上這個標籤。',
    'No pod carries app.kubernetes.io/version, so no version threshold takes effect. Add that label to the pod template.'),
  prometheus_unavailable: () => t('查不到監控資料，無法判斷版本閾值有沒有生效。請稍後再試。',
    'The monitoring data could not be read, so whether version thresholds take effect is unknown. Try again later.'),
};

function versionLines({ code, data, message }) {
  if (!data) {
    return [['warn', code === 'FEDERATION_NOT_CONFIGURED'
      ? t('這個部署沒有設定 Prometheus 位址，無法判斷版本閾值有沒有生效。版本打錯也不會有提示，請自己核對。',
        'This deployment gives tenant-api no Prometheus address, so whether version thresholds take effect is unknown. A misspelt version is not reported: check it yourself.')
      : t(`無法判斷版本閾值有沒有生效：${message}`, `Whether version thresholds take effect is unknown: ${message}`)]];
  }
  if (data.version_data !== 'present') return [['warn', (NO_VERDICT[data.version_data] || NO_VERDICT.prometheus_unavailable)()]];
  const names = (list) => list.join(', ');
  const lines = [['muted', t(`Pod 正在跑的版本：${names(data.observed)}`, `Versions the pods run: ${names(data.observed)}`)]];
  if (data.orphaned.length) {
    lines.push(['warn', t(`有閾值但沒有 Pod 在跑：${names(data.orphaned)}。可能打錯，或升版後忘了移除。`,
      `Has a threshold but no pod runs it: ${names(data.orphaned)}. Misspelt, or left over from an upgrade.`)]);
  }
  if (data.missing.length) {
    lines.push(['muted', t(`沒有自己的閾值，用不分版本的值：${names(data.missing)}`, `Without a threshold of their own, on the value for every version: ${names(data.missing)}`)]);
  }
  if (data.truncated) lines.push(['muted', t('版本太多，只列出一部分。', 'Too many versions: only some are listed.')]);
  return lines;
}

function VersionStatus({ versions }) {
  return (
    <div className="py-2" data-testid="version-status" data-version-data={(versions && versions.data && versions.data.version_data) || undefined}>
      <h4 className="text-xs font-semibold">{t('版本閾值', 'Version thresholds')}</h4>
      {!versions && <p className={muted}>{t('載入中…', 'Loading…')}</p>}
      {versions && versionLines(versions).map(([tone, line]) => <p key={line} className={LINE[tone]}>{line}</p>)}
      <p className={muted}>
        {t('以上是整個租戶的版本狀態，不分是哪個閾值；是開啟視窗或存檔當下讀到的，剛存的修改要過幾分鐘才生效，請重開視窗再看。',
          'This is for the whole tenant, not for one threshold, as read when this window opened or last saved. A change you just saved takes a few minutes: reopen the window to see it. ')}
        <a className="underline" href={`${REPO_BASE}/${t(GUIDE.zh, GUIDE.en)}`} target="_blank" rel="noopener noreferrer" data-testid="version-guide">
          {t('版本閾值說明', 'Version threshold guide')}
        </a>
      </p>
    </div>
  );
}

export { AddThreshold, VersionStatus };
