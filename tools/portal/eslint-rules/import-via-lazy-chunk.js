/**
 * portal/import-via-lazy-chunk (#4868 P5): `import()` only as
 *
 *   lazyChunk(() => import('./X.jsx'), 'X')
 *
 * where `lazyChunk` is bound, by ESLint's own scope analysis, to a value
 * import of the export `lazyChunk` from the helper file (the `helper` option,
 * an absolute path). A chunk a deploy renamed then renders the helper's
 * reload prompt instead of throwing into the tool's ErrorBoundary.
 *
 * Why scope analysis and not a syntax selector: a selector sees names, and a
 * name can be a local function, a parameter, a global, a type-only import or
 * an import from another file whose path merely ends the same way. Here the
 * callee must resolve to one binding, an ImportBinding, whose source resolves
 * to the helper's path; anything else is a report. The helper file itself may
 * not call import() at all.
 */
import { realpathSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';

const MESSAGE = 'Load code on demand with lazyChunk(() => import(...), \'Name\') imported from '
  + '_common/components/lazy-chunk.jsx, not import(): a chunk a deploy renamed must show the reload prompt (#4868).';

/**
 * *file* with its directory's symlinks resolved, so it compares with the
 * helper path (which comes from import.meta.url, a real path). A directory
 * that does not exist (a virtual path given to lintText) stays as given.
 */
function real(file) {
  const abs = resolve(file);
  try {
    return join(realpathSync(dirname(abs)), abs.slice(dirname(abs).length + 1));
  } catch {
    return abs;
  }
}

function importedName(spec) {
  const n = spec.imported;
  return n.type === 'Identifier' ? n.name : n.value;
}

/** The variable *name* resolves to from *scope*, or null (a global). */
function lookup(scope, name) {
  for (let s = scope; s; s = s.upper) {
    const v = s.set.get(name);
    if (v) return v;
  }
  return null;
}

function boundToHelper(callee, context, helper) {
  if (callee.type !== 'Identifier') return false;
  const v = lookup(context.sourceCode.getScope(callee), callee.name);
  if (!v || v.defs.length !== 1) return false;
  const def = v.defs[0];
  if (def.type !== 'ImportBinding' || def.node.type !== 'ImportSpecifier') return false;
  if (def.parent.importKind === 'type' || def.node.importKind === 'type') return false;
  if (importedName(def.node) !== 'lazyChunk') return false;
  const source = def.parent.source.value;
  if (!source.startsWith('.')) return false;
  return resolve(dirname(real(context.physicalFilename)), source) === helper;
}

export const importViaLazyChunk = {
  meta: {
    type: 'problem',
    docs: { description: 'import() only through the lazyChunk helper' },
    schema: [{ type: 'object', properties: { helper: { type: 'string' } }, required: ['helper'], additionalProperties: false }],
    messages: { bare: MESSAGE },
  },
  create(context) {
    const helper = context.options[0].helper;
    const inHelper = real(context.physicalFilename) === helper;
    return {
      ImportExpression(node) {
        const arrow = node.parent;
        const call = arrow && arrow.parent;
        const ok = !inHelper
          // import()'s parent is an arrow only when it is the arrow's whole body
          && arrow.type === 'ArrowFunctionExpression'
          && call && call.type === 'CallExpression' && !call.optional
          // a string second argument leaves the arrow first
          && call.arguments.length === 2
          && call.arguments[1].type === 'Literal' && typeof call.arguments[1].value === 'string'
          && boundToHelper(call.callee, context, helper);
        if (!ok) context.report({ node, messageId: 'bare' });
      },
    };
  },
};
