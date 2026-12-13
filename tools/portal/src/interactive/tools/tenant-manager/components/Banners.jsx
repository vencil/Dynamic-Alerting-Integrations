---
title: "Tenant Manager — Banners"
purpose: |
  The page's notices, each a pure function of its props:
    OfflineDataNotice  the list is not live (offline copy / demo), so
                       nothing can be written (#3306)
    AccessNotice       /api/v1/me answered 403 / 401 / anything but 200;
                       shown only because the server said so
    ScopeCallout       first-visit pointer at the access-scope panel
    SearchErrorNotice  a later search failed; the list is the last result
    PendingPRsBanner   open write-back PRs/MRs (ADR-011)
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
  backgroundColor: 'var(--da-color-warning)', color: 'white',
  fontSize: 'var(--da-font-size-xs)', textDecoration: 'none',
  fontWeight: 'var(--da-font-weight-medium)',
};
const strong = { fontWeight: 'var(--da-font-weight-medium)' };
const icon = { fontSize: 'var(--da-font-size-md)' };

function OfflineDataNotice({ dataSource }) {
  if (!dataSource || dataSource === 'api') return null;
  return (
    <div role="status" data-testid="offline-data-notice" style={pageNotice}>
      {dataSource === 'demo'
        ? t('示範資料：這些租戶不存在，無法寫入。', 'Demo data: these tenants do not exist, and nothing can be written.')
        : t('離線資料：來自 platform-data.json，不是即時狀態，無法寫入。', 'Offline data: from platform-data.json, not live, and nothing can be written.')}
    </div>
  );
}

function accessMessage(authState, authStatus) {
  if (authState === 'forbidden') {
    return t('您已登入，但沒有任何租戶的存取權限——請聯絡平台管理員。',
      'You are signed in, but you do not have access to any tenant. Please contact your platform administrator.');
  }
  if (authState === 'unavailable') {
    return t(`無法確認你的身分（/api/v1/me 回應 HTTP ${authStatus}），寫入功能已停用。請稍後重新整理。`,
      `Your identity could not be checked (/api/v1/me answered HTTP ${authStatus}), so writing is off. Refresh later.`);
  }
  return t('您尚未登入——請重新登入以存取租戶。', 'You are not signed in. Please sign in again to access tenants.');
}

// A signed-in caller with no rule gets 200 with empty permissions (#2520),
// which IdentityStrip reports; this notice is for 403 (a proxy in front
// refused the caller), 401 and any other status. Demo mode ('demo') never
// shows it, and by then canWrite is already false.
function AccessNotice({ authState, authStatus }) {
  if (authState !== 'forbidden' && authState !== 'unauthenticated' && authState !== 'unavailable') return null;
  return (
    <div role="status" aria-live="polite" aria-atomic="true" data-testid="access-forbidden-notice" style={rowNotice}>
      <span style={icon} aria-hidden="true">{'🔒'}</span>
      <span style={strong}>{accessMessage(authState, authStatus)}</span>
    </div>
  );
}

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

function SearchErrorNotice({ searchError }) {
  if (!searchError) return null;
  return (
    <div role="status" data-testid="search-error-notice" style={listNotice}>
      {searchError.status
        ? t(`搜尋失敗（HTTP ${searchError.status}），下方仍是上一次的結果。`, `The search failed (HTTP ${searchError.status}); the list below is still the previous result.`)
        : t('搜尋失敗（無法連線），下方仍是上一次的結果。', 'The search failed (could not connect); the list below is still the previous result.')}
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

export { OfflineDataNotice, AccessNotice, ScopeCallout, SearchErrorNotice, PendingPRsBanner };
