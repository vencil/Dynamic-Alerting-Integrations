---
title: "Operator Setup Wizard — command + config generators"
purpose: |
  Pure functions that build the artifacts the wizard ships back to
  the user: `da-tools operator-generate` command line, the optional
  `migrate-to-operator --dry-run` migration command, and the Alertmanager
  routing commands (generate-routes → Secret → configSecret; #3572 — routing
  is no AlertmanagerConfig CRD).

  Pre-PR-portal-4 these were inline at the top of
  operator-setup-wizard.jsx. Splitting them out drops 75 LOC from the orchestrator
  and lets the StepReview component (also extracted in PR-portal-4)
  pull from the same canonical implementation.

  Public API:
    generateOperatorCommand(config)        build da-tools CLI
    generateMigrationCommand(config)       null unless dual-stack
    generateRoutingCommands(config)        generate-routes + Secret + configSecret

  Closure deps: fixtures/wizard-defaults.js (OSW_DEFAULT_NAMESPACE), which
  reads window.__t at module load. Otherwise pure functions; receive config as arg.
---

import { OSW_DEFAULT_NAMESPACE } from '../fixtures/wizard-defaults.js';

// The wizard's state always carries a namespace (#4970), but these are
// exported pure functions and a caller may pass a config without one; fall
// back to the same default the wizard starts with, not a second literal.
const namespaceOf = (config) => config.namespace || OSW_DEFAULT_NAMESPACE;

// #3572: operator-generate emits PrometheusRule + ServiceMonitor only. Its
// AlertmanagerConfig output and the flags that fed it (--config-dir,
// --api-version, --receiver-template, --secret-name, --secret-key,
// --components alertmanager) are refused (rc 2), so none of them is emitted
// here. Every flag below is one the tool's parser has.
function generateOperatorCommand(config) {
  return [
    'da-tools operator-generate',
    '--rule-packs-dir rule-packs',
    `--namespace=${namespaceOf(config)}`,
    '--output-dir operator-crds/',
  ].join(' \\\n  ');
}

function generateMigrationCommand(config) {
  if (config.ruleMode !== 'dual-stack') return null;

  return [
    'da-tools migrate-to-operator',
    '--source-dir configmaps/',
    `--namespace=${namespaceOf(config)}`,
    '--dry-run',
  ].join(' \\\n  ');
}

// The Secret name the routing commands use for the rendered alertmanager.yaml.
const ROUTING_SECRET = 'alertmanager-dynamic-alerting';

// #3572: Alertmanager routing is not AlertmanagerConfig CRDs — the Prometheus
// Operator puts their routes first with `continue: true` and a namespace
// matcher, so the platform routes (Watchdog, custom isolation, synthetic
// probe, sentinel) could never come first. generate-routes renders
// alertmanager.yaml (base config + conf.d) and the Alertmanager reads it as
// its configSecret.
function generateRoutingCommands(config) {
  const ns = namespaceOf(config);
  return `da-tools generate-routes --config-dir conf.d --output-alertmanager \\
  --base-config <your alertmanager.yaml> -o alertmanager.yaml

kubectl create secret generic ${ROUTING_SECRET} -n ${ns} \\
  --from-file=alertmanager.yaml --dry-run=client -o yaml | kubectl apply -f -

# then set the Alertmanager's configSecret to ${ROUTING_SECRET}
# (kube-prometheus-stack: alertmanager.alertmanagerSpec.configSecret)
`;
}

export { generateOperatorCommand, generateMigrationCommand, generateRoutingCommands, ROUTING_SECRET };
