---
title: "Operator Setup Wizard — Default catalogs"
purpose: |
  Static data tables for the Operator Setup Wizard: step metadata,
  supported Operator versions, cluster types and rule deployment modes.

  Public API:
    OSW_STEPS                ordered step metadata
    OSW_OPERATOR_VERSIONS    Prometheus Operator version matrix
    OSW_CLUSTER_TYPES        K8s cluster type catalog
    OSW_RULE_MODES           rule deployment mode catalog
    OSW_DEFAULT_NAMESPACE    namespace the wizard starts with (#4970)

  Closure deps: reads window.__t at consumer call time.
---

const t = window.__t || ((zh, en) => en);

// The namespace the CRD step starts with. It is the one definition: the
// wizard's initial state carries it (so Next sees the value the input shows,
// #4970), and the input placeholder, help text and generator fallback read it.
const OSW_DEFAULT_NAMESPACE = 'monitoring';

const OSW_STEPS = [
  { id: 'environment', label: () => t('環境偵測', 'Environment Detection') },
  { id: 'crd-config', label: () => t('CRD 配置', 'CRD Configuration') },
  { id: 'review', label: () => t('產出 & 檢視', 'Review & Generate') },
];


const OSW_OPERATOR_VERSIONS = [
  { id: 'v0.65+', label: 'v0.65+ (Latest)', apiVersion: 'v1beta1', recommended: true },
  { id: 'v0.50-v0.64', label: 'v0.50 to v0.64', apiVersion: 'v1', recommended: false },
  { id: 'older', label: 'Older (v0.49)', apiVersion: 'v1alpha1', recommended: false },
];

const OSW_CLUSTER_TYPES = [
  { id: 'kind', label: 'Kind (Local)', icon: '💻' },
  { id: 'eks', label: 'EKS (AWS)', icon: '🔶' },
  { id: 'gke', label: 'GKE (Google Cloud)', icon: '☁️' },
  { id: 'aks', label: 'AKS (Azure)', icon: '🟦' },
  { id: 'onprem', label: 'On-Premises', icon: '🏢' },
  { id: 'other', label: 'Other', icon: '❓' },
];


const OSW_RULE_MODES = [
  {
    id: 'operator',
    label: () => t('純 Operator', 'Pure Operator'),
    desc: () => t('所有規則透過 PrometheusRule CRD 部署', 'All rules via PrometheusRule CRD'),
    riskLevel: 'low'
  },
  {
    id: 'configmap',
    label: () => t('純 ConfigMap', 'Pure ConfigMap'),
    desc: () => t('所有規則保留在 ConfigMap（無 Operator）', 'All rules in ConfigMap (no Operator)'),
    riskLevel: 'low'
  },
  {
    id: 'dual-stack',
    label: () => t('雙堆棧 (遷移用)', 'Dual-Stack (Migration)'),
    desc: () => t('ConfigMap + PrometheusRule CRD 並行運行，支援漸進遷移', 'Both ConfigMap & PrometheusRule, gradual migration'),
    riskLevel: 'medium'
  },
];

export { OSW_STEPS, OSW_OPERATOR_VERSIONS, OSW_CLUSTER_TYPES, OSW_RULE_MODES, OSW_DEFAULT_NAMESPACE };
