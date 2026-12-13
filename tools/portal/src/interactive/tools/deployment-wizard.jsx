---
title: "Deployment Profile Wizard"
version: v2.9.0
lang: en
dependencies: [
  "deployment-wizard/fixtures/wizard-defaults.js",
  "deployment-wizard/utils/generators.js",
  "_common/hooks/useCopyToClipboard.js"
]
---

// PR-portal-10: data + helpers extracted to sibling subdirectory
// (mirrors operator-setup-wizard PR-portal-4 + cicd-setup-wizard PR-10).
// Step components remain inline; future PR can extract them.
//
// Design token notes:
//   * ADR-015: no Tailwind `dark:` variants; the `[data-theme="dark"]`
//     attribute + design-tokens.css swap `--da-color-*` automatically.
//   * Portal-wide slate->gray unification is implicit here.
//   * TRK-104: hardcoded portal paths replaced with proper jsx-loader URLs.
import React, { useState, useMemo } from 'react';
// TRK-230e: ESM imports.
import { DEPLOY_STEPS as STEPS, DEPLOY_TIERS as TIERS, DEPLOY_ENVIRONMENTS as ENVIRONMENTS, DEPLOY_TENANT_SIZES as TENANT_SIZES, DEPLOY_OAUTH2_PROVIDERS as OAUTH2_PROVIDERS, DEPLOY_RULE_PACKS as RULE_PACKS } from './deployment-wizard/fixtures/wizard-defaults.js';
import { deployGenerateHelmReleases as generateHelmReleases } from './deployment-wizard/utils/generators.js';
import { useCopyToClipboard } from './_common/hooks/useCopyToClipboard.js';

const t = window.__t || ((zh, en) => en);


