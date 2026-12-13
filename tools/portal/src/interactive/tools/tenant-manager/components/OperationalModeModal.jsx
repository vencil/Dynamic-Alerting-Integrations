---
title: "Tenant Manager — OperationalModeModal"
purpose: |
  The batch "maintenance / silent mode" dialog: YAML fragments for the
  selected tenants, to start the mode (with an expiry) or to end it early.
  tenant-api has no endpoint that sets either mode, so this page writes
  nothing: it hands out the fragment and says where to paste it, when it
  takes effect and when it ends by itself.

  #2068: a selected tenant whose config file is unusable gets no fragment
  (a pasted block would not take effect); it is listed instead.

  Loaded on first open (tenant-manager.jsx lazy-imports it).

  Props: kind 'maintenance' | 'silent'; tenants — the selected
  [{ name, configError }]; onClose(); now (tests).
---

import { useMemo, useState } from 'react';
import { styles } from '../styles.js';
import { useModalFocusTrap } from '../../_common/hooks/useModalFocusTrap.js';
import { useCopyToClipboard } from '../../_common/hooks/useCopyToClipboard.js';
import {
  generateMaintenanceYaml, generateSilentModeYaml,
  generateMaintenanceOffYaml, generateSilentModeOffYaml,
  silentModeExpires,
} from '../utils/yaml-generators.js';
import { configErrorReason } from './TenantCard.jsx';

const t = window.__t || ((zh, en) => en);

const GENERATORS = {
  maintenance: { start: generateMaintenanceYaml, end: generateMaintenanceOffYaml, key: '_state_maintenance' },
  silent: { start: generateSilentModeYaml, end: generateSilentModeOffYaml, key: '_silent_mode' },
};

const segment = { display: 'flex', gap: 'var(--da-space-2)', flexWrap: 'wrap', marginBottom: 'var(--da-space-3)' };
const noteStyle = { fontSize: 'var(--da-font-size-sm-md)', marginBottom: 'var(--da-space-3)' };

function OperationalModeModal({ kind, tenants, onClose, now }) {
  const [action, setAction] = useState('start');
  const { copy } = useCopyToClipboard();
  const modalRef = useModalFocusTrap(true, onClose);
  const gen = GENERATORS[kind] || GENERATORS.maintenance;
  const at = useMemo(() => now || new Date(), [now]);

  const usable = tenants.filter((x) => !x.configError).map((x) => x.name);
  const excluded = tenants.filter((x) => x.configError);
  const yaml = action === 'start' ? gen.start(usable, at) : gen.end(usable);
  const expires = silentModeExpires(at);
  const isMaintenance = kind === 'maintenance';

  return (
    <div
      style={styles.modal}
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-labelledby="modal-title"
    >
      <div ref={modalRef} style={styles.modalContent} onClick={(e) => e.stopPropagation()} tabIndex={-1}>
        <div id="modal-title" style={styles.modalTitle}>
          {isMaintenance
            ? t('生成維護模式 YAML', 'Generate Maintenance YAML')
            : t('生成靜默模式 YAML', 'Generate Silent Mode YAML')}
        </div>

        <div role="group" aria-label={t('要做什麼', 'What to do')} style={segment}>
          {[
            ['start', isMaintenance ? t('開始維護', 'Start maintenance') : t('開始靜默', 'Start silent mode')],
            ['end', isMaintenance ? t('提前解除維護', 'End maintenance early') : t('提前解除靜默', 'End silent mode early')],
          ].map(([value, label]) => (
            <button
              key={value}
              type="button"
              aria-pressed={action === value}
              data-testid={`mode-action-${value}`}
              onClick={() => setAction(value)}
              style={{ ...styles.button, ...styles.buttonSmall, ...(action === value ? {} : styles.buttonSecondary) }}
            >
              {label}
            </button>
          ))}
        </div>

        <p data-testid="paste-note" style={noteStyle}>
          {/* #2068: every selected row was degraded → no fragment at all. */}
          {!yaml ? t('沒有可產生片段的租戶', 'No tenants to generate a fragment for')
            : t(`每段以 # <id> 標示租戶；選了多個租戶時，請把每段分別貼到各自租戶既有檔案的 tenants.<id>: 之下。若該租戶已有 ${gen.key}，請取代原有區塊，不要再新增一個（重複的鍵會讓檔案無法解析）。`,
              `Each block is headed by # <id>. With several tenants selected, paste each block under tenants.<id>: in that tenant's own existing file. If the tenant already has ${gen.key}, replace that block instead of adding a second one (a duplicate key makes the file fail to parse).`)}
        </p>

        {yaml && (
          <p data-testid="expiry-note" style={noteStyle}>
            {action === 'start'
              ? t(`片段的 expires 是 ${expires}（UTC，約 24 小時後）；到期後自動恢復，不必再貼解除片段。要改時間就改 expires。照部署流程送上叢集後，exporter 下一次重新載入（預設每 30 秒）才生效。`,
                `The fragment expires at ${expires} (UTC, about 24 hours from now) and ends by itself then: no second fragment is needed. Change expires for another end time. It takes effect at the exporter's next reload (every 30 seconds by default) once your deployment flow has applied it.`)
              : t(`以這段取代租戶檔裡既有的 ${gen.key} 區塊（或直接刪掉那個區塊）。照部署流程送上叢集後，exporter 下一次重新載入（預設每 30 秒）告警就恢復。`,
                `Replace the tenant's existing ${gen.key} block with this one (or delete that block). Alerts resume at the exporter's next reload (every 30 seconds by default) once your deployment flow has applied it.`)}
          </p>
        )}

        {excluded.length > 0 && (
          <div data-testid="modal-excluded" role="note" style={styles.configErrorBox}>
            <div>
              {t('以下租戶的設定檔無法使用，已排除（片段貼上也不會生效）：',
                'These tenants were left out because their config file is unusable (a pasted block would not take effect):')}
            </div>
            <ul style={{ margin: 0, paddingLeft: 'var(--da-space-5)' }}>
              {excluded.map(({ name, configError }) => (
                <li key={name}>
                  <code>{name}</code>: {configErrorReason(configError)} (<code>{configError}</code>)
                </li>
              ))}
            </ul>
          </div>
        )}
        <div style={styles.codeBlock} data-testid="mode-yaml">{yaml}</div>
        <div style={styles.buttonGroup2}>
          {/* Fragments, not a file (#1988, #2033): copy only. */}
          <button onClick={() => copy(yaml)} disabled={!yaml}
            style={{ ...styles.button, ...(!yaml ? styles.buttonDisabled : {}) }}>
            {t('複製到剪貼板', 'Copy')}
          </button>
          <button onClick={onClose} style={{ ...styles.button, ...styles.buttonSecondary }}>
            {t('關閉', 'Close')}
          </button>
        </div>
      </div>
    </div>
  );
}

export { OperationalModeModal };
