---
title: "_common — selectable Rule Pack catalog"
purpose: |
  The Rule Packs a user picks from (CI/CD and deployment wizards, the
  Schema Explorer's pack filter), derived from rule-packs.js — which reads
  window.__PLATFORM_DATA and falls back to the generated
  rule-packs-fallback.json, drift-gated against platform-data.json. The two
  wizards used to carry a hand-typed 13-pack list each; a pack added to
  rule-packs/ never reached them.

  Public API:
    SELECTABLE_PACKS   [{ id, label, category, icon }] in pack order: every
                       pack a tenant opts into (the `required` packs are
                       always on and not offered)
    PACK_IDS           every pack id in pack order (required ones included)

  `icon` is presentation only and stays here, not in platform-data: a pack
  with no entry in PACK_ICONS still appears, with the generic icon.
  tests/data-catalogs-drift.test.ts compares both lists with platform-data.json,
  online and offline.
---

import { RULE_PACK_DATA, PACK_ORDER } from './rule-packs.js';

const PACK_ICONS = {
  mariadb: '🐬', postgresql: '🐘', redis: '🔴', mongodb: '🍃', elasticsearch: '🔎',
  oracle: '🏛️', db2: '🔷', clickhouse: '🖱️', kafka: '📨', rabbitmq: '🐰',
  jvm: '☕', nginx: '🌐', blackbox: '📡', kubernetes: '⎈',
};
const GENERIC_ICON = '📦';

const PACK_IDS = PACK_ORDER.filter((id) => RULE_PACK_DATA[id]);

const SELECTABLE_PACKS = PACK_IDS
  .filter((id) => !RULE_PACK_DATA[id].required)
  .map((id) => ({
    id,
    label: RULE_PACK_DATA[id].label,
    category: RULE_PACK_DATA[id].category,
    icon: PACK_ICONS[id] || GENERIC_ICON,
  }));

export { SELECTABLE_PACKS, PACK_IDS };
