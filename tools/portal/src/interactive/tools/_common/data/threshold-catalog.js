---
title: "_common — threshold key catalog"
purpose: |
  Every threshold key a tenant may set, per pack, derived from rule-packs.js
  (the platform's values plus the keys it recognises without one —
  getPackThresholds). For pages that list or teach keys (Schema Explorer)
  instead of typing their own list: the explorer used to teach
  `mariadb_connections_warning`, `node_disk_usage_warning` and a dozen
  more keys no reader reads.

  Public API:
    THRESHOLD_KEYS   [{ key, pack, unit, desc, value, declared }] in pack
                     order; `declared: true` marks a key with no platform
                     value (its `value` is a reference, not a default)

  A `<key>_critical` tier is not listed: platform-data does not say which
  keys have one (rule-packs/threshold-registry.yaml `critical_of` does).
  tests/data-catalogs-drift.test.ts compares the keys with platform-data.json,
  online and offline.
---

import { PACK_ORDER, getPackThresholds } from './rule-packs.js';

const THRESHOLD_KEYS = PACK_ORDER.flatMap((pack) => Object.entries(getPackThresholds(pack))
  .map(([key, meta]) => ({
    key,
    pack,
    unit: meta.unit,
    desc: meta.desc,
    value: meta.value,
    declared: !!meta.declared,
  })));

export { THRESHOLD_KEYS };
