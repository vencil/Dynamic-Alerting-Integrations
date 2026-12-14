---
title: "Getting Started — the roles (from the tool registry)"
purpose: |
  The wizard's first question, "what is your role?", offers the roles of
  docs/assets/tool-registry.yaml `roles:` — the same roles, wording and
  order as the Hub's role entries. They are not written here: the build
  defines them (tools/portal/registry-entries.mjs registryDefines, used by
  build.mjs and vitest.config.ts), so the registry is the only place a role
  is defined or worded (#4839). ./journeys.js holds each role's goals, keyed
  by the role id; tools/portal/tests/wizard.test.tsx checks the two agree.

  Public API:
    ROLES            [{id, icon, label, desc}] in registry order, label and
                     desc in the page's language
    findRole(id)     the role with that id, or null

  Closure deps: window.__t at module-eval time; __DA_REGISTRY_ROLES__, a
  build-time constant (the roles as a JSON string).
---

const t = window.__t || ((zh, en) => en);

// The registry's roles: as the build defines them, a JSON string (no role
// at all is "[]").
const REGISTRY_ROLES = JSON.parse(__DA_REGISTRY_ROLES__);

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
