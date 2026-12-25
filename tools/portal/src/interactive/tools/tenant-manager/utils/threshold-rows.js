---
title: "Tenant Manager — a tenant's thresholds as rows"
purpose: |
  Turns tenant-api's answers for one tenant into the rows ThresholdsModal
  shows. The keys, their packs and their platform values come from the
  generated rule-pack data (threshold registry); nothing is listed here.

  thresholdSections({ effective, ownKeys, notServed }) returns one section
  per pack, in pack order: { pack, label, shown, rows }. `shown` says the
  pack applies to the tenant: it declares that exporter
  (`_expected_exporters`), or it writes one of the pack's keys itself, or
  the platform gives every key of the pack a value (the Kubernetes pack),
  so there is nothing to switch on. A tenant that declares no exporter gets
  every pack. Keys no pack knows come last, in a section with pack ''.

  A row's `state`:
    on         a threshold is served
    unset      no value anywhere: the alert never fires
    covered    no value of its own, but its `_critical` or `{label="…"}`
               key has one; `coveredBy` says which: 'critical' (its warning
               alert still never fires) or 'dimension'
    off        switched off with a disable word
    scheduled  a value per time window; with a `reason`, part of it is
               not used
    ignored    written, but threshold-exporter does not use what is
               written; `reason` is its own reason code

  `structured`: the value is not one number, so it cannot be typed here.
  `inherited`: the value shown is the one in effect without the tenant.
  `version`: the version a `{version="…"}` key is for, else ''.
  `noAlert`: a `_critical` key of a registry key the packs ship no critical
  alert for. A key whose base is not in the registry (an old name included)
  gets no such verdict.
  `baseOff`: its base key is off, which switches this one off too.
  On a registry key, `addCritical` { key, reference } when it can still get
  a critical tier, `versions` (the versions it already has a key for) when it
  may be split by version; both from the registry (KEY_TIERS).

  addedRow(base, key) is the row of a key the tenant is about to write.
  addBlockedReason(base, draft, tier) says why it cannot be added now:
    base_off       the base is off, which switches off its other keys too
    base_critical  the base is written `N:critical`: a `_critical` key beside
                   it is a second row of the same series, and /metrics then
                   fails for every tenant (tenant-api refuses the write)
  versionProblem(base, text) is why text cannot be a new version: format,
  reserved, exists; '' when it can.
  draftProblems(rows, drafts) maps each edited key that cannot be saved to
  its reason: number, disable_version (a `disable` on the tenant's own
  version key does not stop the alert, those pods use the base key's
  threshold; on an inherited one it is how to leave that value), same_series.
  criticalNotAbove(rows, drafts) are the critical keys whose number is not
  above their warning's: a hint, not a refusal.

  unprotectedRows(sections) are the shown registry keys with nothing served,
  as the `unset_thresholds` notice counts them
  (pkg/config/unset_thresholds.go): a key switched off is the tenant's
  decision, a served `_critical` or `{label="…"}` key covers its base, and
  such a key is never counted itself.

  Pure functions, no React.
---

import { KEY_TIERS, PACK_ORDER, RULE_PACK_DATA, getPackThresholds } from '../../_common/data/rule-packs.js';
import { isCriticalKey, readThresholdRow, thresholdScalarText } from '../../_common/validation/threshold-value.js';
import { expectedExporterKindsOf } from './expected-exporters.js';

const CRITICAL = '_critical';

/** The registry key a tenant key belongs to: `k_critical` and `k{…}` are k's. */
function baseKeyOf(key) {
  const brace = key.indexOf('{');
  const name = brace < 0 ? key : key.slice(0, brace);
  return isCriticalKey(name) ? name.slice(0, -CRITICAL.length) : name;
}

function tierOf(key) {
  return isCriticalKey(key) ? 'critical' : 'base';
}

/**
 * The version of a key split by version alone; '' for any other key. Quotes are
 * optional, as in the exporter (pkg/config/parse.go parseLabelsStringWithOp).
 */