export default function DeploymentWizard() {
  const [step, setStep] = useState(0);
  const [config, setConfig] = useState({
    tier: 'tier1',
    environment: 'staging',
    tenantSize: 'medium',
    auth: 'github',
    packs: [],
  });
  const [showOutput, setShowOutput] = useState(false);
  const { copied, copiedKey, copy, reset } = useCopyToClipboard();
  const [packWarning, setPackWarning] = useState(false);

  const steps = STEPS.map((s, i) => {
    // Hide auth step if Tier 1
    if (s.id === 'auth' && config.tier === 'tier1') return null;
    return s;
  }).filter(Boolean);

  const stepIndex = step < steps.length ? step : 0;
  const currentStep = steps[stepIndex];
  const progress = stepIndex + 1;

  /* ── Handle step changes ── */
  const handleNext = () => {
    // Warn if advancing past packs step with zero packs selected
    if (currentStep.id === 'packs' && config.packs.length === 0) {
      setPackWarning(true);
      return;
    }
    setPackWarning(false);
    if (stepIndex < steps.length - 1) setStep(step + 1);
    else setShowOutput(true);
  };

  const handleBack = () => {
    if (stepIndex > 0) setStep(step - 1);
  };

  const handleReset = () => {
    setStep(0);
    setConfig({ tier: 'tier1', environment: 'staging', tenantSize: 'medium', auth: 'github', packs: [] });
    setShowOutput(false);
    reset();
  };

  /* ── Copy to clipboard ── */
  // One values file per chart (threshold-exporter; + tenant-api, which
  // carries the portal, for Tier 2), each copied on its own `helm -f`.
  const output = useMemo(() => generateHelmReleases(config), [config]);

  /* ── Summary before output ── */
  const summary = useMemo(() => ({
    tier: TIERS.find(t => t.id === config.tier)?.name || '',
    environment: ENVIRONMENTS.find(e => e.id === config.environment)?.label || '',
    tenantSize: TENANT_SIZES.find(s => s.id === config.tenantSize)?.label || '',
    auth: config.tier === 'tier2' ? OAUTH2_PROVIDERS.find(o => o.id === config.auth)?.label : t('N/A', 'N/A'),
    packs: config.packs.length > 0 ? config.packs.join(', ') : t('無', 'None'),
  }), [config]);

  return (
    <div className="min-h-screen bg-gradient-to-br from-[color:var(--da-color-bg)] to-[color:var(--da-color-surface-hover)] p-8">
      <div className="max-w-4xl mx-auto">
        <h1 className="text-4xl font-bold text-[color:var(--da-color-fg)] mb-2">
          {t('部署設定精靈', 'Deployment Profile Wizard')}
        </h1>
        <p className="text-[color:var(--da-color-muted)] mb-8">
          {t('透過幾個簡單步驟，產生符合你需求的 Helm values 設定', 'Generate Helm values tailored to your deployment requirements in just a few steps')}
        </p>

        {!showOutput ? (
          <>
            {/* ── Progress indicator ── */}
            <div className="mb-8">
              <div className="flex items-center justify-between mb-3">
                <h3 className="text-sm font-semibold text-[color:var(--da-color-fg)]">{t('進度', 'Progress')}</h3>
                <span className="text-xs text-[color:var(--da-color-muted)]">{progress}/{steps.length}</span>
              </div>
              <div className="h-2 bg-[color:var(--da-color-tag-bg)] rounded-full overflow-hidden">
                <div
                  className="h-full bg-[color:var(--da-color-accent)] transition-all duration-300"
                  style={{ width: `${(progress / steps.length) * 100}%` }}
                />
              </div>
            </div>

            {/* ── Step indicators ── */}
            <div className="flex gap-2 mb-8 overflow-x-auto pb-2" role="list" aria-label={t('部署設定步驟', 'Deployment configuration steps')}>
              {steps.map((s, i) => (
                <button
                  key={s.id}
                  role="listitem"
                  aria-current={i === stepIndex ? 'step' : undefined}
                  // Back only: a later step is reached through Next, which
                  // holds the "0 packs" check (jumping ahead skipped it).
                  onClick={() => i <= stepIndex && setStep(i)}
                  disabled={i > stepIndex}
                  className={`flex-shrink-0 px-3 py-1.5 rounded-lg text-xs font-medium transition-all ${
                    i === stepIndex
                      ? 'bg-[color:var(--da-color-accent)] text-white'
                      : i < stepIndex
                      ? 'bg-green-500 text-white'
                      : 'bg-[color:var(--da-color-tag-bg)] text-[color:var(--da-color-tag-fg)] '
                  }`}
                >
                  {i < stepIndex ? <span aria-hidden="true">✓</span> : i + 1} {s.label()}
                </button>
              ))}
            </div>

            {/* ── Step content ── */}
            <div className="bg-white rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-8 mb-8">
              {currentStep.id === 'tier' && (
                <div>
                  <h2 className="text-xl font-semibold text-[color:var(--da-color-fg)] mb-6">
                    {t('選擇部署層級', 'Choose Deployment Tier')}
                  </h2>
                  <div className="space-y-4">
                    {TIERS.map(tier => (
                      <button
                        key={tier.id}
                        onClick={() => setConfig({ ...config, tier: tier.id })}
                        className={`w-full p-5 rounded-xl border-2 text-left transition-all ${
                          config.tier === tier.id
                            ? 'border-[color:var(--da-color-accent)] bg-[color:var(--da-color-accent-soft)] '
                            : 'border-[color:var(--da-color-surface-border)] hover:border-[color:var(--da-color-card-hover-border)] '
                        }`}
                      >
                        <div className="flex items-start gap-4">
                          <span className="text-3xl">{tier.icon}</span>
                          <div className="flex-1">
                            <h3 className="font-semibold text-[color:var(--da-color-fg)]">{tier.name}</h3>
                            <p className="text-sm text-[color:var(--da-color-muted)] mt-1">{tier.desc}</p>
                            <ul className="text-xs text-[color:var(--da-color-muted)] mt-3 space-y-1">
                              {tier.features.map((f, i) => (
                                <li key={i} className="flex items-center gap-2">
                                  <span className="text-[color:var(--da-color-muted)]">•</span> {f}
                                </li>
                              ))}
                            </ul>
                            <p className="text-xs font-medium text-[color:var(--da-color-muted)] mt-3">
                              {t('成本', 'Cost')}: {tier.cost}
                            </p>
                          </div>
                          {config.tier === tier.id && <span className="text-[color:var(--da-color-accent)] font-bold"><span aria-hidden="true">✓</span></span>}
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {currentStep.id === 'environment' && (
                <div>
                  <h2 className="text-xl font-semibold text-[color:var(--da-color-fg)] mb-6">
                    {t('選擇運行環境', 'Choose Environment')}
                  </h2>
                  <div className="space-y-3">
                    {ENVIRONMENTS.map(env => (
                      <button
                        key={env.id}
                        onClick={() => setConfig({ ...config, environment: env.id })}
                        className={`w-full p-4 rounded-xl border-2 text-left transition-all ${
                          config.environment === env.id
                            ? 'border-[color:var(--da-color-accent)] bg-[color:var(--da-color-accent-soft)] '
                            : 'border-[color:var(--da-color-surface-border)] hover:border-[color:var(--da-color-card-hover-border)] '
                        }`}
                      >
                        <div className="flex items-center gap-3">
                          <span className="text-2xl">{env.icon}</span>
                          <div className="flex-1">
                            <div className="font-medium text-[color:var(--da-color-fg)]">{env.label}</div>
                            <div className="text-xs text-[color:var(--da-color-muted)] mt-0.5">{env.desc}</div>
                          </div>
                          {config.environment === env.id && <span className="text-[color:var(--da-color-accent)]"><span aria-hidden="true">✓</span></span>}
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {currentStep.id === 'tenants' && (
                <div>
                  <h2 className="text-xl font-semibold text-[color:var(--da-color-fg)] mb-6">
                    {t('選擇 Tenant 數量', 'Choose Tenant Count')}
                  </h2>
                  <div className="space-y-3">
                    {TENANT_SIZES.map(size => (
                      <button
                        key={size.id}
                        onClick={() => setConfig({ ...config, tenantSize: size.id })}
                        className={`w-full p-4 rounded-xl border-2 text-left transition-all ${
                          config.tenantSize === size.id
                            ? 'border-[color:var(--da-color-accent)] bg-[color:var(--da-color-accent-soft)] '
                            : 'border-[color:var(--da-color-surface-border)] hover:border-[color:var(--da-color-card-hover-border)] '
                        }`}
                      >
                        <div className="flex items-center gap-3">
                          <span className="text-2xl">{size.icon}</span>
                          <div className="flex-1">
                            <div className="font-medium text-[color:var(--da-color-fg)]">{size.label}</div>
                            <div className="text-xs text-[color:var(--da-color-muted)] mt-2 space-y-1">
                              <div>{t('複製數', 'Replicas')}: exporter={size.replicas.exporter}, prometheus={size.replicas.prometheus}, alertmanager={size.replicas.alertmanager}</div>
                              <div>{t('Prometheus 保留期', 'Prometheus retention')}: {size.retention}</div>
                            </div>
                          </div>
                          {config.tenantSize === size.id && <span className="text-[color:var(--da-color-accent)]"><span aria-hidden="true">✓</span></span>}
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {currentStep.id === 'auth' && config.tier === 'tier2' && (
                <div>
                  <h2 className="text-xl font-semibold text-[color:var(--da-color-fg)] mb-6">
                    {t('選擇 OAuth2 供應商', 'Choose OAuth2 Provider')}
                  </h2>
                  <div className="space-y-3">
                    {OAUTH2_PROVIDERS.map(provider => (
                      <button
                        key={provider.id}
                        onClick={() => setConfig({ ...config, auth: provider.id })}
                        className={`w-full p-4 rounded-xl border-2 text-left transition-all ${
                          config.auth === provider.id
                            ? 'border-[color:var(--da-color-accent)] bg-[color:var(--da-color-accent-soft)] '
                            : 'border-[color:var(--da-color-surface-border)] hover:border-[color:var(--da-color-card-hover-border)] '
                        }`}
                      >
                        <div className="flex items-center gap-3">
                          <span className="text-2xl">{provider.icon}</span>
                          <div className="flex-1">
                            <div className="font-medium text-[color:var(--da-color-fg)]">{provider.label}</div>
                            <div className="text-xs text-[color:var(--da-color-muted)] mt-1">{provider.desc}</div>
                            <div className="text-xs text-[color:var(--da-color-muted)] mt-2">
                              {t('範圍', 'Scopes')}: {provider.scopes.join(', ')}
                            </div>
                          </div>
                          {config.auth === provider.id && <span className="text-[color:var(--da-color-accent)]"><span aria-hidden="true">✓</span></span>}
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {currentStep.id === 'packs' && (
                <div>
                  <h2 className="text-xl font-semibold text-[color:var(--da-color-fg)] mb-2">
                    {t('選擇 Rule Packs', 'Select Rule Packs')}
                  </h2>
                  <p className="text-sm text-[color:var(--da-color-muted)] mb-6">
                    {t('選擇你需要監控的技術棧（可選，留空則不含額外 Rule Pack）', 'Select the technology stacks you need to monitor (optional, leave empty for defaults only)')}
                  </p>
                  <div className="mb-4 flex gap-2">
                    <button
                      onClick={() => setConfig({ ...config, packs: RULE_PACKS.map(p => p.id) })}
                      className="px-3 py-1.5 text-xs font-medium bg-[color:var(--da-color-accent)] text-white rounded-lg hover:bg-[color:var(--da-color-accent-hover)]"
                    >
                      {t('全選', 'Select All')}
                    </button>
                    <button
                      onClick={() => setConfig({ ...config, packs: [] })}
                      className="px-3 py-1.5 text-xs font-medium bg-[color:var(--da-color-tag-bg)] text-[color:var(--da-color-fg)] rounded-lg hover:bg-[color:var(--da-color-surface-hover)]"
                    >
                      {t('清除', 'Clear')}
                    </button>
                  </div>
                  <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
                    {RULE_PACKS.map(pack => (
                      <button
                        key={pack.id}
                        onClick={() => {
                          const newPacks = config.packs.includes(pack.id)
                            ? config.packs.filter(p => p !== pack.id)
                            : [...config.packs, pack.id];
                          setConfig({ ...config, packs: newPacks });
                        }}
                        className={`p-3 rounded-lg border-2 text-center transition-all ${
                          config.packs.includes(pack.id)
                            ? 'border-[color:var(--da-color-accent)] bg-[color:var(--da-color-accent-soft)] '
                            : 'border-[color:var(--da-color-surface-border)] hover:border-[color:var(--da-color-card-hover-border)] '
                        }`}
                      >
                        <div className="text-2xl mb-2">{pack.icon}</div>
                        <div className="text-xs font-medium text-[color:var(--da-color-fg)]">{pack.label}</div>
                        {config.packs.includes(pack.id) && (
                          <div className="text-[color:var(--da-color-accent)] text-sm mt-1"><span aria-hidden="true">✓</span></div>
                        )}
                      </button>
                    ))}
                  </div>
                  {packWarning && (
                    <div role="alert" className="mt-4 p-3 bg-[color:var(--da-color-warning-soft)] border border-[color:var(--da-color-warning)] rounded-lg text-sm text-amber-800">
                      {t(
                        '請至少選擇一個 Rule Pack。沒有 Rule Pack 的部署將無法產生有意義的告警規則。',
                        'Please select at least one Rule Pack. A deployment without Rule Packs will not generate meaningful alerting rules.'
                      )}
                    </div>
                  )}
                </div>
              )}

              {currentStep.id === 'review' && (
                <div>
                  <h2 className="text-xl font-semibold text-[color:var(--da-color-fg)] mb-6">
                    {t('檢視摘要', 'Review Summary')}
                  </h2>
                  <div className="bg-[color:var(--da-color-surface-hover)] rounded-lg p-6 space-y-4">
                    <div className="flex justify-between items-center pb-4 border-b border-[color:var(--da-color-surface-border)]">
                      <span className="text-sm font-medium text-[color:var(--da-color-muted)]">{t('部署層級', 'Deployment Tier')}</span>
                      <span className="font-semibold text-[color:var(--da-color-fg)]">{summary.tier}</span>
                    </div>
                    <div className="flex justify-between items-center pb-4 border-b border-[color:var(--da-color-surface-border)]">
                      <span className="text-sm font-medium text-[color:var(--da-color-muted)]">{t('運行環境', 'Environment')}</span>
                      <span className="font-semibold text-[color:var(--da-color-fg)]">{summary.environment}</span>
                    </div>
                    <div className="flex justify-between items-center pb-4 border-b border-[color:var(--da-color-surface-border)]">
                      <span className="text-sm font-medium text-[color:var(--da-color-muted)]">{t('Tenant 數量', 'Tenant Count')}</span>
                      <span className="font-semibold text-[color:var(--da-color-fg)]">{summary.tenantSize}</span>
                    </div>
                    {config.tier === 'tier2' && (
                      <div className="flex justify-between items-center pb-4 border-b border-[color:var(--da-color-surface-border)]">
                        <span className="text-sm font-medium text-[color:var(--da-color-muted)]">{t('認證', 'Authentication')}</span>
                        <span className="font-semibold text-[color:var(--da-color-fg)]">{summary.auth}</span>
                      </div>
                    )}
                    <div className="flex justify-between items-center">
                      <span className="text-sm font-medium text-[color:var(--da-color-muted)]">{t('Rule Packs', 'Rule Packs')}</span>
                      <span className="font-semibold text-[color:var(--da-color-fg)]">{summary.packs}</span>
                    </div>
                  </div>
                  <p className="text-sm text-[color:var(--da-color-muted)] mt-6">
                    {t('點擊「產生輸出」以查看每個 chart 各自的 Helm values 與安裝指令，以及不屬於 Helm 的設定該去哪裡改。', 'Click "Generate Output" below to see the Helm values and install command for each chart, plus where the settings that are not Helm values live.')}
                  </p>
                </div>
              )}
            </div>

            {/* ── Navigation ── */}
            <div className="flex items-center justify-between">
              <button
                onClick={handleBack}
                disabled={stepIndex === 0}
                className="px-4 py-2.5 text-sm font-medium text-[color:var(--da-color-muted)] hover:text-[color:var(--da-color-fg)] disabled:opacity-30"
              >
                ← {t('上一步', 'Back')}
              </button>
              <button
                onClick={handleNext}
                className="px-6 py-2.5 text-sm font-medium bg-[color:var(--da-color-accent)] text-white rounded-lg hover:bg-[color:var(--da-color-accent-hover)] transition-colors"
              >
                {stepIndex === steps.length - 1 ? t('產生輸出', 'Generate Output') : t('下一步', 'Next')} →
              </button>
            </div>
          </>
        ) : (
          /* ── Output view ── */
          <>
            <div className="flex items-center justify-between mb-6">
              <h2 className="text-2xl font-bold text-[color:var(--da-color-fg)]">
                {t('Helm Values 設定', 'Generated Helm Values')}
              </h2>
              <button
                onClick={handleReset}
                className="text-sm text-[color:var(--da-color-accent)] hover:underline"
              >
                {t('重新設定', 'Start Over')}
              </button>
            </div>

            {/* ── One block per chart: each goes to its own `helm -f` ── */}
            {output.releases.map(rel => (
              <div key={rel.chart} className="bg-white rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] overflow-hidden mb-6">
                <div className="px-6 py-3 border-b border-[color:var(--da-color-surface-border)] flex items-center justify-between">
                  <h3 className="font-semibold text-[color:var(--da-color-fg)]">
                    {rel.file} <span className="text-xs font-normal text-[color:var(--da-color-muted)]">({t('chart', 'chart')}: {rel.chart})</span>
                  </h3>
                  <button
                    onClick={() => copy(rel.yaml, rel.chart)}
                    className={`px-4 py-2 text-sm font-medium rounded-lg transition-all ${
                      copied && copiedKey === rel.chart
                        ? 'bg-green-500 text-white'
                        : 'bg-[color:var(--da-color-accent)] text-white hover:bg-[color:var(--da-color-accent-hover)]'
                    }`}
                  >
                    {copied && copiedKey === rel.chart ? <><span aria-hidden="true">✓</span> {t('已複製', 'Copied')}</> : t('複製', 'Copy')}
                  </button>
                </div>
                <div className="bg-slate-900 text-slate-100 p-6 font-mono text-sm overflow-x-auto max-h-96">
                  <pre className="whitespace-pre-wrap break-words">{rel.yaml}</pre>
                </div>
                <div className="bg-[color:var(--da-color-surface-hover)] border-t border-[color:var(--da-color-surface-border)] px-6 py-3">
                  <p className="text-xs text-[color:var(--da-color-muted)] mb-1">{t('存成上方檔名後執行：', 'Save as the file name above, then run:')}</p>
                  <code className="text-xs break-all text-[color:var(--da-color-fg)]">{rel.install}</code>
                </div>
              </div>
            ))}

            {/* ── Choices that are NOT Helm values: say where they live instead of emitting a key the chart ignores ── */}
            <div className="bg-white rounded-xl shadow-sm border border-[color:var(--da-color-surface-border)] p-6 mb-6">
              <h3 className="font-semibold text-[color:var(--da-color-fg)] mb-4">{t('不在上面 values 裡的設定', 'Settings that are not in the values above')}</h3>
              <ul className="text-sm text-[color:var(--da-color-fg)] space-y-3">
                {output.notes.map(note => (
                  <li key={note.id}>
                    <div className="font-medium">{note.title}</div>
                    <div className="text-[color:var(--da-color-muted)]">{note.body}</div>
                  </li>
                ))}
              </ul>
            </div>

            {/* ── Next steps ── */}
            <div className="bg-[color:var(--da-color-accent-soft)] rounded-xl border border-[color:var(--da-color-accent-soft)] p-6 space-y-6">
              <div>
                <h3 className="font-semibold text-[color:var(--da-color-fg)] mb-4">{t('後續步驟', 'Next Steps')}</h3>
                <ol className="text-sm text-[color:var(--da-color-fg)] space-y-2">
                  <li className="flex gap-3">
                    <span className="font-bold text-[color:var(--da-color-accent)]">1.</span>
                    <span>{t('把每個區塊存成它標示的檔名（每個 chart 一份，不要合併）', 'Save each block under the file name shown on it (one file per chart — do not merge them)')}</span>
                  </li>
                  <li className="flex gap-3">
                    <span className="font-bold text-[color:var(--da-color-accent)]">2.</span>
                    <span>{t('根據你的環境填入 example.com、OAuth2 認證資訊等', 'Fill in example.com, OAuth2 credentials, and other environment-specific values')}</span>
                  </li>
                  <li className="flex gap-3">
                    <span className="font-bold text-[color:var(--da-color-accent)]">3.</span>
                    <span>{t('執行驗證：da-tools validate-config --config-dir ./conf.d', 'Run validation: da-tools validate-config --config-dir ./conf.d')}</span>
                  </li>
                  <li className="flex gap-3">
                    <span className="font-bold text-[color:var(--da-color-accent)]">4.</span>
                    <span>{t('依每個區塊下方的指令執行 helm upgrade --install', 'Run the helm upgrade --install command shown under each block')}</span>
                  </li>
                </ol>
              </div>

              {config.tier === 'tier2' && (
                <div className="border-t border-[color:var(--da-color-accent-soft)] pt-4">
                  <h4 className="font-semibold text-[color:var(--da-color-fg)] mb-3">{t('Tier 2：建立首個租戶', 'Tier 2: Create Your First Tenant')}</h4>
                  <ol className="text-sm text-[color:var(--da-color-fg)] space-y-2">
                    <li className="flex gap-3">
                      <span className="font-bold text-[color:var(--da-color-accent)]">5.</span>
                      <span>
                        {t(
                          '使用 template-gallery 或 playground 建立首個租戶配置。查看',
                          'Create your first tenant config using template-gallery or playground. See'
                        )}{' '}
                        <a href="../assets/jsx-loader.html?component=template-gallery" className="text-[color:var(--da-color-accent)] underline hover:text-[color:var(--da-color-accent-hover)]">
                          {t('範本庫', 'template-gallery')}
                        </a>
                      </span>
                    </li>
                    <li className="flex gap-3">
                      <span className="font-bold text-[color:var(--da-color-accent)]">6.</span>
                      <span>
                        {t('透過 Portal 開啟 ', 'Open ')}
                        <a href="../assets/jsx-loader.html?component=tenant-manager" className="text-[color:var(--da-color-accent)] underline hover:text-[color:var(--da-color-accent-hover)]">
                          {t('租戶管理工具', 'tenant-manager')}
                        </a>
                        {t(' 來管理租戶與群組成員資格', ' to manage tenant and group membership')}
                      </span>
                    </li>
                    <li className="flex gap-3">
                      <span className="font-bold text-[color:var(--da-color-accent)]">7.</span>
                      <span>
                        {t('查看 ', 'Review ')}
                        <a href="../../getting-started/" className="text-[color:var(--da-color-accent)] underline hover:text-[color:var(--da-color-accent-hover)]">
                          {t('完整入門指南', 'complete getting-started guide')}
                        </a>
                        {t(' 深入了解多租戶告警配置', ' to learn more about multi-tenant alerting')}
                      </span>
                    </li>
                  </ol>
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
