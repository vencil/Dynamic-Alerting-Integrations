---
title: "Tenant Manager — Banners"
purpose: |
  The page's notices, each a pure function of its props (whether the page
  can write at all is the ToolShell banner's, utils/capability.js):
    ScopeCallout       first-visit pointer at the access-scope panel
    SearchStatus       how many tenants are listed (read out, not shown), or
                       that a later search failed: the list is the last result
    PendingPRsBanner   open write-back PRs/MRs (ADR-301)
---

import { styles } from '../styles.js';

const t = window.__t || ((zh, en) => en);

const pageNotice = {
  maxWidth: styles.layout.maxWidth, // the page column
  margin: '0 auto var(--da-space-4)',
  border: '1px solid var(--da-color-warning)',
  backgroundColor: 'var(--da-color-warning-soft)',
  borderRadius: 'var(--da-radius-md)',
  padding: 'var(--da-space-3) var(--da-space-4)',
  fontSize: 'var(--da-font-size-sm-md)',
  color: 'var(--da-color-fg)',
};
const rowNotice = { ...pageNotice, display: 'flex', alignItems: 'center', gap: 'var(--da-space-2)' };
const listNotice = { ...pageNotice, maxWidth: 'none', margin: '0 0 var(--da-space-4)' };
const calloutStyle = {
  ...rowNotice,
  backgroundColor: 'var(--da-color-info-soft)',
  border: '1px solid var(--da-color-accent)',
  justifyContent: 'space-between',
  gap: 'var(--da-space-3)',
  flexWrap: 'wrap',
};
const prBannerStyle = { ...listNotice, display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 'var(--da-space-2)' };
const prLinkStyle = {
  padding: 'var(--da-space-1) var(--da-space-2)', borderRadius: 'var(--da-radius-sm)',
  backgroundColor: 'var(--da-color-surface)', color: 'var(--da-color-warning-text)',
  border: '1px solid var(--da-color-warning)',
  fontSize: 'var(--da-font-size-xs)', textDecoration: 'none',
  fontWeight: 'var(--da-font-weight-medium)',
};
const strong = { fontWeight: 'var(--da-font-weight-medium)' };
const icon = { fontSize: 'var(--da-font-size-md)' };

function ScopeCallout({ onOpen, onDismiss }) {
  return (
    <div role="status" aria-live="polite" aria-atomic="true" data-testid="scope-callout" style={calloutStyle}>
      <span>
        {t('第一次使用？先檢視自己的身分與存取範圍（/me），了解你能看到與操作哪些租戶。',
          'First time here? Start by reviewing your identity and access scope (/me) to see which tenants you can view and manage.')}
      </span>
      <span style={{ display: 'flex', alignItems: 'center', gap: 'var(--da-space-2)', flexShrink: 0 }}>
        <button type="button" style={styles.button} data-testid="scope-callout-open" onClick={onOpen}>
          {t('檢視存取範圍', 'View access scope')}
        </button>
        <button
          type="button"
          style={{ ...styles.button, ...styles.buttonSecondary }}
          aria-label={t('關閉提示', 'Dismiss notice')}
          data-testid="scope-callout-dismiss"
          onClick={onDismiss}
        >
          ✕
        </button>
      </span>
    </div>
  );
}

// The live region stays in the page and only its content changes: one that
// arrives together with its text is not read out (#4898, heard with NVDA).
function SearchStatus({ searchError, count }) {
  return (
    <div role="status" data-testid="search-status">
      {!searchError && (
        <span className="sr-only">{t(`列出 ${count} 個租戶`, `${count} ${count === 1 ? 'tenant' : 'tenants'} listed`)}</span>
      )}
      {searchError && (
        <div data-testid="search-error-notice" style={listNotice}>
          {searchError.status
            ? t(`搜尋失敗（HTTP ${searchError.status}），下方仍是上一次的結果。`, `The search failed (HTTP ${searchError.status}); the list below is still the previous result.`)
            : t('搜尋失敗（無法連線），下方仍是上一次的結果。', 'The search failed (could not connect); the list below is still the previous result.')}
        </div>
      )}
    </div>
  );
}

function PendingPRsBanner({ pendingPRs }) {
  if (!pendingPRs.length) return null;
  return (
    <div role="status" aria-live="polite" aria-atomic="true" style={prBannerStyle}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--da-space-2)' }}>
        <span style={icon} aria-hidden="true">{'🔄'}</span>
        <span style={strong}>
          {t(`${pendingPRs.length} 個待審核 PR — 配置變更尚未生效`,
            `${pendingPRs.length} pending PR${pendingPRs.length > 1 ? 's' : ''} — config changes awaiting review`)}
        </span>
      </div>
      <div style={{ display: 'flex', gap: 'var(--da-space-2)', flexWrap: 'wrap' }}>
        {pendingPRs.slice(0, 3).map((pr) => (
          <a key={pr.number} href={pr.web_url} target="_blank" rel="noopener noreferrer" style={prLinkStyle}>
            #{pr.number}
          </a>
        ))}
        {pendingPRs.length > 3 && (
          <span style={{ fontSize: 'var(--da-font-size-xs)', color: 'var(--da-color-muted)' }}>
            +{pendingPRs.length - 3} {t('更多', 'more')}
          </span>
        )}
      </div>
    </div>
  );
}

export { ScopeCallout, SearchStatus, PendingPRsBanner };