const VERSION_KEY = /^[^{]+\{\s*version\s*=(?!~)([^,]*)\}$/;
function versionOf(key) {
  const m = VERSION_KEY.exec(key);
  return m ? m[1].trim().replace(/^["']+|["']+$/g, '') : '';
}

// The exporter's rule for a version (pkg/config/resolve.go
// versionLabelPattern and its reserved word); ThresholdsModal.test.tsx reads it
// there.
const VERSION_PATTERN = /^[a-z0-9][a-z0-9._-]*$/;
const RESERVED_VERSION = 'default';

/** Whether text can be sent as the value of *key*: a number or a disable word. */
function isWritableThreshold(key, text) {
  const { kind } = readThresholdRow(text, tierOf(key));
  return kind === 'number' || kind === 'disabled';
}

/** The values of a schedule: its default and its windows'; none for a scalar. */
function partsOf(value) {
  if (typeof value !== 'object' || value === null) return [];
  const windows = Array.isArray(value.overrides) ? value.overrides : [];
  return [value.default, ...windows.map((w) => w && w.value)];
}

// The exporter's reasons that name part of a schedule, the rest of which it
// serves (pkg/config/not_served.go, notServedReasonTable).
const PART_OF_SCHEDULE = ['window_invalid', 'value_unparsed', 'value_unparsed_dropped'];

function stateOf(kind, reason) {
  if (kind === 'absent') return 'unset';
  if (kind === 'disabled') return 'off';
  if (kind === 'structured' && (!reason || PART_OF_SCHEDULE.includes(reason))) return 'scheduled';
  return reason || kind !== 'number' ? 'ignored' : 'on';
}

function rowOf(key, meta, { effective, ownKeys, notServed }) {
  const value = effective[key];
  const reason = notServed[key] ? notServed[key].reason : '';
  const state = stateOf(readThresholdRow(value, tierOf(key)).kind, reason);
  return {
    key,
    base: baseKeyOf(key),
    version: versionOf(key),
    noAlert: false,
    baseOff: false,
    registered: Boolean(meta),
    unit: (meta && meta.unit) || '',
    // The value the product ships, or the registry's reference number when
    // it ships none (`declared`). A deployment may set its own default: only
    // an inherited row shows that one, as its value.
    builtInValue: meta && !meta.declared ? meta.value : null,
    reference: meta && meta.declared ? meta.value : null,
    text: thresholdScalarText(value) || '',
    own: ownKeys.has(key),
    inherited: state === 'on' && !ownKeys.has(key),
    structured: typeof value === 'object' && value !== null,
    // Of a schedule: some part is written `N:critical`; some part is on.
    criticalWindow: partsOf(value).some((v) => readThresholdRow(v).severity === 'critical'),
    onWindow: partsOf(value).some((v) => !['absent', 'disabled'].includes(readThresholdRow(v, tierOf(key)).kind)),
    state,
    reason,
  };
}

function thresholdSections({ effective, ownKeys, notServed = {} }) {
  const ctx = { effective, ownKeys, notServed };
  const kinds = expectedExporterKindsOf(effective._expected_exporters);
  // Every other threshold key in effect, by the registry key it belongs to.
  const extras = new Map();
  const known = new Set(PACK_ORDER.flatMap((pack) => Object.keys(getPackThresholds(pack))));
  for (const key of Object.keys(effective).sort()) {
    if (key.startsWith('_') || known.has(key)) continue;
    if (readThresholdRow(effective[key]).kind === 'unreadable' && thresholdScalarText(effective[key]) === null) continue;
    const base = baseKeyOf(key);
    extras.set(base, [...(extras.get(base) || []), rowOf(key, null, ctx)]);
  }

  const sections = [];
  for (const pack of PACK_ORDER) {
    const metas = getPackThresholds(pack);
    const rows = Object.entries(metas).flatMap(([key, meta]) => {
      const row = rowOf(key, meta, ctx);
      const more = extras.get(key) || [];
      extras.delete(key);
      const served = more.filter((r) => r.state === 'on' || r.state === 'scheduled');
      row.covered = served.length > 0;
      row.coveredBy = served.some((r) => !isCriticalKey(r.key)) ? 'dimension' : 'critical';
      const tiers = KEY_TIERS[key] || {};
      if (tiers.critical && !more.some((r) => r.key === tiers.critical.key)) {
        row.addCritical = { key: tiers.critical.key, reference: tiers.critical.value };
      }
      if ((tiers.dimensions || []).includes('version')) row.versions = more.map((r) => r.version).filter(Boolean);
      if (row.state === 'unset' && row.covered) row.state = 'covered';
      return [row, ...more.map((r) => ({
        ...r, unit: row.unit, noAlert: isCriticalKey(r.key) && !tiers.critical, baseOff: row.state === 'off',
      }))];
    });
    if (!rows.length) continue;
    const allValued = Object.values(metas).every((meta) => !meta.declared);
    sections.push({
      pack,
      label: RULE_PACK_DATA[pack].label,
      shown: !kinds.length || kinds.includes(pack) || allValued || rows.some((r) => r.own),
      rows,
    });
  }
  const unknown = [...extras.values()].flat();
  if (unknown.length) sections.push({ pack: '', label: '', shown: true, rows: unknown });
  return sections;
}

function unprotectedRows(sections) {
  return sections.filter((s) => s.shown).flatMap((s) => s.rows).filter((row) => row.registered && !row.covered && (
    row.state === 'unset'
    // `value_unparsed`: the exporter serves the default behind the value.
    || (row.state === 'ignored' && row.builtInValue === null && row.reason !== 'value_unparsed')));
}

/** The text a key will have once saved: the edit, else what is there. */
function textAfter(row, drafts) {
  return drafts[row.key] === undefined ? row.text : (drafts[row.key] || '');
}

/** Whether a base value sends a critical row, in some part of the day. */
function sendsCritical(row, drafts) {
  if (row.structured && drafts[row.key] === undefined) return row.criticalWindow;
  return readThresholdRow(textAfter(row, drafts)).severity === 'critical';
}

function isOff(row, drafts) {
  return readThresholdRow(textAfter(row, drafts), tierOf(row.key)).kind === 'disabled';
}

function addBlockedReason(row, drafts, tier) {
  if (isOff(row, drafts)) return 'base_off';
  return tier === 'critical' && sendsCritical(row, drafts) ? 'base_critical' : '';
}

function addedRow(base, key) {
  const critical = isCriticalKey(key);
  return {
    key, base: base.key, version: versionOf(key), noAlert: false, baseOff: false, registered: false, unit: base.unit,
    builtInValue: null, reference: critical ? KEY_TIERS[base.key].critical.value : null,
    text: '', own: false, inherited: false, structured: false, state: 'unset', reason: '', added: true,
  };
}

const versionKey = (base, version) => `${base}{version="${version}"}`;

function versionProblem(versions, version) {
  if (version === RESERVED_VERSION) return 'reserved';
  if (!VERSION_PATTERN.test(version)) return 'format';
  return versions.includes(version) ? 'exists' : '';
}

function draftProblems(rows, drafts) {
  const problems = {};
  const byKey = new Map(rows.map((r) => [r.key, r]));
  for (const row of rows) {
    const draft = drafts[row.key];
    if (typeof draft === 'string') {
      if (!isWritableThreshold(row.key, draft)) problems[row.key] = 'number';
      else if (row.version && (row.own || row.added) && isOff(row, drafts)) problems[row.key] = 'disable_version';
    }
    if (!isCriticalKey(row.key) || row.key.includes('{')) continue;
    const base = byKey.get(row.base);
    const sent = row.structured && drafts[row.key] === undefined
      ? row.onWindow : textAfter(row, drafts) !== '' && !isOff(row, drafts);
    if (!base || !sent || !sendsCritical(base, drafts)) continue;
    for (const key of [base.key, row.key]) {
      if (drafts[key] !== undefined && !problems[key]) problems[key] = 'same_series';
    }
  }
  return problems;
}

function criticalNotAbove(rows, drafts) {
  const byKey = new Map(rows.map((r) => [r.key, r]));
  return rows.filter((row) => {
    const base = byKey.get(row.base);
    if (!isCriticalKey(row.key) || row.noAlert || !base || base === row) return false;
    const critical = readThresholdRow(textAfter(row, drafts), 'critical');
    const warning = readThresholdRow(textAfter(base, drafts));
    return critical.kind === 'number' && warning.kind === 'number' && warning.severity !== 'critical'
      && critical.number <= warning.number;
  }).map((row) => row.key);
}

export {
  thresholdSections, unprotectedRows, addedRow, addBlockedReason, versionKey, versionProblem, draftProblems, criticalNotAbove,
};
