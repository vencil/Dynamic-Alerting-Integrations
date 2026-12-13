---
title: "CI/CD Setup Wizard"
version: v2.9.0
lang: en
dependencies: [
  "cicd-setup-wizard/fixtures/wizard-defaults.js",
  "cicd-setup-wizard/utils/generators.js",
  "_common/components/ErrorBoundary.jsx",
  "_common/hooks/useCopyToClipboard.js"
]
---

import React, { useState, useMemo } from 'react';
// TRK-230e: ESM imports.
import { CICD_STEPS as STEPS, CICD_RULE_PACKS as RULE_PACKS, CICD_CI_OPTIONS as CI_OPTIONS, CICD_DEPLOY_OPTIONS as DEPLOY_OPTIONS } from './cicd-setup-wizard/fixtures/wizard-defaults.js';
import { CICD_DEFAULT_DA_TOOLS_IMAGE, cicdGenerateInitCommand as generateInitCommand, cicdGenerateDockerCommand as generateDockerCommand, cicdGenerateFileTree as generateFileTree, cicdGenerateGitHubActionsPreview as generateGitHubActionsPreview } from './cicd-setup-wizard/utils/generators.js';
// PR-portal-11: per-step subtree boundary (see operator-setup-wizard).
import { ErrorBoundary } from './_common/components/ErrorBoundary.jsx';
import { useCopyToClipboard } from './_common/hooks/useCopyToClipboard.js';

const t = window.__t || ((zh, en) => en);

/* ── Step components ── */

function StepCI({ config, onChange }) {
  return (
    <div>
      <h3 className="text-lg font-semibold mb-2">{t('選擇 CI/CD 平台', 'Choose CI/CD Platform')}</h3>
      <p className="text-sm text-[color:var(--da-color-muted)] mb-4">
        {t('da-tools init 會為你產生對應的 pipeline 配置檔。', 'da-tools init will generate the corresponding pipeline config files.')}
      </p>
      <div className="grid grid-cols-1 gap-3" role="radiogroup" aria-label={t('CI/CD 平台選擇', 'CI/CD platform selection')}>
        {CI_OPTIONS.map(opt => (
          <button
            key={opt.id}
            onClick={() => onChange({ ...config, ci: opt.id })}
            role="radio"
            aria-checked={config.ci === opt.id}
            className={`p-4 rounded-lg border-2 text-left transition-all ${
              config.ci === opt.id
                ? 'border-[color:var(--da-color-accent)] bg-[color:var(--da-color-accent-soft)]'
                : 'border-[color:var(--da-color-surface-border)] hover:border-[color:var(--da-color-card-hover-border)]'
            }`}
          >
            <div className="flex items-center gap-3">
              <span className="text-2xl" aria-hidden="true">{opt.icon}</span>
              <div>
                <div className="font-medium text-[color:var(--da-color-fg)]">{opt.label}</div>
                <div className="text-xs text-[color:var(--da-color-muted)]">{opt.desc()}</div>
              </div>
            </div>
          </button>
        ))}
      </div>
    </div>
  );
}

function StepDeploy({ config, onChange }) {
  return (
    <div>
      <h3 className="text-lg font-semibold mb-2">{t('選擇部署方式', 'Choose Deployment Mode')}</h3>
      <p className="text-sm text-[color:var(--da-color-muted)] mb-4">
        {t('從 YAML 配置到 Kubernetes ConfigMap 的部署路徑。', 'The deployment path from YAML configs to Kubernetes ConfigMap.')}
      </p>
      <div className="grid grid-cols-1 gap-3" role="radiogroup" aria-label={t('部署方式選擇', 'Deployment mode selection')}>
        {DEPLOY_OPTIONS.map(opt => (
          <button
            key={opt.id}
            onClick={() => onChange({ ...config, deploy: opt.id })}
            role="radio"
            aria-checked={config.deploy === opt.id}
            className={`p-4 rounded-lg border-2 text-left transition-all ${
              config.deploy === opt.id
                ? 'border-[color:var(--da-color-accent)] bg-[color:var(--da-color-accent-soft)]'
                : 'border-[color:var(--da-color-surface-border)] hover:border-[color:var(--da-color-card-hover-border)]'
            }`}
          >
            <div className="flex items-center gap-3">
              <span className="text-2xl" aria-hidden="true">{opt.icon}</span>
              <div>
                <div className="font-medium text-[color:var(--da-color-fg)]">{opt.label}</div>
                <div className="text-xs text-[color:var(--da-color-muted)]">{opt.desc()}</div>
              </div>
            </div>
          </button>
        ))}
      </div>
    </div>
  );
}

