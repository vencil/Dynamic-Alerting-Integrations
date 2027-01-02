---
title: "Config Version Diff"
lang: en
---

import React, { useState, useMemo } from 'react';
// Parsing + diff live in the sibling engine module (config-diff/diff.js),
// which delegates to the shared _common parseYaml — inheriting its
// prototype-pollution + size guards that the old inline mini-parser lacked.
import { computeDiff } from './config-diff/diff.js';
import { EXAMPLE_OLD, EXAMPLE_NEW } from './config-diff/examples.js';

const t = window.__t || ((zh, en) => en);

const DiffBadge = ({ type }) => {
  const styles = {
    'tenant-added': 'bg-[color:var(--da-color-success-soft)] text-[color:var(--da-color-success-text)]',
    'tenant-removed': 'bg-[color:var(--da-color-error-soft)] text-[color:var(--da-color-error-text)]',
    'key-added': 'bg-[color:var(--da-color-success-soft)] text-[color:var(--da-color-success-text)]',
    'key-removed': 'bg-[color:var(--da-color-error-soft)] text-[color:var(--da-color-error-text)]',
    'key-changed': 'bg-[color:var(--da-color-warning-soft)] text-[color:var(--da-color-warning-text)]',
  };
  const labels = {
    'tenant-added': 'NEW TENANT',
    'tenant-removed': 'REMOVED TENANT',
    'key-added': 'ADDED',
    'key-removed': 'REMOVED',
    'key-changed': 'CHANGED',
  };
  return <span className={`text-xs font-semibold px-2 py-0.5 rounded ${styles[type]}`}>{labels[type]}</span>;
};

