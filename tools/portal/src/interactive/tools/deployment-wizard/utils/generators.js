---
title: "Deployment Profile Wizard — per-chart Helm values generator"
purpose: |
  Emits one Helm values file PER CHART THIS REPO SHIPS (threshold-exporter;
  plus tenant-api for Tier 2 — the logged-in portal runs inside the tenant-api
  pod, ADR-305 §5, so da-portal is not part of it), each with its own install command,
  and a list of notes for the choices that are NOT Helm values.

  ⛔ Every key emitted here must be one the target chart's templates read.
  deployment-wizard-generators.test.ts resolves each emitted leaf against the
  chart's `.Values.*` references and fails on any key the chart ignores. The
  previous generator emitted an umbrella-chart shape (`thresholdExporter:`,
  `prometheus:`, `alertmanager:`, `platform:` …) that no chart in helm/ has:
  under its own `helm install threshold-exporter -f values.yaml` instruction
  not one of its leaves was read, including three features that are not
  Helm values at all (`configValidation`, `cardinalityGuard`, `tripleState`).
  Those are explained as notes now — see deployGenerateHelmReleases().notes.

  Public API:
    deployGenerateHelmReleases(config)
      → { releases: [{ chart, namespace, file, install, yaml }], notes: [{ id, title, body }] }

  Data deps (DEPLOY_TIERS / DEPLOY_ENVIRONMENTS / DEPLOY_TENANT_SIZES) are
  ESM-imported from ../fixtures/wizard-defaults.js — TRK-230z Wave 2 retired
  the window.__X call-time reads.
---

import { DEPLOY_TIERS as TIERS, DEPLOY_ENVIRONMENTS as ENVIRONMENTS, DEPLOY_TENANT_SIZES as TENANT_SIZES } from '../fixtures/wizard-defaults.js';
// #1245: image refs come from the generated platform data (tag only, never a
// digest — see _common/data/images.js). They used to be literals here and
// rotted to a v2.7.0-era snapshot, one of them to a ref that does not exist.
import { PLATFORM_IMAGES, imageRepository, imageTag } from '../../_common/data/images.js';
// #2947: every install names the exact chart version the values file was
// written against. Without it the customer gets the registry's newest chart.
import { chartVersion } from '../../_common/data/charts.js';

const t = (zh, en) => (window.__t || ((_zh, e) => e))(zh, en);

const CHART_REPO = 'oci://ghcr.io/vencil/charts';

// Per-environment container resources, keyed local / staging / production.
const pick = (environment, local, staging, production) =>
  environment === 'local' ? local : environment === 'staging' ? staging : production;

function header(chart, config) {
  const { tier, environment, tenantSize } = config;
  return `# Helm values for chart: ${chart}
# Profile: ${TIERS.find(x => x.id === tier)?.name} / ${ENVIRONMENTS.find(e => e.id === environment)?.label} / ${TENANT_SIZES.find(s => s.id === tenantSize)?.label}
# Generated: ${new Date().toISOString().split('T')[0]}
# Every key below is read by this chart's templates; anything not listed keeps the chart default.
`;
}

function imageBlock(key) {
  return `image:
  repository: ${imageRepository(key)}
  tag: ${imageTag(key)}
  pullPolicy: IfNotPresent`;
}

function thresholdExporterValues(config, size) {
  const { environment } = config;
  return `${header('threshold-exporter', config)}
replicaCount: ${size?.replicas.exporter || 2}

${imageBlock('thresholdExporter')}

resources:
  requests:
    cpu: ${pick(environment, '50m', '100m', '250m')}
    memory: ${pick(environment, '64Mi', '128Mi', '256Mi')}
  limits:
    cpu: ${pick(environment, '200m', '500m', '1000m')}
    memory: ${pick(environment, '128Mi', '256Mi', '512Mi')}
`;
}

function oauthProviderLines(auth) {
  // oidcIssuerUrl is only read (via `with`) when non-empty; only OIDC needs it.
  return auth === 'oidc'
    ? `  provider: oidc
  oidcIssuerUrl: "https://your-idp.example.com/realms/your-realm"  # replace`
    : `  provider: ${auth || 'github'}`;
}

// #2855: the chart refuses to render without writeBack.mode. local gets the
// acknowledged direct mode (writes stay in the pod — a trial install);
// staging / production get a PR mode on the config repo, the only mode whose
// writes reach threshold-exporter. replicaCount is always 1: tenant-api is a
// single writer and the chart refuses more (ADR-304).
//
// #2903: every environment carries gitRepoUrl. The chart's generator
// container (required) judges each write from git objects, so conf.d must
// be a repository: the chart refuses an emptyDir conf.d without gitRepoUrl.
// The trial install clones the same config repo the PR modes write to.
const GIT_REPO_URL_LINE =
  'gitRepoUrl: "https://github.com/your-org/your-config-repo.git"  # replace (no credentials in the URL)';

