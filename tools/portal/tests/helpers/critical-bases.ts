/**
 * The threshold keys that have a critical tier, read from the text of
 * rule-packs/threshold-registry.yaml: `<base>` such that `<base>_critical` is a
 * key of the same pack. That is the rule the registry's reader derives
 * `critical_of` by (scripts/tools/ops/_registry_lib.py derive_critical_of);
 * the file itself does not carry the field, so a test that looked for it
 * would find nothing.
 */
import { load } from 'js-yaml';

export function criticalBases(registryText: string): Set<string> {
  const keys = ((load(registryText) as any) || {}).keys || {};
  const out = new Set<string>();
  for (const [key, entry] of Object.entries<any>(keys)) {
    if (!key.endsWith('_critical')) continue;
    const base = key.slice(0, -'_critical'.length);
    if (keys[base] && keys[base].pack === entry?.pack) out.add(base);
  }
  return out;
}
