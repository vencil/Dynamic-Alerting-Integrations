---
title: "Operator Setup Wizard"
lang: en
---

import React, { useState, useCallback } from 'react';

import { OSW_STEPS as STEPS, OSW_OPERATOR_VERSIONS as OPERATOR_VERSIONS, OSW_CLUSTER_TYPES as CLUSTER_TYPES, OSW_RULE_MODES as RULE_MODES, OSW_DEFAULT_NAMESPACE as DEFAULT_NAMESPACE } from './operator-setup-wizard/fixtures/wizard-defaults.js';
import { StepReview } from './operator-setup-wizard/components/StepReview.jsx';
import { canLeaveStep, initialConfig } from './operator-setup-wizard/utils/step-checks.js';
import { useWizard } from './_common/hooks/useWizard.js';
import { REPO_BASE } from './_common/data/repo-links.js';
import { useConfirm } from './_common/shell/shell-context.js';
import { WizardShell } from './_common/components/WizardShell.jsx';

const t = window.__t || ((zh, en) => en);

/* ── Step Components ── */

function StepEnvironment({ config, onChange, helpOpen, setHelpOpen }) {
  const updateConfig = useCallback((updates) => {
    onChange({ ...config, ...updates });
  }, [config, onChange]);

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between">
        <div>
          <h3 style={{ fontSize: 'var(--da-font-size-lg)', fontWeight: 'var(--da-font-weight-bold)', marginBottom: 'var(--da-space-2)' }}>
            {t('第一步：環境偵測', 'Step 1: Environment Detection')}
          </h3>
          <p style={{ fontSize: 'var(--da-font-size-sm)', color: 'var(--da-color-muted)', marginBottom: 'var(--da-space-4)' }}>
            {t('告訴我們你的 Kubernetes 環境和 Prometheus Operator 設置。', 'Tell us about your Kubernetes environment and Prometheus Operator setup.')}
          </p>
        </div>
        <button
          onClick={() => setHelpOpen(!helpOpen)}
          aria-label={t('顯示幫助資訊', 'Show help information')}
          aria-expanded={helpOpen}
          style={{
            background: 'none',
            border: 'none',
            fontSize: 'var(--da-font-size-lg)',
            cursor: 'pointer',
            padding: 'var(--da-space-2)',
          }}
        >
          ?
        </button>
      </div>

      {helpOpen && (
        <div style={{
          backgroundColor: 'var(--da-color-info-soft)',
          border: '1px solid var(--da-color-info)',
          borderRadius: 'var(--da-radius-md)',
          padding: 'var(--da-space-3)',
          fontSize: 'var(--da-font-size-sm)',
          color: 'var(--da-color-fg)',
        }}>
          <p style={{ marginBottom: 'var(--da-space-2)' }}>
            <strong>{t('為什麼需要這個資訊？', 'Why do we need this?')}</strong>
          </p>
          <ul style={{ marginLeft: 'var(--da-space-4)', listStyleType: 'disc', lineHeight: '1.6' }}>
            <li>{t('Operator 版本決定了 CRD API 版本（v1beta1 vs v1 vs v1alpha1）', 'Operator version determines CRD API version (v1beta1 vs v1 vs v1alpha1)')}</li>
            <li>{t('cluster 類型影響 RBAC 和網路配置', 'Cluster type affects RBAC and networking config')}</li>
            <li>{t('kube-prometheus-stack 安裝狀態決定遷移路徑', 'kube-prometheus-stack installation status determines migration path')}</li>
          </ul>
          <p style={{ marginTop: 'var(--da-space-3)', fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-muted)' }}>
            <a href={`${REPO_BASE}/${t('docs/integration/prometheus-operator-integration.md', 'docs/integration/prometheus-operator-integration.en.md')}`} target="_blank" rel="noopener noreferrer" style={{ color: 'inherit', textDecoration: 'underline' }}>
              {t('詳見：Prometheus Operator 整合', 'See: Prometheus Operator Integration')}
            </a>
          </p>
        </div>
      )}

      {/* kube-prometheus-stack installed? */}
      <div style={{
        padding: 'var(--da-space-4)',
        border: '1px solid var(--da-color-surface-border)',
        borderRadius: 'var(--da-radius-md)',
        backgroundColor: 'var(--da-color-surface)',
      }}>
        <label style={{ display: 'block', marginBottom: 'var(--da-space-3)', fontWeight: 'var(--da-font-weight-semibold)', color: 'var(--da-color-fg)' }}>
          {t('已安裝 kube-prometheus-stack？', 'Do you have kube-prometheus-stack installed?')}
        </label>
        <div style={{ display: 'flex', gap: 'var(--da-space-2)', flexWrap: 'wrap' }}>
          {['yes', 'no', 'unsure'].map(opt => (
            <button
              key={opt}
              onClick={() => updateConfig({ kubePromInstalled: opt })}
              style={{
                padding: 'var(--da-space-2) var(--da-space-3)',
                borderRadius: 'var(--da-radius-md)',
                border: config.kubePromInstalled === opt ? '2px solid var(--da-color-accent)' : '1px solid var(--da-color-surface-border)',
                backgroundColor: config.kubePromInstalled === opt ? 'var(--da-color-accent-soft)' : 'var(--da-color-bg)',
                color: 'var(--da-color-fg)',
                fontWeight: config.kubePromInstalled === opt ? 'var(--da-font-weight-semibold)' : 'normal',
                cursor: 'pointer',
                fontSize: 'var(--da-font-size-sm)',
              }}
            >
              {t(['是', '否', '不確定'][['yes', 'no', 'unsure'].indexOf(opt)], ['Yes', 'No', 'Unsure'][['yes', 'no', 'unsure'].indexOf(opt)])}
            </button>
          ))}
        </div>
      </div>

      {/* Operator version */}
      <div style={{
        padding: 'var(--da-space-4)',
        border: '1px solid var(--da-color-surface-border)',
        borderRadius: 'var(--da-radius-md)',
        backgroundColor: 'var(--da-color-surface)',
      }}>
        <label style={{ display: 'block', marginBottom: 'var(--da-space-3)', fontWeight: 'var(--da-font-weight-semibold)', color: 'var(--da-color-fg)' }}>
          {t('Prometheus Operator 版本', 'Prometheus Operator Version')}
        </label>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 'var(--da-space-2)' }}>
          {OPERATOR_VERSIONS.map(ver => (
            <button
              key={ver.id}
              onClick={() => updateConfig({ operatorVersion: ver.id, crdVersion: ver.apiVersion })}
              style={{
                padding: 'var(--da-space-3)',
                border: config.operatorVersion === ver.id ? '2px solid var(--da-color-accent)' : '1px solid var(--da-color-surface-border)',
                borderRadius: 'var(--da-radius-md)',
                backgroundColor: config.operatorVersion === ver.id ? 'var(--da-color-accent-soft)' : 'var(--da-color-bg)',
                color: 'var(--da-color-fg)',
                fontWeight: 'var(--da-font-weight-semibold)',
                cursor: 'pointer',
                fontSize: 'var(--da-font-size-sm)',
                textAlign: 'left',
              }}
            >
              {ver.label}
              {ver.recommended && <span style={{ display: 'block', fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-success)', marginTop: 'var(--da-space-1)' }}><span aria-hidden="true">✓</span> {t('推薦', 'Recommended')}</span>}
            </button>
          ))}
        </div>
        <details style={{ marginTop: 'var(--da-space-3)', fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-muted)' }}>
          <summary style={{ cursor: 'pointer', fontWeight: 'var(--da-font-weight-semibold)', marginBottom: 'var(--da-space-1)' }}>
            {t('如何檢查我的版本？', 'How to check my version?')}
          </summary>
          <pre tabIndex={0} role="region" aria-label={t('檢查版本的指令', 'Version check command')} style={{ backgroundColor: 'var(--da-color-bg)', padding: 'var(--da-space-2)', borderRadius: 'var(--da-radius-sm)', fontSize: 'var(--da-font-size-xs)', overflow: 'auto', marginTop: 'var(--da-space-2)' }}>
{t(`kubectl get deployment -n monitoring prometheus-operator -o jsonpath='{.spec.template.spec.containers[0].image}'`, `kubectl get deployment -n monitoring prometheus-operator -o jsonpath='{.spec.template.spec.containers[0].image}'`)}
          </pre>
        </details>
      </div>

      {/* Cluster type */}
      <div style={{
        padding: 'var(--da-space-4)',
        border: '1px solid var(--da-color-surface-border)',
        borderRadius: 'var(--da-radius-md)',
        backgroundColor: 'var(--da-color-surface)',
      }}>
        <label style={{ display: 'block', marginBottom: 'var(--da-space-3)', fontWeight: 'var(--da-font-weight-semibold)', color: 'var(--da-color-fg)' }}>
          {t('Cluster 類型', 'Cluster Type')}
        </label>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 'var(--da-space-2)' }}>
          {CLUSTER_TYPES.map(ct => (
            <button
              key={ct.id}
              onClick={() => updateConfig({ clusterType: ct.id })}
              style={{
                padding: 'var(--da-space-3)',
                border: config.clusterType === ct.id ? '2px solid var(--da-color-accent)' : '1px solid var(--da-color-surface-border)',
                borderRadius: 'var(--da-radius-md)',
                backgroundColor: config.clusterType === ct.id ? 'var(--da-color-accent-soft)' : 'var(--da-color-bg)',
                color: 'var(--da-color-fg)',
                cursor: 'pointer',
                fontSize: 'var(--da-font-size-sm)',
                textAlign: 'center',
              }}
            >
              <div style={{ fontSize: '1.5em' }}>{ct.icon}</div>
              <div style={{ fontWeight: 'var(--da-font-weight-semibold)', marginTop: 'var(--da-space-1)' }}>{ct.label}</div>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

function StepCRDConfig({ config, onChange, helpOpen, setHelpOpen }) {
  const updateConfig = useCallback((updates) => {
    onChange({ ...config, ...updates });
  }, [config, onChange]);

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between">
        <div>
          <h3 style={{ fontSize: 'var(--da-font-size-lg)', fontWeight: 'var(--da-font-weight-bold)', marginBottom: 'var(--da-space-2)' }}>
            {t('第二步：CRD 配置', 'Step 2: CRD Configuration')}
          </h3>
          <p style={{ fontSize: 'var(--da-font-size-sm)', color: 'var(--da-color-muted)', marginBottom: 'var(--da-space-4)' }}>
            {t('設定 PrometheusRule CRD 部署參數和遷移策略。', 'Configure PrometheusRule CRD deployment parameters and migration strategy.')}
          </p>
        </div>
        <button
          onClick={() => setHelpOpen(!helpOpen)}
          aria-label={t('顯示幫助資訊', 'Show help information')}
          aria-expanded={helpOpen}
          style={{
            background: 'none',
            border: 'none',
            fontSize: 'var(--da-font-size-lg)',
            cursor: 'pointer',
            padding: 'var(--da-space-2)',
          }}
        >
          ?
        </button>
      </div>

      {helpOpen && (
        <div style={{
          backgroundColor: 'var(--da-color-warning-soft)',
          border: '1px solid var(--da-color-warning)',
          borderRadius: 'var(--da-radius-md)',
          padding: 'var(--da-space-3)',
          fontSize: 'var(--da-font-size-sm)',
          color: 'var(--da-color-fg)',
        }}>
          <p style={{ marginBottom: 'var(--da-space-2)' }}>
            <strong>{t('常見陷阱', 'Common Pitfalls')}</strong>
          </p>
          <ul style={{ marginLeft: 'var(--da-space-4)', listStyleType: 'disc', lineHeight: '1.6' }}>
            <li>{t('dual-stack 模式需要仔細測試，避免 duplicate 規則', 'dual-stack mode requires careful testing to avoid duplicate rules')}</li>
            <li>{t('Namespace 必須已存在，Operator 需要對應 RBAC', 'Namespace must exist, Operator needs corresponding RBAC')}</li>
            <li>{t('API 版本必須與 Operator 相容', 'API version must be compatible with Operator')}</li>
          </ul>
        </div>
      )}

      {/* CRD API Version */}
      <div style={{
        padding: 'var(--da-space-4)',
        border: '1px solid var(--da-color-surface-border)',
        borderRadius: 'var(--da-radius-md)',
        backgroundColor: 'var(--da-color-surface)',
      }}>
        <label style={{ display: 'block', marginBottom: 'var(--da-space-3)', fontWeight: 'var(--da-font-weight-semibold)', color: 'var(--da-color-fg)' }}>
          {t('CRD API 版本 (自動)', 'CRD API Version (Auto)')}
        </label>
        <div style={{
          padding: 'var(--da-space-2) var(--da-space-3)',
          backgroundColor: 'var(--da-color-bg)',
          borderRadius: 'var(--da-radius-md)',
          fontFamily: 'monospace',
          fontSize: 'var(--da-font-size-sm)',
          color: 'var(--da-color-muted)',
        }}>
          monitoring.coreos.com/v1
        </div>
      </div>

      {/* Namespace */}
      <div style={{
        padding: 'var(--da-space-4)',
        border: '1px solid var(--da-color-surface-border)',
        borderRadius: 'var(--da-radius-md)',
        backgroundColor: 'var(--da-color-surface)',
      }}>
        <label style={{ display: 'block', marginBottom: 'var(--da-space-2)', fontWeight: 'var(--da-font-weight-semibold)', color: 'var(--da-color-fg)' }}>
          {t('Namespace', 'Namespace')}
        </label>
        <input
          type="text"
          value={config.namespace ?? ''}
          onChange={(e) => updateConfig({ namespace: e.target.value })}
          style={{
            width: '100%',
            padding: 'var(--da-space-2) var(--da-space-3)',
            border: '1px solid var(--da-color-surface-border)',
            borderRadius: 'var(--da-radius-md)',
            fontSize: 'var(--da-font-size-sm)',
            backgroundColor: 'var(--da-color-bg)',
            color: 'var(--da-color-fg)',
            boxSizing: 'border-box',
          }}
          placeholder={DEFAULT_NAMESPACE}
        />
        <p style={{ fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-muted)', marginTop: 'var(--da-space-1)' }}>
          {t(`預設: ${DEFAULT_NAMESPACE}。Operator 和 tenant 規則將部署至此。`, `Default: ${DEFAULT_NAMESPACE}. Operator and tenant rules will be deployed here.`)}
        </p>
      </div>

      {/* Rule deployment mode */}
      <div style={{
        padding: 'var(--da-space-4)',
        border: '1px solid var(--da-color-surface-border)',
        borderRadius: 'var(--da-radius-md)',
        backgroundColor: 'var(--da-color-surface)',
      }}>
        <label style={{ display: 'block', marginBottom: 'var(--da-space-3)', fontWeight: 'var(--da-font-weight-semibold)', color: 'var(--da-color-fg)' }}>
          {t('規則部署模式', 'Rule Deployment Mode')}
        </label>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--da-space-2)' }}>
          {RULE_MODES.map(mode => (
            <button
              key={mode.id}
              onClick={() => updateConfig({ ruleMode: mode.id })}
              style={{
                padding: 'var(--da-space-3)',
                border: config.ruleMode === mode.id ? '2px solid var(--da-color-accent)' : '1px solid var(--da-color-surface-border)',
                borderRadius: 'var(--da-radius-md)',
                backgroundColor: config.ruleMode === mode.id ? 'var(--da-color-accent-soft)' : 'var(--da-color-bg)',
                cursor: 'pointer',
                textAlign: 'left',
              }}
            >
              <div style={{ fontWeight: 'var(--da-font-weight-semibold)', color: 'var(--da-color-fg)' }}>
                {mode.label()}
              </div>
              <div style={{ fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-muted)', marginTop: 'var(--da-space-1)' }}>
                {mode.desc()}
              </div>
              {mode.riskLevel === 'medium' && (
                <div style={{ fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-warning-text)', marginTop: 'var(--da-space-1)' }}>
                  <span aria-hidden="true">⚠</span>️ {t('需要仔細測試', 'Requires careful testing')}
                </div>
              )}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}


/* ── Main Component ── */

export default function OperatorSetupWizard() {
  const [config, setConfig] = useState(initialConfig);
  const [helpOpen, setHelpOpen] = useState(false);
  const wizard = useWizard(STEPS, (i) => canLeaveStep(STEPS[i].id, config));

  const confirm = useConfirm();
  const handleReset = useCallback(async () => {
    if (await confirm({
      tone: 'danger',
      title: t('重置所有設定？', 'Reset all settings?'),
      consequence: t('已選的環境與 CRD 設定都會還原成預設值，回到第一步；這只影響這個頁面，沒有任何東西已經套用到叢集。',
        'The environment and CRD settings you chose go back to their defaults and you return to the first step. This only affects this page; nothing has been applied to a cluster.'),
      confirmLabel: t('重置設定', 'Reset settings'),
    })) {
      setConfig(initialConfig());
      wizard.reset();
      setHelpOpen(false);
    }
  }, [wizard, confirm]);

  const stepContent = {
    environment: <StepEnvironment config={config} onChange={setConfig} helpOpen={helpOpen} setHelpOpen={setHelpOpen} />,
    'crd-config': <StepCRDConfig config={config} onChange={setConfig} helpOpen={helpOpen} setHelpOpen={setHelpOpen} />,
    review: <StepReview config={config} />,
  };

  return (
    <main role="main" className="wizard" style={{
      minHeight: '100vh',
      background: 'var(--da-color-bg)',
      padding: 'var(--da-space-8)',
    }}>
      {/* eslint-disable-next-line da/no-hardcoded-px -- page content max width */}
      <div style={{ maxWidth: '900px', margin: '0 auto' }}>
        {/* Header */}
        <div style={{ marginBottom: 'var(--da-space-8)' }}>
          <h1 style={{
            fontSize: 'var(--da-font-size-3xl)',
            fontWeight: 'var(--da-font-weight-bold)',
            color: 'var(--da-color-fg)',
            marginBottom: 'var(--da-space-2)',
          }}>
            {t('Operator 設定精靈', 'Operator Setup Wizard')}
          </h1>
          <p style={{ fontSize: 'var(--da-font-size-base)', color: 'var(--da-color-muted)' }}>
            {t('三步流程引導設定 Prometheus Operator 整合；告警路由由 generate-routes 產出，交給 Alertmanager 的 configSecret。', 'Three-step guided setup for Prometheus Operator integration; alert routing comes from generate-routes, handed to the Alertmanager as its configSecret.')}
          </p>
        </div>

        <div className="space-y-6" style={{ marginBottom: 'var(--da-space-6)' }}>
          <WizardShell
            wizard={wizard}
            steps={STEPS}
            testIdPrefix="step"
            navLabel={t('Operator 設定步驟', 'Operator setup steps')}
            boundaryScope="operator-setup-wizard"
            footerStart={(
              <button
                type="button"
                onClick={handleReset}
                style={{
                  padding: 'var(--da-space-2) var(--da-space-4)',
                  backgroundColor: 'var(--da-color-surface)',
                  color: 'var(--da-color-fg)',
                  border: '1px solid var(--da-color-surface-border)',
                  borderRadius: 'var(--da-radius-md)',
                  fontWeight: 'var(--da-font-weight-semibold)',
                  fontSize: 'var(--da-font-size-sm)',
                  cursor: 'pointer',
                }}
              >
                🔄 {t('重置', 'Reset')}
              </button>
            )}
          >
            <div style={{
              backgroundColor: 'var(--da-color-surface)',
              borderRadius: 'var(--da-radius-lg)',
              boxShadow: 'var(--da-shadow-subtle)',
              padding: 'var(--da-space-6)',
            }}>
              {stepContent[wizard.step.id]}
            </div>
          </WizardShell>
        </div>

        {/* Helpful tip */}
        <div style={{
          padding: 'var(--da-space-4)',
          backgroundColor: 'var(--da-color-info-soft)',
          border: '1px solid var(--da-color-info)',
          borderRadius: 'var(--da-radius-md)',
          fontSize: 'var(--da-font-size-sm)',
          color: 'var(--da-color-fg)',
        }}>
          💡 {t('提示：本精靈會產生 da-tools 命令和 Kubernetes CRD YAML。複製指令到你的 CI/CD 流程中執行。詳見文件。', 'Tip: This wizard generates da-tools commands and Kubernetes CRD YAML. Copy commands to your CI/CD pipeline. See docs for details.')}
        </div>
      </div>
    </main>
  );
}