function writeBackBlock(environment) {
  if (environment === 'local') {
    return `# Trial install: conf.d is cloned from your config repo; writes are commits
# in this pod's /conf.d only — never pushed, never delivered to
# threshold-exporter, lost on restart. Use a PR mode for real use.
${GIT_REPO_URL_LINE}
writeBack:
  mode: direct
  directAcknowledgeNotDelivered: true`;
  }
  return `# Each write opens a PR on your config repo; after merge your GitOps
# pipeline splits conf.d into the ConfigMaps threshold-exporter mounts.
# For GitLab: mode: pr-gitlab and gitlab.project instead of github.repo.
${GIT_REPO_URL_LINE}
writeBack:
  mode: pr-github
  github:
    repo: "your-org/your-config-repo"  # replace
  token:
    # kubectl -n tenant-api create secret generic tenant-api-vcs --from-literal=token=<token>
    secretName: tenant-api-vcs`;
}

function tenantApiValues(config) {
  const { environment, auth } = config;
  return `${header('tenant-api', config)}
replicaCount: 1

${writeBackBlock(environment)}

${imageBlock('tenantApi')}

oauth2Proxy:
${oauthProviderLines(auth)}
  redirectUrl: "https://tenant-api.example.com/oauth2/callback"  # replace with your host
  cookieSecure: ${environment === 'local' ? 'false' : 'true'}
  createSecret: ${environment === 'production' ? 'false' : 'true'}

resources:
  tenantApi:
    requests:
      cpu: ${pick(environment, '50m', '100m', '250m')}
      memory: ${pick(environment, '64Mi', '128Mi', '256Mi')}
    limits:
      cpu: ${pick(environment, '200m', '500m', '1000m')}
      memory: ${pick(environment, '128Mi', '256Mi', '512Mi')}
`;
}

function release(chart, namespace, yaml, before = [], extraValues = []) {
  const file = `values-${chart}.yaml`;
  const files = [file, ...extraValues].map(f => `-f ${f}`).join(' ');
  return {
    chart,
    namespace,
    file,
    install: [
      ...before,
      `helm upgrade --install ${chart} ${CHART_REPO}/${chart} --version ${chartVersion(chart)} -n ${namespace} --create-namespace ${files}`,
    ].join(' &&\n'), // pasted into a shell: a failed step must not install what an earlier run left
    yaml,
  };
}

// The chart renders no ConfigMap of its own and refuses to install without
// the list of conf.d's shards, which confd-split writes (#806). The same
// steps as components/threshold-exporter/README.md.
const SHARDS = '.build/threshold-config';
function exporterRelease(yaml) {
  const ns = 'monitoring';
  return release('threshold-exporter', ns, yaml, [
    `da-tools guard confd-split --config-dir conf.d --out-dir ${SHARDS} --namespace ${ns} --custom-alert-rules configmap`,
    `kubectl create namespace ${ns} --dry-run=client -o yaml | kubectl apply -f -`,
    `kubectl apply --server-side -n ${ns} -f ${SHARDS}/configmaps.yaml -f ${SHARDS}/custom-alert-rules.yaml`,
  ], [`${SHARDS}/values.yaml`]);
}