function StepPacks({ config, onChange }) {
  const categories = useMemo(() => {
    const groups = {};
    for (const p of RULE_PACKS) {
      if (!groups[p.category]) groups[p.category] = [];
      groups[p.category].push(p);
    }
    return groups;
  }, []);

  const catLabels = {
    database: () => t('資料庫', 'Databases'),
    messaging: () => t('訊息佇列', 'Messaging'),
    runtime: () => t('運行環境', 'Runtime'),
    webserver: () => t('網頁伺服器', 'Web Servers'),
    infrastructure: () => t('基礎設施', 'Infrastructure'),
  };

  const toggle = (id) => {
    const next = config.packs.includes(id)
      ? config.packs.filter(x => x !== id)
      : [...config.packs, id];
    onChange({ ...config, packs: next });
  };

  return (
    <div>
      <h3 className="text-lg font-semibold mb-2">{t('選擇 Rule Pack', 'Select Rule Packs')}</h3>
      <p className="text-sm text-[color:var(--da-color-muted)] mb-4">
        {t('選擇你需要監控的技術。operational 和 platform pack 自動啟用。', 'Select technologies to monitor. Operational and platform packs are auto-enabled.')}
      </p>
      <div className="space-y-4">
        {Object.entries(categories).map(([cat, packs]) => (
          <div key={cat}>
            <div className="text-xs font-medium text-[color:var(--da-color-muted)] uppercase tracking-wide mb-2" id={`pack-cat-${cat}`}>
              {catLabels[cat] ? catLabels[cat]() : cat}
            </div>
            <div className="grid grid-cols-2 gap-2" role="group" aria-labelledby={`pack-cat-${cat}`}>
              {packs.map(p => {
                const isSelected = config.packs.includes(p.id);
                return (
                  <button
                    key={p.id}
                    onClick={() => toggle(p.id)}
                    aria-pressed={isSelected}
                    className={`p-3 rounded-lg border text-left text-sm transition-all ${
                      isSelected
                        ? 'border-[color:var(--da-color-accent)] bg-[color:var(--da-color-accent-soft)]'
                        : 'border-[color:var(--da-color-surface-border)] hover:border-[color:var(--da-color-card-hover-border)]'
                    }`}
                  >
                    <span className="mr-2" aria-hidden="true">{p.icon}</span>
                    <span className={isSelected ? 'font-medium text-[color:var(--da-color-fg)]' : 'text-[color:var(--da-color-fg)]'}>{p.label}</span>
                    {isSelected && <span className="ml-1 text-[color:var(--da-color-accent)]" aria-hidden="true">✓</span>}
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </div>
      <div
        className="mt-3 p-2 bg-[color:var(--da-color-surface-hover)] rounded text-xs text-[color:var(--da-color-muted)]"
        role="status"
        aria-live="polite"
      >
        {t(`已選 ${config.packs.length} 個 Rule Pack（+ operational、platform 自動啟用 = ${config.packs.length + 2} 個）`,
           `${config.packs.length} selected (+ operational, platform auto-enabled = ${config.packs.length + 2} total)`)}
      </div>
    </div>
  );
}

function StepTenants({ config, onChange }) {
  const [input, setInput] = useState('');

  const addTenant = () => {
    const name = input.trim().toLowerCase().replace(/[^a-z0-9-]/g, '-');
    if (name && !config.tenants.includes(name)) {
      onChange({ ...config, tenants: [...config.tenants, name] });
      setInput('');
    }
  };

  const removeTenant = (name) => {
    onChange({ ...config, tenants: config.tenants.filter(t => t !== name) });
  };

  return (
    <div>
      <h3 className="text-lg font-semibold mb-2">{t('設定 Tenant', 'Configure Tenants')}</h3>
      <p className="text-sm text-[color:var(--da-color-muted)] mb-4">
        {t('每個 tenant 代表一組獨立的閾值配置。例如 prod-mariadb, staging-redis。',
           'Each tenant represents an independent threshold config set. e.g. prod-mariadb, staging-redis.')}
      </p>

      <div className="flex gap-2 mb-4">
        <label htmlFor="cicd-tenant-input" className="sr-only">{t('Tenant 名稱', 'Tenant name')}</label>
        <input
          id="cicd-tenant-input"
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && addTenant()}
          placeholder={t('輸入 tenant 名稱...', 'Enter tenant name...')}
          aria-label={t('Tenant 名稱', 'Tenant name')}
          className="flex-1 px-3 py-2 border border-[color:var(--da-color-surface-border)] rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-focus-ring)]"
        />
        <button
          onClick={addTenant}
          disabled={!input.trim()}
          className="px-4 py-2 bg-[color:var(--da-color-accent)] text-white rounded-lg text-sm hover:bg-[color:var(--da-color-accent-hover)] disabled:opacity-50"
        >
          {t('新增', 'Add')}
        </button>
      </div>

      {/* Quick-add suggestions */}
      <div className="flex flex-wrap gap-1.5 mb-4" role="group" aria-label={t('快速新增 tenant', 'Quick add tenants')}>
        <span className="text-xs text-[color:var(--da-color-muted)] self-center">{t('快速新增：', 'Quick add:')}</span>
        {['prod-mariadb', 'prod-redis', 'staging-app', 'dev-testing', 'prod-kafka'].map(name => (
          <button
            key={name}
            onClick={() => {
              if (!config.tenants.includes(name)) {
                onChange({ ...config, tenants: [...config.tenants, name] });
              }
            }}
            disabled={config.tenants.includes(name)}
            aria-label={t(`快速新增 ${name}`, `Quick add ${name}`)}
            className="text-xs px-2 py-1 bg-[color:var(--da-color-tag-bg)] hover:bg-[color:var(--da-color-surface-hover)] rounded disabled:opacity-30"
          >
            + {name}
          </button>
        ))}
      </div>

      {config.tenants.length > 0 && (
        <div className="space-y-1" role="list" aria-label={t('已新增的 tenant', 'Added tenants')}>
          {config.tenants.map(name => (
            <div key={name} role="listitem" className="flex items-center justify-between p-2 bg-[color:var(--da-color-surface-hover)] rounded">
              <code className="text-sm font-mono text-[color:var(--da-color-fg)]">{name}</code>
              <button
                onClick={() => removeTenant(name)}
                aria-label={t(`移除 tenant ${name}`, `Remove tenant ${name}`)}
                className="text-xs font-semibold text-[color:var(--da-color-error-text)] hover:opacity-80"
              >
                {t('移除', 'Remove')}
              </button>
            </div>
          ))}
        </div>
      )}

      {config.tenants.length === 0 && (
        <div
          className="text-sm text-[color:var(--da-color-muted)] text-center py-4"
          role="status"
          aria-live="polite"
        >
          {t('尚未新增 tenant', 'No tenants added yet')}
        </div>
      )}
    </div>
  );
}

function StepReview({ config, onChange }) {
  const cmd = useCopyToClipboard();
  const docker = useCopyToClipboard();
  const [showPipeline, setShowPipeline] = useState(false);

  const initCmd = generateInitCommand(config);
  const dockerCmd = generateDockerCommand(config);
  const fileTree = generateFileTree(config);

  const isComplete = config.ci && config.deploy && config.packs.length > 0 && config.tenants.length > 0;

  return (
    <div>
      <h3 className="text-lg font-semibold mb-2">{t('檢視配置', 'Review Configuration')}</h3>

      {!isComplete && (
        <div
          className="p-3 bg-[color:var(--da-color-warning-soft)] border border-[color:color-mix(in_srgb,var(--da-color-warning)_30%,transparent)] rounded-lg text-sm text-[color:var(--da-color-warning-text)] mb-4"
          role="alert"
          aria-live="polite"
        >
          {t('請完成所有步驟後再產生命令。', 'Please complete all steps before generating commands.')}
        </div>
      )}

      {/* Summary */}
      <div
        className="grid grid-cols-2 gap-3 mb-4"
        role="status"
        aria-live="polite"
        aria-atomic="true"
        aria-label={t('配置摘要', 'Configuration summary')}
      >
        <div className="p-3 bg-[color:var(--da-color-surface-hover)] rounded-lg">
          <div className="text-xs text-[color:var(--da-color-muted)]">{t('CI/CD 平台', 'CI/CD Platform')}</div>
          <div className="font-medium text-sm text-[color:var(--da-color-fg)]">{CI_OPTIONS.find(o => o.id === config.ci)?.label || '-'}</div>
        </div>
        <div className="p-3 bg-[color:var(--da-color-surface-hover)] rounded-lg">
          <div className="text-xs text-[color:var(--da-color-muted)]">{t('部署方式', 'Deployment')}</div>
          <div className="font-medium text-sm text-[color:var(--da-color-fg)]">{DEPLOY_OPTIONS.find(o => o.id === config.deploy)?.label || '-'}</div>
        </div>
        <div className="p-3 bg-[color:var(--da-color-surface-hover)] rounded-lg">
          <div className="text-xs text-[color:var(--da-color-muted)]">Rule Packs</div>
          <div className="font-medium text-sm text-[color:var(--da-color-fg)]">{config.packs.length} + 2 {t('自動', 'auto')}</div>
        </div>
        <div className="p-3 bg-[color:var(--da-color-surface-hover)] rounded-lg">
          <div className="text-xs text-[color:var(--da-color-muted)]">Tenants</div>
          <div className="font-medium text-sm text-[color:var(--da-color-fg)]">{config.tenants.length}</div>
        </div>
      </div>

      {isComplete && (
        <>
          {/* Sits with the artifacts rather than as a 6th step: it has a
              working default, and the only reason to touch it is to watch the
              outputs below change. #1351 — the CLI leg has carried
              --da-tools-image since it shipped; this hand-kept twin had the
              reference typed into its template literals with no way out. */}
          <div className="mb-4">
            <label
              htmlFor="cicd-da-tools-image"
              className="block text-sm font-medium text-[color:var(--da-color-fg)] mb-1"
            >
              {t('da-tools 映像', 'da-tools image')}
            </label>
            <input
              id="cicd-da-tools-image"
              type="text"
              value={config.daToolsImage ?? ''}
              onChange={(e) => onChange({ ...config, daToolsImage: e.target.value })}
              placeholder={CICD_DEFAULT_DA_TOOLS_IMAGE}
              aria-label={t('da-tools 映像', 'da-tools image')}
              aria-describedby="cicd-da-tools-image-help"
              className="w-full px-3 py-2 border border-[color:var(--da-color-surface-border)] rounded-lg text-sm font-mono focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-focus-ring)]"
            />
            <p id="cicd-da-tools-image-help" className="mt-1 text-xs text-[color:var(--da-color-muted)]">
              {t('留空則用預設：這一版 da-tools 的固定版號 tag。等同 CLI 的 --da-tools-image。:latest 我們會移動；換成你自己的 registry 時，tag 一樣可能被重指——要可重現請釘 digest。',
                 'Blank uses the default: this da-tools release\'s version tag. Same knob as the CLI --da-tools-image. We move :latest; a tag on your own registry can be repointed too — pin a digest if you need reproducibility.')}
            </p>
          </div>

          {/* da-tools init command */}
          <div className="mb-4">
            <div className="flex items-center justify-between mb-1">
              <span className="text-sm font-medium text-[color:var(--da-color-fg)]">da-tools init {t('命令', 'command')}</span>
              <button
                onClick={() => cmd.copy(initCmd)}
                aria-label={t('複製 da-tools init 命令', 'Copy da-tools init command')}
                className={`text-xs px-2 py-1 rounded ${cmd.copied ? 'bg-[color:var(--da-color-success)] text-white' : 'bg-[color:var(--da-color-tag-bg)] hover:bg-[color:var(--da-color-surface-hover)]'}`}
              >
                {cmd.copied ? <span aria-hidden="true">✓</span> : t('複製', 'Copy')}
              </button>
            </div>
            <pre className="bg-[color:var(--da-color-hero-bg)] text-[color:var(--da-color-success)] p-4 rounded-lg text-xs font-mono overflow-x-auto">
              {initCmd}
            </pre>
          </div>

          {/* Docker run command */}
          <div className="mb-4">
            <div className="flex items-center justify-between mb-1">
              <span className="text-sm font-medium text-[color:var(--da-color-fg)]">{t('Docker 一鍵執行', 'Docker one-liner')}</span>
              <button
                onClick={() => docker.copy(dockerCmd)}
                aria-label={t('複製 Docker 命令', 'Copy Docker command')}
                className={`text-xs px-2 py-1 rounded ${docker.copied ? 'bg-[color:var(--da-color-success)] text-white' : 'bg-[color:var(--da-color-tag-bg)] hover:bg-[color:var(--da-color-surface-hover)]'}`}
              >
                {docker.copied ? <span aria-hidden="true">✓</span> : t('複製', 'Copy')}
              </button>
            </div>
            <pre className="bg-[color:var(--da-color-hero-bg)] text-[color:var(--da-color-hero-accent)] p-4 rounded-lg text-xs font-mono overflow-x-auto">
              {dockerCmd}
            </pre>
          </div>

          {/* File tree */}
          <div className="mb-4">
            <span className="text-sm font-medium text-[color:var(--da-color-fg)]">{t('產生的檔案結構', 'Generated file structure')}</span>
            <pre className="mt-1 bg-[color:var(--da-color-surface-hover)] p-4 rounded-lg text-xs font-mono border border-[color:var(--da-color-surface-border)] text-[color:var(--da-color-fg)]">
              {fileTree}
            </pre>
          </div>

          {/* Pipeline preview toggle */}
          <button
            onClick={() => setShowPipeline(!showPipeline)}
            aria-expanded={showPipeline}
            className="text-sm text-[color:var(--da-color-accent)] hover:text-[color:var(--da-color-accent-hover)] mb-2"
          >
            {showPipeline
              ? t('▾ 收起 Pipeline 預覽', '▾ Hide pipeline preview')
              : t('▸ 展開 Pipeline 預覽', '▸ Show pipeline preview')}
          </button>
          {showPipeline && (config.ci === 'github' || config.ci === 'both') && (
            <div className="mb-4">
              <span className="text-xs font-medium text-[color:var(--da-color-muted)]">.github/workflows/dynamic-alerting.yaml</span>
              <pre className="mt-1 bg-[color:var(--da-color-hero-bg)] text-[color:var(--da-color-hero-fg)] p-4 rounded-lg text-xs font-mono overflow-x-auto max-h-64 overflow-y-auto">
                {generateGitHubActionsPreview(config)}
              </pre>
            </div>
          )}

          {/* Next steps */}
          <div className="mt-4 p-4 bg-[color:var(--da-color-info-soft)] rounded-lg border border-[color:color-mix(in_srgb,var(--da-color-info)_30%,transparent)]">
            <h4 className="text-sm font-medium text-[color:var(--da-color-accent-hover)] mb-2">{t('下一步', 'Next Steps')}</h4>
            <ol className="text-sm text-[color:var(--da-color-fg)] space-y-1 list-decimal list-inside">
              <li>{t('在你的 repo 根目錄執行上方的 Docker 命令', 'Run the Docker command above in your repo root')}</li>
              <li>{t('編輯 conf.d/ 中的 tenant YAML，調整閾值', 'Edit tenant YAML in conf.d/, adjust thresholds')}</li>
              {/* ⛔ #1357. This step used to read "git commit → CI auto-runs
                  Validate + Generate" for every platform, which was false on
                  the GitLab leg: GitLab auto-loads the repository-root
                  `.gitlab-ci.yml` and nothing else, so the generated
                  `.gitlab-ci.d/dynamic-alerting.yml` did not run at all. `init`
                  now writes that root shell too — unless the repo already has
                  one, which it never edits, and that is the case this text has
                  to name because the wizard cannot see the target repo. */}
              {(config.ci === 'gitlab' || config.ci === 'both') && (
                <li>
                  {/* ⛔ The include MUST be rendered as a two-line block, never
                      folded into the sentence. The key and its first sequence
                      entry on one line is not valid YAML — `yaml.safe_load`
                      rejects it with "sequence entries are not allowed here" —
                      so a reader who pasted the folded form into their root
                      `.gitlab-ci.yml` got a file GitLab cannot parse: the whole
                      pipeline stops loading, strictly worse than the unwired
                      state this step exists to fix.
                      NOTE: this comment deliberately does NOT spell the folded
                      form out.
                      `test_every_include_snippet_we_show_a_customer_parses_as_yaml`
                      scans this file for it, and an example
                      inside a warning about the example is indistinguishable
                      from the real thing — the same trap that made the nightly
                      matrix comment pull a whole module into its scan.
                      NOTE: no status glyphs in this comment either — the
                      axe-lite-static hook scans JSX source for them and does
                      not exclude comments, so one here fails the commit with a
                      finding that points at an unrelated line. */}
                  {t('GitLab：根目錄 .gitlab-ci.yml 是 GitLab 唯一會自動載入的路徑。你的 repo 沒有這個檔案時，init 會產生一份，核心就是下面這個 include 區塊。',
                     'GitLab: the repo-root .gitlab-ci.yml is the only path GitLab auto-loads. If your repo does not have one, init generates it, and the include block below is its working part.')}
                  {/* ⛔ 「已經有根檔」不是一種情況而是好幾種，而最危險的那種
                      是「已經有 include: 這個鍵」——那時候再貼一個 include:
                      鍵會讓 YAML 的後者覆蓋前者（safe_load 取最後一個），
                      客戶既有的 template（SAST/Dependency-Scanning 這類預設
                      引導）就這樣靜默消失；嚴格 loader 則直接 duplicate key
                      報錯。CLI 對這一格有明文警告，精靈原本沒有——精靈看不到
                      目標 repo，所以它必須把兩種情況都講出來，而不是給一句
                      「貼上去就好」。 */}
                  <br />
                  {t('若你的 repo 已經有根目錄 .gitlab-ci.yml：init 不會改動它，需要你自己接。此時要看它有沒有 include: 這個鍵——沒有的話，把下面整塊加在檔案最後；已經有的話，只把 - local: 那一項加進你既有的 include: 底下，不要再開第二個 include: 鍵（後者會蓋掉前者，你原本的 template 會消失）。實際跑 init 時，它會判斷你的檔案屬於哪一種並印出對應的做法。',
                     'If your repo already has a root .gitlab-ci.yml: init leaves it untouched and you wire it yourself. Check whether it already has an include: key — if not, append the whole block below at the end of the file; if it does, add only the - local: item under your existing include:, and do NOT introduce a second include: key (the later one replaces the earlier, so your existing templates would vanish). Running init prints which of these cases your file is in.')}
                  <pre className="mt-1 bg-[color:var(--da-color-surface-hover)] p-4 rounded-lg text-xs font-mono border border-[color:var(--da-color-surface-border)] text-[color:var(--da-color-fg)]">
                    {'include:\n  - local: .gitlab-ci.d/dynamic-alerting.yml'}
                  </pre>
                </li>
              )}
              {/* GitLab's blast radius (issue 1444) runs in merge request
                  pipelines only and publishes an artifact, not a comment. It
                  was absent from #1358 until the image carried git; this list
                  said "Validate + Generate" for GitLab for two commits after
                  that removal, so it names what the pipeline actually does. */}
              <li>{config.ci === 'gitlab'
                ? t('git commit → GitLab CI 執行 Validate（前提是上一步的 include 已就位）；merge request pipeline 另外算 blast radius，報告在 job log 與 MR 頁面的 artifact 連結（不貼成 comment）', 'git commit → GitLab CI runs Validate (once the include above is in place); merge request pipelines also compute the blast radius, reported in the job log and an artifact linked from the MR page (not as a comment)')
                : config.ci === 'both'
                  ? t('git commit → GitHub Actions 自動執行 Validate + Generate；GitLab CI 在 include 就位後執行 Validate，merge request pipeline 另外算 blast radius（報告是 artifact，不貼成 comment）', 'git commit → GitHub Actions auto-runs Validate + Generate; GitLab CI runs Validate once the include is in place, and merge request pipelines also compute the blast radius (reported as an artifact, not a comment)')
                  : t('git commit → GitHub Actions 自動執行 Validate + Generate', 'git commit → GitHub Actions auto-runs Validate + Generate')}</li>
              <li>{t('PR 審核通過後手動觸發 Apply', 'After PR approval, manually trigger Apply')}</li>
            </ol>
          </div>
        </>
      )}
    </div>
  );
}

/* ── Main Wizard Component ── */
export default function CICDSetupWizard() {
  const [step, setStep] = useState(0);
  const [config, setConfig] = useState({
    ci: 'github',
    deploy: 'kustomize',
    packs: ['mariadb', 'kubernetes'],
    tenants: [],
    // #1351 — same knob and same default as the CLI's --da-tools-image. Not a
    // step of its own (canNext / STEPS are untouched): it has a working
    // default and nothing about it can block the wizard.
    daToolsImage: CICD_DEFAULT_DA_TOOLS_IMAGE,
  });

  const canNext = useMemo(() => {
    switch (step) {
      case 0: return !!config.ci;
      case 1: return !!config.deploy;
      case 2: return config.packs.length > 0;
      case 3: return config.tenants.length > 0;
      default: return false;
    }
  }, [step, config]);

  return (
    <div className="max-w-3xl mx-auto">
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-[color:var(--da-color-fg)]">
          {t('CI/CD 導入精靈', 'CI/CD Setup Wizard')}
        </h1>
        <p className="text-[color:var(--da-color-muted)] mt-1">
          {t('四步產出完整的 da-tools init 命令和 CI/CD 配置 — 從零到部署。',
             'Four steps to generate your complete da-tools init command and CI/CD config — from zero to deployment.')}
        </p>
      </div>

      {/* Step indicator */}
      <div
        className="flex items-center mb-6 bg-[color:var(--da-color-surface-hover)] rounded-lg p-2"
        role="list"
        aria-label={t('CI/CD 設定步驟', 'CI/CD setup steps')}
      >
        {STEPS.map((s, i) => (
          <React.Fragment key={s.id}>
            {i > 0 && <div className={`flex-1 h-0.5 ${i <= step ? 'bg-[color:var(--da-color-accent)]' : 'bg-[color:var(--da-color-surface-border)]'}`} aria-hidden="true" />}
            <button
              // Back only: a later step is reached through Next, which holds
              // canNext (a step bar that jumps ahead skipped "0 packs").
              onClick={() => i <= step && setStep(i)}
              disabled={i > step}
              role="listitem"
              aria-current={i === step ? 'step' : undefined}
              className={`flex items-center gap-1.5 px-2.5 py-1.5 rounded-md text-xs font-medium transition-colors ${
                i === step ? 'bg-[color:var(--da-color-accent)] text-white' :
                i < step ? 'text-[color:var(--da-color-accent)] hover:bg-[color:var(--da-color-accent-soft)]' : 'text-[color:var(--da-color-muted)]'
              }`}
            >
              <span className={`w-5 h-5 rounded-full flex items-center justify-center text-xs ${
                i < step ? 'bg-[color:var(--da-color-accent-soft)] text-[color:var(--da-color-accent)]' :
                i === step ? 'bg-[color:var(--da-color-surface)] text-[color:var(--da-color-accent)]' : 'bg-[color:var(--da-color-tag-bg)] text-[color:var(--da-color-tag-fg)]'
              }`} aria-hidden="true">
                {i < step ? <span aria-hidden="true">✓</span> : i + 1}
              </span>
              <span className="hidden sm:inline">{s.label()}</span>
            </button>
          </React.Fragment>
        ))}
      </div>

      {/* Step content */}
      <div
        className="bg-[color:var(--da-color-surface)] rounded-lg border border-[color:var(--da-color-surface-border)] p-6 mb-4"
        role="region"
        aria-label={t(`步驟 ${step + 1} 內容`, `Step ${step + 1} content`)}
      >
        {/* PR-portal-11: single boundary keyed by step index → fresh
            mount per step transition; one boundary instead of 5
            wraps keeps the diff small. */}
        <ErrorBoundary
          key={step}
          scope={'cicd-setup-wizard/step/' + step}
        >
          {step === 0 && <StepCI config={config} onChange={setConfig} />}
          {step === 1 && <StepDeploy config={config} onChange={setConfig} />}
          {step === 2 && <StepPacks config={config} onChange={setConfig} />}
          {step === 3 && <StepTenants config={config} onChange={setConfig} />}
          {step === 4 && <StepReview config={config} onChange={setConfig} />}
        </ErrorBoundary>
      </div>

      {/* Navigation */}
      <div className="flex justify-between">
        <button
          onClick={() => setStep(Math.max(0, step - 1))}
          disabled={step === 0}
          className="px-4 py-2 text-sm font-medium text-[color:var(--da-color-fg)] bg-[color:var(--da-color-tag-bg)] rounded-lg hover:bg-[color:var(--da-color-surface-hover)] disabled:opacity-30"
        >
          {t('上一步', 'Back')}
        </button>
        {step < STEPS.length - 1 ? (
          <button
            onClick={() => setStep(step + 1)}
            disabled={!canNext}
            className="px-4 py-2 text-sm font-medium text-white bg-[color:var(--da-color-accent)] rounded-lg hover:bg-[color:var(--da-color-accent-hover)] disabled:opacity-50"
          >
            {t('下一步', 'Next')}
          </button>
        ) : (
          <div className="text-sm text-[color:var(--da-color-muted)]">
            {t('複製上方命令開始執行', 'Copy the command above to get started')}
          </div>
        )}
      </div>
    </div>
  );
}