export default function ConfigDiff() {
  const [oldYaml, setOldYaml] = useState(EXAMPLE_OLD);
  const [newYaml, setNewYaml] = useState(EXAMPLE_NEW);

  const { changes, errors } = useMemo(() => computeDiff(oldYaml, newYaml), [oldYaml, newYaml]);

  const tenantAdded = changes.filter(c => c.type === 'tenant-added').length;
  const tenantRemoved = changes.filter(c => c.type === 'tenant-removed').length;
  const keysChanged = changes.filter(c => c.type === 'key-changed').length;
  const keysAdded = changes.filter(c => c.type === 'key-added').length;
  const keysRemoved = changes.filter(c => c.type === 'key-removed').length;

  return (
    <div className="min-h-screen bg-gradient-to-br from-[color:var(--da-color-bg)] to-[color:var(--da-color-surface-hover)] p-8">
      <div className="max-w-6xl mx-auto">
        <div className="mb-8">
          <h1 className="text-3xl font-bold text-[color:var(--da-color-fg)] mb-2">{t('配置版本比較', 'Config Version Diff')}</h1>
          <p className="text-[color:var(--da-color-muted)]">{t('比較兩個版本的 tenant 配置，查看變更摘要和影響範圍', 'Compare two config versions to see what changed and its blast radius')}</p>
        </div>

        {/* Side by side editors */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 mb-6">
          <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-4">
            <h3 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-2">{t('舊版本', 'Old Version')}</h3>
            <textarea
              value={oldYaml}
              onChange={(e) => setOldYaml(e.target.value)}
              rows={14}
              aria-label={t('舊版本 YAML', 'Old version YAML')}
              className="w-full font-mono text-xs bg-[color:var(--da-color-hero-bg)] text-[color:var(--da-color-hero-fg)] p-3 rounded-lg focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-accent)] resize-none"
              spellCheck="false"
            />
          </div>
          <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-4">
            <h3 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-2">{t('新版本', 'New Version')}</h3>
            <textarea
              value={newYaml}
              onChange={(e) => setNewYaml(e.target.value)}
              rows={14}
              aria-label={t('新版本 YAML', 'New version YAML')}
              className="w-full font-mono text-xs bg-[color:var(--da-color-hero-bg)] text-[color:var(--da-color-hero-fg)] p-3 rounded-lg focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-accent)] resize-none"
              spellCheck="false"
            />
          </div>
        </div>

        {/* Parse warnings (e.g. size guard) — surfaced, never a crash */}
        {errors.length > 0 && (
          <div className="bg-[color:var(--da-color-warning-soft)] border border-[color:var(--da-color-warning)] rounded-xl p-4 mb-6" role="alert">
            <h3 className="text-sm font-semibold text-[color:var(--da-color-warning-text)] mb-1">{t('解析警告', 'Parse Warnings')}</h3>
            <ul className="text-xs text-[color:var(--da-color-warning-text)] list-disc list-inside space-y-0.5">
              {errors.map((e, i) => <li key={i}>{e}</li>)}
            </ul>
          </div>
        )}

        {/* Summary */}
        <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6 mb-6">
          <h3 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-3">{t('變更摘要', 'Change Summary')}</h3>
          <div className="flex flex-wrap gap-4 text-center">
            <div className="bg-[color:var(--da-color-success-soft)] border border-[color:var(--da-color-success)] rounded-lg px-4 py-2">
              <div className="text-lg font-bold text-[color:var(--da-color-success)]">{tenantAdded}</div>
              <div className="text-xs text-[color:var(--da-color-success-text)]">{t('新增租戶', 'Tenants Added')}</div>
            </div>
            <div className="bg-[color:var(--da-color-error-soft)] border border-[color:var(--da-color-error)] rounded-lg px-4 py-2">
              <div className="text-lg font-bold text-[color:var(--da-color-error-text)]">{tenantRemoved}</div>
              <div className="text-xs text-[color:var(--da-color-error-text)]">{t('移除租戶', 'Tenants Removed')}</div>
            </div>
            <div className="bg-[color:var(--da-color-warning-soft)] border border-[color:var(--da-color-warning)] rounded-lg px-4 py-2">
              <div className="text-lg font-bold text-[color:var(--da-color-warning-text)]">{keysChanged}</div>
              <div className="text-xs text-[color:var(--da-color-warning-text)]">{t('閾值變更', 'Values Changed')}</div>
            </div>
            <div className="bg-[color:var(--da-color-info-soft)] border border-[color:color-mix(in_srgb,var(--da-color-info)_30%,transparent)] rounded-lg px-4 py-2">
              <div className="text-lg font-bold text-[color:var(--da-color-info-text)]">{keysAdded}</div>
              <div className="text-xs text-[color:var(--da-color-info-text)]">{t('新增 Key', 'Keys Added')}</div>
            </div>
            <div className="bg-[color:var(--da-color-surface-hover)] border border-[color:var(--da-color-surface-border)] rounded-lg px-4 py-2">
              <div className="text-lg font-bold text-[color:var(--da-color-muted)]">{keysRemoved}</div>
              <div className="text-xs text-[color:var(--da-color-fg)]">{t('移除 Key', 'Keys Removed')}</div>
            </div>
          </div>
        </div>

        {/* Detailed Changes */}
        {changes.length > 0 ? (
          <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6">
            <h3 className="text-sm font-semibold text-[color:var(--da-color-fg)] mb-3">{t('詳細變更', 'Detailed Changes')}</h3>
            <div className="space-y-2">
              {changes.map((c, i) => (
                <div key={i} className="flex items-start gap-3 p-3 rounded-lg bg-[color:var(--da-color-bg)] border border-[color:var(--da-color-surface-border)]">
                  <DiffBadge type={c.type} />
                  <div className="flex-1 text-sm">
                    <span className="font-mono font-semibold text-[color:var(--da-color-fg)]">{c.tenant}</span>
                    {c.key && <span className="font-mono text-[color:var(--da-color-muted)]">.{c.key}</span>}
                    {c.type === 'key-changed' && (
                      <div className="mt-1 text-xs">
                        <span className="text-[color:var(--da-color-error-text)] line-through">{c.oldVal}</span>
                        <span className="mx-2 text-[color:var(--da-color-muted)]">→</span>
                        <span className="text-[color:var(--da-color-success)] font-semibold">{c.newVal}</span>
                      </div>
                    )}
                    {c.type === 'key-added' && <span className="ml-2 text-xs font-semibold text-[color:var(--da-color-success)]">= {c.newVal}</span>}
                    {c.type === 'key-removed' && <span className="ml-2 text-xs text-[color:var(--da-color-error-text)] line-through">= {c.oldVal}</span>}
                    {c.type === 'tenant-added' && <span className="ml-2 text-xs font-semibold text-[color:var(--da-color-success)]">({c.keys.length} keys)</span>}
                    {c.type === 'tenant-removed' && <span className="ml-2 text-xs text-[color:var(--da-color-error-text)]">({c.keys.length} keys)</span>}
                  </div>
                </div>
              ))}
            </div>
          </div>
        ) : (
          <div className="bg-[color:var(--da-color-card-bg)] rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6 text-center">
            <div className="text-3xl mb-3"><span aria-hidden="true">✓</span></div>
            <p className="text-sm text-[color:var(--da-color-muted)]">{t('兩個版本完全相同', 'Both versions are identical')}</p>
          </div>
        )}
      </div>
    </div>
  );
}
