---
title: "Getting Started — role → goal → next steps (data)"
purpose: |
  The whole routing table of the getting-started wizard, as data: the roles,
  each role's goals, and for each goal the one to three next steps it leads
  to. A next step is either a portal tool (`tool:` a key of
  docs/assets/tool-registry.yaml) or a document (`doc:` a repo path whose
  `.en.md` twin also exists). The wizard (../wizard.jsx) only renders this
  table; adding a goal or a step is an edit here, not a new JSX branch.

  tools/portal/tests/wizard.test.tsx holds the table to its shape: every tool
  key is in the registry, every doc path (and its English twin) is on disk,
  every goal has one to three steps, ids are unique.

  The platform goals carry the deployment-shape decision (one cluster or
  several, an existing Prometheus / Alertmanager or none, existing rules to
  import or a fresh start, GitOps): each goal's description says which answer
  leads to it.

  Closure deps: window.__t and window.__PLATFORM_DATA (through rule-packs.js)
  at module-eval time.
---

import { silentByDefaultPacks } from "../../interactive/tools/_common/data/rule-packs.js";

const t = window.__t || ((zh, en) => en);

// Packs whose thresholds have no platform value stay silent until the tenant
// sets one. Named from the generated declared keys, never a hand-written list.
function silentPacksNote() {
  const packs = silentByDefaultPacks().join(t("、", ", "));
  return t(
    `這些 Rule Pack 有平台只宣告、不給值的閾值：${packs}。不設就不會響，也不報錯；想收到提醒，在租戶檔寫 _state_unset_thresholds: "enable"（平台已預設開啟則不必寫；既有部署要先請平台在 state_filters 加 unset_thresholds）。`,
    `These Rule Packs have thresholds the platform declares but gives no value: ${packs}. Unset, their alerts never fire and nothing reports it; for a notice, write _state_unset_thresholds: "enable" in your tenant file (not needed if the platform enables it by default; an existing deployment must first have the platform add unset_thresholds under state_filters).`,
  );
}

const ROLES = [
  {
    id: "tenant",
    icon: "👥",
    label: t("租戶團隊", "Tenant team"),
    desc: t("讓自己團隊的服務在對的頻道收到對的告警，不必寫 PromQL。", "Get the right alerts for your team's services in the right channel, without writing PromQL."),
  },
  {
    id: "platform",
    icon: "⚙️",
    label: t("平台工程師", "Platform engineer"),
    desc: t("部署並維運告警平台本身：Kubernetes、Prometheus、Alertmanager、Helm。", "Deploy and run the alerting platform itself: Kubernetes, Prometheus, Alertmanager, Helm."),
  },
  {
    id: "domain",
    icon: "🗄️",
    label: t("領域專家（DBA 等）", "Domain expert (DBA and the like)"),
    desc: t("定義你負責的資料庫或中介軟體怎樣算「不健康」。", "Define what \"unhealthy\" means for the databases or middleware you own."),
  },
];

