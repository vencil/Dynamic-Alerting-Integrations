/**
 * What the page can do with the data it shows, for the ToolShell banner
 * (useReportCapability): one of live / readonly / offline / demo, with the
 * reasons the banner folds under "Details". Pure function, no React.
 *
 *   demo      no tenant-api answered: built-in demo tenants (#3306)
 *   offline   the list is platform-data.json's copy, not live (#3306)
 *   readonly  live list, but /api/v1/me did not give a caller who may write
 *             (403 / 401 / another status, or no write in any permission)
 *   live      live list, and the caller may write
 * Before both the list and /me have answered there is nothing to say (null).
 */

const t = (zh, en) => (window.__t || ((_z, e) => e))(zh, en);

// /me answered 403 / 401 / another status (useAuth's authState). A signed-in
// caller no rule matches gets 200 with empty permissions (#2520):
// IdentityStrip reports that one.
function accessReason(authState, authStatus) {
  if (authState === 'forbidden') {
    return t('您已登入，但沒有任何租戶的存取權限——請聯絡平台管理員。',
      'You are signed in, but you do not have access to any tenant. Please contact your platform administrator.');
  }
  if (authState === 'unauthenticated') {
    return t('您尚未登入——請重新登入以存取租戶。', 'You are not signed in. Please sign in again to access tenants.');
  }
  if (authState === 'unavailable') {
    return t(`無法確認你的身分（/api/v1/me 回應 HTTP ${authStatus}），寫入功能已停用。請稍後重新整理。`,
      `Your identity could not be checked (/api/v1/me answered HTTP ${authStatus}), so writing is off. Refresh later.`);
  }
  return null;
}

function capabilityOf({ dataSource, authState, authStatus, canWrite }) {
  if (!dataSource || authState === 'unknown') return null;
  const access = accessReason(authState, authStatus);
  if (dataSource === 'demo') {
    const reasons = [t('連不上 tenant-api，也沒有離線資料：畫面上是內建的示範租戶，它們不存在。',
      'Neither tenant-api nor an offline copy answered: these are built-in demo tenants, and they do not exist.')];
    if (access) reasons.push(access);
    return { mode: 'demo', reasons };
  }
  if (dataSource !== 'api') {
    const reasons = [t('租戶清單來自 platform-data.json（建置時的快照），不是 tenant-api 的即時狀態。',
      'The tenant list is platform-data.json (a snapshot taken at build time), not tenant-api\'s live state.')];
    if (access) reasons.push(access);
    return { mode: 'offline', reasons };
  }
  if (access) return { mode: 'readonly', reasons: [access] };
  if (!canWrite) {
    return { mode: 'readonly', reasons: [t('你的身分在任何租戶都沒有寫入（write／admin）權限。',
      'Your identity has no write (write / admin) permission on any tenant.')] };
  }
  return { mode: 'live', reasons: [] };
}

export { capabilityOf };
