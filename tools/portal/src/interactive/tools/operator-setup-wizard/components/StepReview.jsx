---
title: "Operator Setup Wizard — Step 5: Review & Generate"
purpose: |
  Final wizard step. Renders configuration summary + 4 tabbed views
  (operator command / migration command / Alertmanager routing commands /
  manual checklist) with copy-to-clipboard buttons. Routing is rendered by
  generate-routes and given to the Alertmanager as its configSecret, not
  AlertmanagerConfig CRDs (#3572).

  Pre-PR-portal-4 lived inline as the largest function in
  operator-setup-wizard.jsx (~240 LOC, lines 815-1053). Extracted to drop the
  orchestrator under the 1000-LOC mark and to let future PRs polish
  this step without touching the wizard control flow.

  Props:
    config  the wizard's accumulated config object built across steps
            1-2 (operatorVersion / namespace / ruleMode).

  Closure deps: window.__t (host-page i18n global). The 3 generators
  (generateOperatorCommand / generateMigrationCommand /
  generateRoutingCommands) are ESM-imported from
  `../utils/generators.js`; esbuild orders them ahead of this module.
---

import { useState, useCallback } from "react";  // TRK-233 ESM import

// TRK-230e: ESM imports for sibling utilities; esbuild bundles them
// natively (TD-030z retired the old jsx-loader import transform).
import { generateOperatorCommand, generateMigrationCommand, generateRoutingCommands } from '../utils/generators.js';
import { useCopyToClipboard } from '../../_common/hooks/useCopyToClipboard.js';
import { REPO_BASE } from '../../_common/data/repo-links.js';

const t = window.__t || ((zh, en) => en);

function StepReview({ config }) {
  const [activeTab, setActiveTab] = useState('command');
  const { copy } = useCopyToClipboard();

  const copyToClipboard = useCallback((text, label) => {
    copy(text);
    alert(t(`已複製${label}`, `Copied ${label}`));
  }, [copy]);

  const generatedCommand = generateOperatorCommand(config);
  const migrationCommand = generateMigrationCommand(config);
  const routingCommands = generateRoutingCommands(config);

  return (
    <div className="space-y-4">
      <div>
        <h3 style={{ fontSize: 'var(--da-font-size-lg)', fontWeight: 'var(--da-font-weight-bold)', marginBottom: 'var(--da-space-2)' }}>
          {t('第三步：產出與檢視', 'Step 3: Review & Generate')}
        </h3>
        <p style={{ fontSize: 'var(--da-font-size-sm)', color: 'var(--da-color-muted)', marginBottom: 'var(--da-space-4)' }}>
          {t('檢查生成的命令和 CRD 配置。複製並在你的環境中執行。', 'Review generated commands and CRD configs. Copy and run in your environment.')}
        </p>
      </div>

      {/* Configuration Summary */}
      <div style={{
        padding: 'var(--da-space-4)',
        backgroundColor: 'var(--da-color-info-soft)',
        border: '1px solid var(--da-color-info)',
        borderRadius: 'var(--da-radius-md)',
      }}>
        <h4 style={{ fontWeight: 'var(--da-font-weight-semibold)', marginBottom: 'var(--da-space-2)', color: 'var(--da-color-fg)' }}>
          {t('配置摘要', 'Configuration Summary')}
        </h4>
        <div style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
          gap: 'var(--da-space-2)',
          fontSize: 'var(--da-font-size-sm)',
          color: 'var(--da-color-fg)',
        }}>
          <div><strong>{t('Operator 版本: ', 'Operator Version: ')}</strong>{config.operatorVersion || 'N/A'}</div>
          <div><strong>{t('CRD API: ', 'CRD API: ')}</strong>monitoring.coreos.com/v1</div>
          <div><strong>{t('Namespace: ', 'Namespace: ')}</strong>{config.namespace}</div>
          <div><strong>{t('部署模式: ', 'Rule Mode: ')}</strong>{config.ruleMode || 'N/A'}</div>
        </div>
      </div>

      {/* Tabs */}
      <div style={{ display: 'flex', gap: 'var(--da-space-1)', borderBottom: '1px solid var(--da-color-surface-border)' }}>
        {['command', 'migration', 'routing', 'checklist'].map(tab => (
          <button
            key={tab}
            onClick={() => setActiveTab(tab)}
            style={{
              padding: 'var(--da-space-2) var(--da-space-3)',
              borderBottom: activeTab === tab ? '2px solid var(--da-color-accent)' : 'none',
              background: 'none',
              border: 'none',
              cursor: 'pointer',
              fontWeight: activeTab === tab ? 'var(--da-font-weight-semibold)' : 'normal',
              color: activeTab === tab ? 'var(--da-color-accent)' : 'var(--da-color-muted)',
              fontSize: 'var(--da-font-size-sm)',
            }}
          >
            {tab === 'command' && t('Operator 命令', 'Operator Command')}
            {tab === 'migration' && t('遷移命令', 'Migration Command')}
            {tab === 'routing' && t('Alertmanager 路由', 'Alertmanager Routing')}
            {tab === 'checklist' && t('檢查清單', 'Checklist')}
          </button>
        ))}
      </div>

      {/* Tab Content */}
      <div style={{
        padding: 'var(--da-space-4)',
        backgroundColor: 'var(--da-color-surface)',
        border: '1px solid var(--da-color-surface-border)',
        borderRadius: 'var(--da-radius-md)',
      }}>
        {activeTab === 'command' && (
          <div className="space-y-3">
            <pre style={{
              backgroundColor: 'var(--da-color-bg)',
              padding: 'var(--da-space-3)',
              borderRadius: 'var(--da-radius-sm)',
              overflow: 'auto',
              fontSize: 'var(--da-font-size-xs)',
              color: 'var(--da-color-fg)',
              fontFamily: 'monospace',
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-word',
            }}>
              {generatedCommand}
            </pre>
            <button
              onClick={() => copyToClipboard(generatedCommand, t('命令', 'command'))}
              style={{
                padding: 'var(--da-space-2) var(--da-space-3)',
                backgroundColor: 'var(--da-color-accent)',
                color: 'var(--da-color-accent-fg)',
                border: 'none',
                borderRadius: 'var(--da-radius-md)',
                fontWeight: 'var(--da-font-weight-semibold)',
                cursor: 'pointer',
                fontSize: 'var(--da-font-size-sm)',
              }}
            >
              📋 {t('複製命令', 'Copy Command')}
            </button>
          </div>
        )}

        {activeTab === 'migration' && (
          <div className="space-y-3">
            {migrationCommand ? (
              <>
                <pre style={{
                  backgroundColor: 'var(--da-color-bg)',
                  padding: 'var(--da-space-3)',
                  borderRadius: 'var(--da-radius-sm)',
                  overflow: 'auto',
                  fontSize: 'var(--da-font-size-xs)',
                  color: 'var(--da-color-fg)',
                  fontFamily: 'monospace',
                  whiteSpace: 'pre-wrap',
                  wordBreak: 'break-word',
                }}>
                  {migrationCommand}
                </pre>
                <button
                  onClick={() => copyToClipboard(migrationCommand, t('遷移命令', 'migration command'))}
                  style={{
                    padding: 'var(--da-space-2) var(--da-space-3)',
                    backgroundColor: 'var(--da-color-accent)',
                    color: 'var(--da-color-accent-fg)',
                    border: 'none',
                    borderRadius: 'var(--da-radius-md)',
                    fontWeight: 'var(--da-font-weight-semibold)',
                    cursor: 'pointer',
                    fontSize: 'var(--da-font-size-sm)',
                  }}
                >
                  📋 {t('複製遷移命令', 'Copy Migration Command')}
                </button>
              </>
            ) : (
              <p style={{ color: 'var(--da-color-muted)', fontSize: 'var(--da-font-size-sm)' }}>
                {t('遷移命令只在雙堆棧模式下生成', 'Migration commands only generated for dual-stack mode')}
              </p>
            )}
          </div>
        )}

        {activeTab === 'routing' && (
          <div className="space-y-3">
            <p style={{ fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-muted)', marginBottom: 'var(--da-space-2)' }}>
              {t(
                'Alertmanager 路由不以 AlertmanagerConfig CRD 產生：Prometheus Operator 會把它們的路由排在最前面、強制 continue: true 並加上 namespace matcher，平台路由（Watchdog、custom 隔離、synthetic probe、sentinel）因此無法排在第一。用 generate-routes 產出 alertmanager.yaml（各 tenant 的 receiver 寫在 conf.d 的 _routing），交給 Alertmanager 當 configSecret：',
                'Alertmanager routing is not generated as AlertmanagerConfig CRDs: the Prometheus Operator puts their routes first with continue: true and a namespace matcher, so the platform routes (Watchdog, custom isolation, synthetic probe, sentinel) could not come first. Render alertmanager.yaml with generate-routes (each tenant\'s receiver lives in its conf.d _routing) and give it to the Alertmanager as its configSecret:',
              )}
            </p>
            <pre tabIndex={0} role="region" aria-label={t('Alertmanager 路由指令', 'Alertmanager routing commands')} style={{
              backgroundColor: 'var(--da-color-bg)',
              padding: 'var(--da-space-3)',
              borderRadius: 'var(--da-radius-sm)',
              overflow: 'auto',
              fontSize: 'var(--da-font-size-xs)',
              color: 'var(--da-color-fg)',
              fontFamily: 'monospace',
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-word',
              maxHeight: '300px',
            }}>
              {routingCommands}
            </pre>
            <button
              onClick={() => copyToClipboard(routingCommands, t('路由命令', 'routing commands'))}
              style={{
                padding: 'var(--da-space-2) var(--da-space-3)',
                backgroundColor: 'var(--da-color-accent)',
                color: 'var(--da-color-accent-fg)',
                border: 'none',
                borderRadius: 'var(--da-radius-md)',
                fontWeight: 'var(--da-font-weight-semibold)',
                cursor: 'pointer',
                fontSize: 'var(--da-font-size-sm)',
              }}
            >
              📋 {t('複製路由命令', 'Copy Routing Commands')}
            </button>
          </div>
        )}

        {activeTab === 'checklist' && (
          <div style={{ fontSize: 'var(--da-font-size-sm)', color: 'var(--da-color-fg)' }}>
            <ul style={{ listStyleType: 'none', padding: 0, lineHeight: '1.8' }}>
              <li style={{ marginBottom: 'var(--da-space-2)' }}>☐ {t('確認 Prometheus Operator 已安裝且版本正確', 'Confirm Prometheus Operator is installed with correct version')}</li>
              <li style={{ marginBottom: 'var(--da-space-2)' }}>☐ {t(`在 ${config.namespace} namespace 建立 Secret（認證資訊）`, `Create Secret in ${config.namespace} namespace with credentials`)}</li>
              <li style={{ marginBottom: 'var(--da-space-2)' }}>☐ {t('執行 operator-generate 命令產生 PrometheusRule CRD', 'Run operator-generate command to produce PrometheusRule CRDs')}</li>
              <li style={{ marginBottom: 'var(--da-space-2)' }}>☐ {t('套用生成的 YAML 到 Kubernetes 叢集', 'Apply generated YAML to Kubernetes cluster')}</li>
              <li style={{ marginBottom: 'var(--da-space-2)' }}>☐ {t('驗證 PrometheusRule 資源已建立：kubectl get prometheusrules', 'Verify PrometheusRules created: kubectl get prometheusrules')}</li>
              <li style={{ marginBottom: 'var(--da-space-2)' }}>☐ {t('檢查 Prometheus targets 和 Rule evaluation 狀態', 'Check Prometheus targets and Rule evaluation status')}</li>
              {config.ruleMode === 'dual-stack' && (
                <>
                  <li style={{ marginBottom: 'var(--da-space-2)' }}>☐ {t('測試 duplicate 規則檢測（警告/錯誤）', 'Test duplicate rule detection (warnings/errors)')}</li>
                  <li style={{ marginBottom: 'var(--da-space-2)' }}>☐ {t('逐步從 ConfigMap 遷移到 PrometheusRule CRD', 'Gradually migrate from ConfigMap to PrometheusRule CRD')}</li>
                  <li style={{ marginBottom: 'var(--da-space-2)' }}>☐ {t('完全遷移後，移除 ConfigMap 中的規則', 'Remove rules from ConfigMap after complete migration')}</li>
                </>
              )}
              <li style={{ marginBottom: 'var(--da-space-2)' }}>☐ {t('用 generate-routes 產出 alertmanager.yaml，建立 Secret 並設為 Alertmanager 的 configSecret（見「Alertmanager 路由」分頁）', 'Render alertmanager.yaml with generate-routes, create the Secret and set it as the Alertmanager\'s configSecret (see the Alertmanager Routing tab)')}</li>
              <li style={{ marginBottom: 'var(--da-space-2)' }}>☐ {t('刪除舊版 operator-generate 留下的 AlertmanagerConfig（da-tools operator-check 會警告）', 'Delete AlertmanagerConfigs an older operator-generate left behind (da-tools operator-check warns about them)')}</li>
              <li style={{ marginBottom: 'var(--da-space-2)' }}>☐ {t('監控告警是否正確路由到 receiver', 'Monitor if alerts route correctly to receiver')}</li>
              <li>☐ {t('根據文件更新 CHANGELOG 和部署說明', 'Update CHANGELOG and deployment docs')}</li>
            </ul>
          </div>
        )}
      </div>

      {/* Footer note */}
      <div style={{
        padding: 'var(--da-space-3)',
        backgroundColor: 'var(--da-color-warning-soft)',
        border: '1px solid var(--da-color-warning)',
        borderRadius: 'var(--da-radius-md)',
        fontSize: 'var(--da-font-size-xs)',
        color: 'var(--da-color-fg)',
        lineHeight: '1.6',
      }}>
        <p style={{ fontWeight: 'var(--da-font-weight-semibold)', marginBottom: 'var(--da-space-1)' }}>
          <span aria-hidden="true">⚠</span>️ {t('重要提示', 'Important Notes')}
        </p>
        <ul style={{ marginLeft: 'var(--da-space-4)', listStyleType: 'disc' }}>
          <li>{t('在生產環境中執行之前，務必在 staging 環境測試', 'Always test in staging before running in production')}</li>
          <li>{t('備份現有的 rule 配置', 'Back up existing rule configurations')}</li>
          <li>{t('檢查 RBAC 和 Secret 訪問權限', 'Verify RBAC and Secret access permissions')}</li>
          <li>
            <a href={`${REPO_BASE}/${t('docs/integration/prometheus-operator-integration.md', 'docs/integration/prometheus-operator-integration.en.md')}`} target="_blank" rel="noopener noreferrer" style={{ color: 'inherit', textDecoration: 'underline' }}>
              {t('詳見：Prometheus Operator 整合', 'See: Prometheus Operator Integration')}
            </a>
          </li>
        </ul>
      </div>
    </div>
  );
}

export { StepReview };