const GOALS = {
  tenant: [
    {
      id: "first-config",
      label: t("寫出第一份租戶設定", "Write my first tenant config"),
      desc: t("挑 Rule Pack、設閾值、檢查語法。", "Pick Rule Packs, set thresholds, check the syntax."),
      steps: [
        { id: "read-quickstart", doc: "docs/getting-started/for-tenants.md", label: t("讀租戶快速上手", "Read the tenant quick start"), why: t("租戶檔放哪、三態（自訂／預設／停用）怎麼寫。", "Where the tenant file lives and how the three states (custom / default / disable) are written.") },
        { id: "pick-packs", tool: "rule-pack-selector", label: t("挑選 Rule Pack", "Pick your Rule Packs"), why: t("依你的技術棧選出要啟用的 Rule Pack。", "Choose the Rule Packs that match your stack."), note: silentPacksNote() },
        { id: "check-yaml", tool: "playground", label: t("檢查租戶 YAML", "Check your tenant YAML"), why: t("送 PR 之前，先在瀏覽器裡檢查語法與鍵名。", "Check syntax and key names in the browser before you open a PR.") },
      ],
    },
    {
      id: "routing",
      label: t("決定告警送到哪裡", "Decide where alerts go"),
      desc: t("Slack、Email、Webhook、PagerDuty，以及值班與租戶分流。", "Slack, Email, Webhook, PagerDuty, and splitting on-call from tenant channels."),
      steps: [
        { id: "read-routing", doc: "docs/scenarios/alert-routing-split.md", label: t("讀告警路由分流", "Read about alert routing"), why: t("平台值班與租戶各自收到哪些告警。", "Which alerts the platform on-call gets and which go to the tenant.") },
        { id: "trace-route", tool: "routing-trace", label: t("模擬一條告警的路由", "Trace where an alert is routed"), why: t("給一筆樣本告警，看哪個 receiver 會收到。", "Give a sample alert and see which receiver gets it.") },
        { id: "preview-message", tool: "notification-previewer", label: t("預覽通知內容", "Preview the notification"), why: t("看告警送到頻道時長什麼樣子。", "See what the alert looks like when it reaches the channel.") },
      ],
    },
    {
      id: "maintenance",
      label: t("排維護窗或暫停告警", "Schedule maintenance or silence alerts"),
      desc: t("升級、搬遷期間不想被叫醒。", "Stay quiet during an upgrade or a migration."),
      steps: [
        { id: "read-lifecycle", doc: "docs/scenarios/tenant-lifecycle.md", label: t("讀租戶生命週期", "Read the tenant lifecycle"), why: t("維護模式、靜默與下線各自怎麼設定。", "How maintenance mode, silences and offboarding are set.") },
        { id: "open-manager", tool: "tenant-manager", label: t("在租戶管理設定維護", "Set maintenance in Tenant Manager"), why: t("登入後檢視自己的租戶並設定維護窗。", "After signing in, review your tenants and set a maintenance window.") },
      ],
    },
    {
      id: "see-alerts",
      label: t("看我會收到哪些告警", "See which alerts I will get"),
      desc: t("目前設定下，哪些告警會觸發。", "Which alerts fire with the current config."),
      steps: [
        { id: "preview-alerts", tool: "self-service-portal", label: t("用自助入口預覽告警", "Preview alerts in the self-service portal"), why: t("貼上租戶設定，看哪些告警會觸發。", "Paste your tenant config and see which alerts fire.") },
        { id: "alert-reference", doc: "rule-packs/ALERT-REFERENCE.md", label: t("查告警參考", "Look up the alert reference"), why: t("每條告警的嚴重度、意義與建議動作。", "Each alert's severity, meaning and suggested action.") },
      ],
    },
  ],
  platform: [
    {
      id: "greenfield",
      label: t("從零部署平台", "Deploy the platform from scratch"),
      desc: t("還沒有 Prometheus／Alertmanager，或想要一套新的；單一叢集。", "No Prometheus / Alertmanager yet, or you want a new one; a single cluster."),
      steps: [
        { id: "read-quickstart", doc: "docs/getting-started/for-platform-engineers.md", label: t("讀平台工程師快速上手", "Read the platform engineer quick start"), why: t("Helm 安裝、設定與驗證的完整流程。", "The full Helm install, configure and verify flow.") },
        { id: "deployment-wizard", tool: "deployment-wizard", label: t("產生部署設定", "Generate the deployment config"), why: t("選叢集模式與 Prometheus 整合方式，產出 Helm values。", "Pick the cluster mode and Prometheus integration; get Helm values.") },
        { id: "cicd-wizard", tool: "cicd-setup-wizard", label: t("設定 CI/CD", "Set up CI/CD"), why: t("產出 da-tools init 指令與 workflow YAML。", "Get the da-tools init command and the workflow YAML.") },
      ],
    },
    {
      id: "byo",
      label: t("接上既有的 Prometheus／Alertmanager", "Connect an existing Prometheus / Alertmanager"),
      desc: t("已經在跑 Prometheus（含 Operator、Thanos、Mimir）或 Alertmanager。", "You already run Prometheus (Operator, Thanos or Mimir included) or Alertmanager."),
      steps: [
        { id: "byo-prometheus", doc: "docs/integration/byo-prometheus-integration.md", label: t("讀自帶 Prometheus 整合", "Read the bring-your-own Prometheus guide"), why: t("Rule Pack 怎麼掛進既有的 Prometheus。", "How Rule Packs are mounted into your Prometheus.") },
        { id: "byo-alertmanager", doc: "docs/integration/byo-alertmanager-integration.md", label: t("讀自帶 Alertmanager 整合", "Read the bring-your-own Alertmanager guide"), why: t("產生的路由怎麼併進既有的 Alertmanager。", "How the generated routes join your Alertmanager.") },
        { id: "deployment-wizard", tool: "deployment-wizard", label: t("產生部署設定", "Generate the deployment config"), why: t("選「既有 Prometheus」整合方式，產出 Helm values。", "Choose the existing-Prometheus integration; get Helm values.") },
      ],
    },
    {
      id: "import",
      label: t("匯入既有的告警規則", "Import existing alert rules"),
      desc: t("已有 PrometheusRule 或規則檔要遷進來。", "You have PrometheusRule objects or rule files to bring over."),
      steps: [
        { id: "install-toolkit", doc: "docs/migration-toolkit-installation.md", label: t("安裝遷移工具", "Install the migration toolkit"), why: t("da-tools 的三種交付形態與驗章方式。", "The three ways da-tools ships and how to verify them.") },
        { id: "migration-playbook", doc: "docs/scenarios/incremental-migration-playbook.md", label: t("照漸進遷移手冊做", "Follow the incremental migration playbook"), why: t("解析、逐租戶遷移、影子比對到切換。", "Parse, migrate per tenant, shadow-compare, cut over.") },
        { id: "migration-simulator", tool: "migration-simulator", label: t("先模擬一次遷移", "Simulate a migration first"), why: t("貼一段既有 PromQL，預覽轉成租戶 YAML 的樣子。", "Paste existing PromQL and preview it as tenant YAML.") },
      ],
    },
    {
      id: "federation",
      label: t("跨多個叢集", "Span several clusters"),
      desc: t("兩個以上的叢集，各有自己的 Prometheus，告警集中處理。", "Two or more clusters, each with its own Prometheus, alerts handled centrally."),
      steps: [
        { id: "federation-guide", doc: "docs/integration/federation-integration.md", label: t("讀聯邦整合指南", "Read the federation guide"), why: t("中央 exporter 加邊緣 Prometheus 的架構。", "The central exporter plus edge Prometheus layout.") },
        { id: "federation-scenario", doc: "docs/scenarios/multi-cluster-federation.md", label: t("讀多叢集情境", "Read the multi-cluster scenario"), why: t("指標怎麼從邊緣流到中央、跨叢集怎麼路由。", "How metrics flow edge to centre and how routing crosses clusters.") },
        { id: "capacity", tool: "capacity-planner", label: t("估算容量", "Estimate capacity"), why: t("估算平台需要的資源。", "Estimate the resources the platform needs.") },
      ],
    },
    {
      id: "gitops",
      label: t("用 Git PR 管理設定", "Manage config through Git PRs"),
      desc: t("CI 驗證、ArgoCD／Flux 同步、偵測漂移。", "CI validation, ArgoCD / Flux sync, drift detection."),
      steps: [
        { id: "gitops-guide", doc: "docs/integration/gitops-deployment.md", label: t("讀 GitOps 部署指南", "Read the GitOps deployment guide"), why: t("設定檔怎麼組裝、CI 怎麼檢查。", "How config is assembled and how CI checks it.") },
        { id: "cicd-wizard", tool: "cicd-setup-wizard", label: t("設定 CI/CD", "Set up CI/CD"), why: t("產出 da-tools init 指令與 workflow YAML。", "Get the da-tools init command and the workflow YAML.") },
        { id: "config-diff", tool: "config-diff", label: t("比對設定差異", "Compare config versions"), why: t("並排比對兩版 YAML 設定，送 PR 前看清楚改了什麼。", "Compare two versions of a YAML config side by side before you open a PR.") },
      ],
    },
  ],
  domain: [
    {
      id: "pick-packs",
      label: t("替我的資料庫挑 Rule Pack", "Pick Rule Packs for my database"),
      desc: t("MariaDB、PostgreSQL、Redis、MongoDB 等。", "MariaDB, PostgreSQL, Redis, MongoDB and others."),
      steps: [
        { id: "read-quickstart", doc: "docs/getting-started/for-domain-experts.md", label: t("讀領域專家快速上手", "Read the domain expert quick start"), why: t("Rule Pack 的三層架構與閾值怎麼生效。", "The three-layer Rule Pack design and how thresholds take effect.") },
        { id: "pick-packs", tool: "rule-pack-selector", label: t("挑選 Rule Pack", "Pick your Rule Packs"), why: t("依資料庫與中介軟體選出要啟用的 Rule Pack。", "Choose the Rule Packs for your databases and middleware.") },
        { id: "pack-detail", tool: "rule-pack-detail", label: t("看 Rule Pack 內容", "Look inside a Rule Pack"), why: t("每個 Rule Pack 的規模，並連到告警參考。", "How large each Rule Pack is, linked to the alert reference.") },
      ],
    },
    {
      id: "thresholds",
      label: t("依實際負載訂閾值", "Set thresholds from real load"),
      desc: t("用 p50／p90／p99 推算 warning 與 critical。", "Derive warning and critical from p50 / p90 / p99."),
      steps: [
        { id: "calculator", tool: "threshold-calculator", label: t("計算建議閾值", "Calculate suggested thresholds"), why: t("從觀測到的百分位數推算閾值。", "Derive thresholds from observed percentiles."), note: silentPacksNote() },
        { id: "check-yaml", tool: "playground", label: t("檢查租戶 YAML", "Check your tenant YAML"), why: t("把閾值寫進設定後先檢查語法。", "Check the syntax once the thresholds are in the config.") },
      ],
    },
    {
      id: "custom-rule",
      label: t("寫一條平台沒有的告警", "Write an alert the platform lacks"),
      desc: t("現有 Rule Pack 蓋不到的情況。", "A case no Rule Pack covers."),
      steps: [
        { id: "governance", doc: "docs/custom-rule-governance.md", label: t("讀自訂規則治理", "Read the custom rule governance"), why: t("自訂規則的分層、命名與 CI 檢查。", "Tiers, naming and CI checks for custom rules.") },
        { id: "promql", tool: "promql-tester", label: t("測試 PromQL", "Test the PromQL"), why: t("先確認運算式抓得到你要的序列。", "Make sure the expression selects the series you mean.") },
        { id: "alert-builder", tool: "alert-builder", label: t("組出告警規則", "Build the alert rule"), why: t("逐步填寫，產出 PrometheusRule 片段。", "Fill it in step by step and get a PrometheusRule snippet.") },
      ],
    },
    {
      id: "alert-meaning",
      label: t("查某條告警代表什麼", "Find out what an alert means"),
      desc: t("收到告警，想知道原因與處置。", "An alert fired and you want the cause and the fix."),
      steps: [
        { id: "alert-reference", doc: "rule-packs/ALERT-REFERENCE.md", label: t("查告警參考", "Look up the alert reference"), why: t("每條告警的嚴重度、意義與建議動作。", "Each alert's severity, meaning and suggested action.") },
        { id: "runbook", tool: "runbook-viewer", label: t("開啟處置手冊", "Open the runbook"), why: t("診斷、修復、驗證的處置步驟。", "Diagnose, fix and verify, step by step.") },
      ],
    },
  ],
};

const REPO_BASE = "https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main";
const LOADER = "../assets/jsx-loader.html?component=";

// Where a next step points: a tool opens in the loader (never `<key>.html`,
// which nginx falls back to the Hub); a document opens on GitHub, in the
// reader's language (every doc in the table has an `.en.md` twin).
function stepHref(step, lang) {
  if (step.tool) return LOADER + step.tool;
  const path = lang === "zh" ? step.doc : step.doc.replace(/\.md$/, ".en.md");
  return `${REPO_BASE}/${path}`;
}

function findRole(roleId) {
  return ROLES.find((r) => r.id === roleId) || null;
}

function findGoal(roleId, goalId) {
  return (GOALS[roleId] || []).find((g) => g.id === goalId) || null;
}

export { ROLES, GOALS, stepHref, findRole, findGoal };
