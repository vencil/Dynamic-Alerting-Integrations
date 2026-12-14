---
title: "Getting Started — the wizard's roles (from the tool registry)"
purpose: |
  The wizard's first step, the roles, is the `roles:` of
  docs/assets/tool-registry.yaml, the same entries the Hub's first screen
  shows (#4839): one list, so the two pages cannot describe a role
  differently. The build serves them as the virtual module
  `virtual:registry-roles` (tools/portal/registry-entries.mjs, ROLES_MODULE);
  vitest.config.ts serves the same module text to the tests.

  Each role's goals are in ./journeys.js, keyed by the role id;
  tools/portal/tests/wizard.test.tsx holds the two to the same set of ids.

  Closure deps: window.__t at module-eval time.
---

import REGISTRY_ROLES from "virtual:registry-roles";

const t = window.__t || ((zh, en) => en);

const ROLES = REGISTRY_ROLES.map((r) => ({
  id: r.role,
  icon: r.icon,
  label: t(r.title.zh, r.title.en),
  desc: t(r.desc.zh, r.desc.en),
}));

function findRole(roleId) {
  return ROLES.find((r) => r.id === roleId) || null;
}

export { ROLES, findRole };
