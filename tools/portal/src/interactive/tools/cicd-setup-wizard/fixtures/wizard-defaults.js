---
title: "CI/CD Setup Wizard — Default catalogs"
purpose: |
  Static data tables for the CI/CD Setup Wizard: step metadata, CI
  platform choices, deployment-mode choices. The Rule Pack list is
  _common/data/pack-catalog.js.

  Public API:
    CICD_STEPS              ordered step metadata
    CICD_CI_OPTIONS         GitHub Actions / GitLab CI / both
    CICD_DEPLOY_OPTIONS     Kustomize / Helm

  Closure deps: reads window.__t at consumer call time.
---

const t = window.__t || ((zh, en) => en);

const CICD_STEPS = [
  { id: 'ci', label: () => t('CI/CD 平台', 'CI/CD Platform') },
  { id: 'deploy', label: () => t('部署方式', 'Deployment Mode') },
  { id: 'packs', label: () => t('Rule Packs', 'Rule Packs') },
  { id: 'tenants', label: () => t('Tenant 設定', 'Tenant Setup') },
  { id: 'review', label: () => t('檢視與產出', 'Review & Generate') },
];


const CICD_CI_OPTIONS = [
  { id: 'github', label: 'GitHub Actions', icon: '🐙', desc: () => t('最廣泛使用的 CI/CD，直接整合 GitHub', 'Most widely used CI/CD, built into GitHub.') },
  { id: 'gitlab', label: 'GitLab CI', icon: '🦊', desc: () => t('GitLab 內建 CI/CD，支援自託管', 'GitLab built-in CI/CD, supports self-hosted.') },
  { id: 'both', label: t('兩者皆有', 'Both'), icon: '🔄', desc: () => t('同時產生 GitHub Actions 和 GitLab CI 配置', 'Generate both GitHub Actions and GitLab CI configs.') },
];

const CICD_DEPLOY_OPTIONS = [
  { id: 'kustomize', label: 'Kustomize', icon: '📦', desc: () => t('推薦入門：切好的 ConfigMap 提交進 git，GitOps 控制器同步的就是 review 看過的內容', 'Recommended to start: the split ConfigMaps are committed to git, so a GitOps controller syncs exactly what review saw.') },
  { id: 'helm', label: 'Helm', icon: '⛵', desc: () => t('使用 threshold-exporter Helm chart 管理', 'Managed via threshold-exporter Helm chart.') },
];

export { CICD_STEPS, CICD_CI_OPTIONS, CICD_DEPLOY_OPTIONS };