function deployNotes(config, size) {
  const { tier, packs } = config;
  const notes = [
    {
      id: 'prometheus-alertmanager',
      title: t('Prometheus / Alertmanager 不是這些 chart 部署的', 'Prometheus / Alertmanager are not deployed by these charts'),
      body: t(
        `請用你既有的 Prometheus 堆疊（例如 kube-prometheus-stack）。此規模建議：Prometheus ×${size?.replicas.prometheus}、保留 ${size?.retention}；Alertmanager ×${size?.replicas.alertmanager}。平台驗證過的版本：${PLATFORM_IMAGES.prometheus}、${PLATFORM_IMAGES.alertmanager}、${PLATFORM_IMAGES.configReloader}。`,
        `Use your existing Prometheus stack (e.g. kube-prometheus-stack). Suggested for this size: Prometheus ×${size?.replicas.prometheus}, retention ${size?.retention}; Alertmanager ×${size?.replicas.alertmanager}. Versions the platform is validated against: ${PLATFORM_IMAGES.prometheus}, ${PLATFORM_IMAGES.alertmanager}, ${PLATFORM_IMAGES.configReloader}.`,
      ),
    },
    {
      id: 'rule-packs',
      title: t('Rule Pack 不是 Helm value', 'Rule Packs are not a Helm value'),
      // The chart installs every pack; one without its exporter does not fire.
      body: [
        t(`用 rule-packs chart 一次裝好全部：helm upgrade --install rule-packs ${CHART_REPO}/rule-packs --version ${chartVersion('rule-packs')} -n monitoring，再照安裝後印出的說明掛進你的 Prometheus。沒有對應 exporter 的 Rule Pack 不會發告警，可以留著。`,
          `Install all of them with the rule-packs chart: helm upgrade --install rule-packs ${CHART_REPO}/rule-packs --version ${chartVersion('rule-packs')} -n monitoring, then mount them in your Prometheus as its notes say. A Rule Pack without its exporter does not fire, so it can stay.`),
        ...(packs.length > 0
          ? [t(`你選的 ${packs.join('、')} 各需要對應的 exporter。`,
            `The ones you picked (${packs.join(', ')}) each need their exporter.`)]
          : []),
      ].join(' '),
    },
    {
      id: 'silent-mode',
      title: t('靜默 / 維護模式是租戶設定，不是 Helm value', 'Silent / maintenance mode is tenant config, not a Helm value'),
      body: t(
        '三態模式逐租戶設定：在 conf.d 的租戶檔寫 `_silent_mode`（接受的寫法見 Schema Explorer）或 `_state_maintenance: enable`。chart 沒有平台層級的「預設模式」開關。',
        'The three-state mode is per tenant: set `_silent_mode` (accepted forms: see Schema Explorer) or `_state_maintenance: enable` in the tenant\'s conf.d file. The chart has no platform-wide "default mode" switch.',
      ),
    },
    {
      id: 'cardinality',
      title: t('每租戶指標上限（選填）', 'Per-tenant metric cap (optional)'),
      body: t(
        '預設為內建的 500；要調整請在 conf.d 根目錄 _defaults.yaml 的最上層寫 `max_metrics_per_tenant`（只讀這裡，租戶無法自行調高）。超限時 `da_tenant_metrics_over_limit` 會 > 0。',
        'Defaults to the built-in 500; to change it, write `max_metrics_per_tenant` at the top level of the root _defaults.yaml in conf.d (it is read only there, so a tenant cannot raise its own cap). When a tenant exceeds it, `da_tenant_metrics_over_limit` goes above 0.',
      ),
    },
    {
      id: 'hot-reload',
      title: t('SHA-256 熱重載不需設定', 'SHA-256 hot-reload needs no configuration'),
      body: t(
        'exporter 內建以 SHA-256 偵測設定變更；檢查間隔是 `exporter.reloadInterval`（預設 30s）。沒有要填的 sha256 值。',
        'The exporter detects config changes by SHA-256 on its own; the check interval is `exporter.reloadInterval` (default 30s). There is no sha256 value to fill in.',
      ),
    },
  ];
  if (tier === 'tier2') {
    notes.push({
      id: 'tier2-extra',
      title: t('Tier 2：這些仍需你自己補', 'Tier 2: what you still need to add yourself'),
      body: t(
        `對外入口：在 tenant-api 的 values 設 \`ingress.enabled: true\`、\`ingress.className\` 與 \`ingress.hosts\`（後端固定走 oauth2-proxy；需要登入的 portal 也在同一個 pod 裡，由它分流）。tenant-api 的 \`gitRepoUrl\`、\`writeBack.github.repo\` 要換成你的設定 repo，並先建好 token Secret（staging／production 用 PR 模式；local 是不會送到 exporter 的試用模式），見 chart 的 values.yaml。oauth2-proxy image 由 chart 以 tag + digest 釘住，請勿覆寫（#1302）。`,
        `External access: set \`ingress.enabled: true\`, \`ingress.className\` and \`ingress.hosts\` in the tenant-api values (its backend is always oauth2-proxy, which also serves the logged-in portal from the same pod). For tenant-api, replace \`gitRepoUrl\` and \`writeBack.github.repo\` with your config repo and create the token Secret first (staging / production use a PR mode; local is a trial mode whose writes never reach the exporter); see the chart's values.yaml. The oauth2-proxy image is pinned by the chart by tag + digest — do not override it (#1302).`,
      ),
    });
  }
  return notes;
}

function deployGenerateHelmReleases(config) {
  const size = TENANT_SIZES.find(s => s.id === config.tenantSize);
  const releases = [exporterRelease(thresholdExporterValues(config, size))];
  if (config.tier === 'tier2') {
    // tenant-api lives in its own namespace (#1004) and carries the portal
    // container behind its oauth2-proxy (ADR-305 §5).
    releases.push(release('tenant-api', 'tenant-api', tenantApiValues(config)));
  }
  return { releases, notes: deployNotes(config, size) };
}

export { deployGenerateHelmReleases };
