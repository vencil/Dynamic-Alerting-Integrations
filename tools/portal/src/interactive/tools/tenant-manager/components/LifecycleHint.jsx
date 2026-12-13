---
title: "Tenant Manager — LifecycleHint"
purpose: |
  Adding and removing a tenant is not done on this page (tenant-api has no
  endpoint for either: a tenant is a file in conf.d). One line says where
  it is done: the da-tools command and the tenant lifecycle guide.
  Both commands exist (`da-tools scaffold --help`, `da-tools offboard
  --help`); tests/tenant-manager-lifecycle.test.tsx checks that the guide
  it links to is a file in the repo.
---

const t = window.__t || ((zh, en) => en);

const REPO_BASE = 'https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main';
const GUIDE = { zh: 'docs/scenarios/tenant-lifecycle.md', en: 'docs/scenarios/tenant-lifecycle.en.md' };

const hintStyle = {
  marginTop: 'var(--da-space-2)',
  fontSize: 'var(--da-font-size-xs-sm)',
  color: 'var(--da-color-muted)',
  lineHeight: 1.5,
};

const linkStyle = { color: 'var(--da-color-accent)', textDecoration: 'underline' };

function LifecycleHint() {
  const guide = t(GUIDE.zh, GUIDE.en);
  return (
    <p style={hintStyle} data-testid="lifecycle-hint">
      {t('新增或下線租戶不在這裡做：新增用 ', 'Adding or removing a tenant is not done here: add one with ')}
      <code>da-tools scaffold</code>
      {t('，下線用 ', ', remove one with ')}
      <code>da-tools offboard &lt;tenant&gt;</code>
      {t('（預設只預檢）。步驟見', ' (a dry check unless --execute). Steps: ')}
      <a href={`${REPO_BASE}/${guide}`} target="_blank" rel="noopener noreferrer" data-testid="lifecycle-guide" style={linkStyle}>
        {t('〈租戶生命週期〉', 'Tenant lifecycle guide')}
      </a>
      {t('。', '.')}
    </p>
  );
}

export { LifecycleHint };
