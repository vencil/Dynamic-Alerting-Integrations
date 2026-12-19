---
title: "Operator Setup Wizard — initial config + step checks"
purpose: |
  The config a fresh (or reset) wizard starts from, and what Next asks
  before leaving each step. Kept together because the check reads what the
  initial config carries: the default namespace is in the initial state
  rather than only in the input's display, so the value Next checks is the
  value the user sees (#4970).

  Public API:
    initialConfig()                 a new initial config object
    canLeaveStep(stepId, config)    may Next leave this step?

  Closure deps: fixtures/wizard-defaults.js (OSW_DEFAULT_NAMESPACE), which
  reads window.__t at module load. Otherwise pure functions.
---

import { OSW_DEFAULT_NAMESPACE } from '../fixtures/wizard-defaults.js';

function initialConfig() {
  return { namespace: OSW_DEFAULT_NAMESPACE };
}

function canLeaveStep(stepId, config) {
  if (stepId === 'environment') {
    return !!(config.kubePromInstalled && config.operatorVersion && config.clusterType);
  }
  if (stepId === 'crd-config') return !!(config.namespace && config.ruleMode);
  return true;
}

export { initialConfig, canLeaveStep };
