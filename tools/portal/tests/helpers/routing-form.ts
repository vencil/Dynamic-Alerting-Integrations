/**
 * Derives _common/data/routing-form.json — the receiver types and fields the
 * portal's routing form draws — from docs/schemas/tenant-config.schema.json.
 * The bundle cannot read docs/, so tests/routing-form-data.test.ts keeps the
 * committed copy equal to this (`npx vitest run tests/routing-form-data.test.ts -u`
 * writes it). A field shape this does not know throws: a new one is modelled
 * here and drawn by the form, never dropped without a word.
 */
import { RECEIVER_SPECS } from './receiver-required';
import { TENANT_SCHEMA } from './tenant-schema';

const DEFS: Record<string, any> = TENANT_SCHEMA.definitions;
const defName = (ref: string) => ref.replace(/^#\/definitions\//, '');

/** The pattern of a text field, its own or its one $ref's. */
function patternOf(node: any): string | undefined {
  return node.pattern ?? (node.allOf ?? []).map((r: any) => DEFS[defName(r.$ref)].pattern).find(Boolean);
}

function fieldOf(where: string, name: string, node: any) {
  const base = { name, ...(node['x-credential'] ? { credential: true } : {}) };
  const example = node.examples?.[0];
  if (node.anyOf) {
    const [text, ref, ...rest] = node.anyOf;
    if (rest.length || defName(ref?.$ref ?? '') !== 'secretRef') throw new Error(`${where}.${name}: unknown anyOf`);
    const plaintext = node['x-credential-plaintext'];
    return { ...base, kind: 'secret', ...(plaintext ? { plaintext: true, pattern: patternOf(text), example } : {}) };
  }
  if (node.$ref) {
    const to = defName(node.$ref);
    if (to === 'yamlBool') return { ...base, kind: 'bool', default: node.default };
    if (to === 'httpConfigOrNull') return { ...base, kind: 'opaque' };
    throw new Error(`${where}.${name}: unknown $ref ${to}`);
  }
  if (node.type === 'array' && node.items?.type === 'string') return { ...base, kind: 'list', example: example?.[0] };
  if (node.type === 'object' && node.additionalProperties?.type === 'string') return { ...base, kind: 'map' };
  if (node.type === 'string') return { ...base, kind: 'text', pattern: patternOf(node), example };
  throw new Error(`${where}.${name}: a shape the routing form does not draw`);
}

export function deriveRoutingForm() {
  const receivers = Object.fromEntries(DEFS.receiver.oneOf.map(({ $ref }: any) => {
    const def = DEFS[defName($ref)];
    const type = def.properties.type.const;
    return [type, {
      ...RECEIVER_SPECS[type],
      fields: Object.entries(def.properties).filter(([k]) => k !== 'type').map(([k, n]) => fieldOf(type, k, n)),
    }];
  }));
  const secret = DEFS.secretRef.properties.secret.properties;
  return {
    _generated: 'GENERATED from docs/schemas/tenant-config.schema.json by tests/helpers/routing-form.ts — DO NOT EDIT. '
      + 'Run `npx vitest run tests/routing-form-data.test.ts -u` in tools/portal.',
    receivers,
    secretKeyPattern: secret.key.pattern,
    sharedAliasPattern: secret.shared.pattern,
    labelPattern: DEFS.routingRoute.properties.match.propertyNames.pattern,
    routingKeys: Object.keys(DEFS.routing.properties),
    overrideKeys: Object.keys(DEFS.routingOverride.properties),
    routeKeys: Object.keys(DEFS.routingRoute.properties),
  };
}
