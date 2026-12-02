/**
 * Design-token rules for the portal source (#4404, ADR-013). Each one reads
 * only what the parser says is a string the code holds — string literals
 * (JSX attribute values included, entities decoded), each static chunk of a
 * template literal, JSX text — or, for the property-shaped checks, the
 * object properties themselves. Comments are never visited, so a `/*` or
 * `//` inside a string opens nothing.
 *
 *   da/no-hardcoded-hex          a hex color (#abc, #aabbcc, #rgba, #rrggbbaa)
 *                                in a string; #fff / #000 / #ffffff / #000000
 *                                are allowed, `&#NNNN;` is an entity, not a color
 *   da/no-hardcoded-px           a px length in a style object — a JSX
 *                                `style={...}` (through ternaries, `&&`, call
 *                                arguments and spreads), or a variable named
 *                                `style` / `…Style` — `'14px'` in a value
 *                                (every px number in it), or a bare number on
 *                                a property React turns into px (not opacity /
 *                                zIndex / flex / ...); also an HTML
 *                                `style="…"` inside a string or template;
 *                                0, 1 and 2 px (hairlines) and below are allowed
 *   da/no-saturated-text-token   the saturated var(--da-color-error|warning)
 *                                as a foreground text color: the Tailwind
 *                                `text-[color:var(--da-color-error)]` class,
 *                                a `color:` / `text:` / `textColor:` property
 *                                with that bare token anywhere in its value
 *                                (branches, `${…}`, call arguments), or a CSS declaration
 *                                `color: … var(--da-color-error)` inside a
 *                                string. WCAG 1.4.3: 3.76:1 / 2.15:1 on the
 *                                light page; the -text variants pass AA.
 *
 * Every report is one count in ESLint's bulk suppressions; a deliberate line
 * takes `// eslint-disable-next-line da/<rule> -- <reason>` (the only
 * directive form the config allows), which the suppressions diff check
 * counts and lets through only with a PR-body bypass (ratchet-rules.json).
 */

// ---------------------------------------------------------------- shared

/** Every string the code holds under `node`, as [node, text]. */
const stringVisitors = (check) => ({
  // The cooked value: an escaped `#abcdef` is what reaches the DOM.
  Literal(node) {
    if (typeof node.value === 'string') check(node, node.value);
  },
  // A tagged template with an invalid escape has no cooked value.
  TemplateElement(node) {
    check(node, node.value.cooked ?? node.value.raw);
  },
  JSXText(node) {
    check(node, node.value);
  },
});

/** The property's key as written: `color`, `'color'`; null when computed. */
const keyName = (prop) => {
  if (prop.computed) return null;
  if (prop.key.type === 'Identifier') return prop.key.name;
  if (prop.key.type === 'Literal' && typeof prop.key.value === 'string') return prop.key.value;
  return null;
};

/**
 * The leaves a value can evaluate to through `a ? b : c`, `a && b`,
 * `a || b`, `a ?? b`: a ternary's test is a condition, not a value.
 */
const valueLeaves = (node) => {
  if (!node) return [];
  if (node.type === 'ConditionalExpression') {
    return [...valueLeaves(node.consequent), ...valueLeaves(node.alternate)];
  }
  if (node.type === 'LogicalExpression') {
    return [...valueLeaves(node.left), ...valueLeaves(node.right)];
  }
  return [node];
};

/** The static text chunks of a leaf: a string literal or a template's quasis. */
const leafStrings = (leaf) => {
  if (leaf.type === 'Literal' && typeof leaf.value === 'string') return [[leaf, leaf.value]];
  if (leaf.type === 'TemplateLiteral') {
    return leaf.quasis.map((q) => [q, q.value.cooked ?? q.value.raw]);
  }
  return [];
};

/**
 * Every string chunk anywhere under `node` — string literals and template
 * quasis inside ternaries, `${…}` interpolations, call arguments, nested
 * objects — as [node, text]. `parent` links are not followed.
 */
const subtreeStrings = (node, out = []) => {
  if (!node || typeof node.type !== 'string') return out;
  if (node.type === 'Literal' && typeof node.value === 'string') out.push([node, node.value]);
  else if (node.type === 'TemplateElement') out.push([node, node.value.cooked ?? node.value.raw]);
  for (const [k, v] of Object.entries(node)) {
    if (k === 'parent' || !v || typeof v !== 'object') continue;
    if (Array.isArray(v)) v.forEach((c) => subtreeStrings(c, out));
    else subtreeStrings(v, out);
  }
  return out;
};

// ---------------------------------------------------------------- (a) hex

/**
 * 3, 4, 6 or 8 hex digits after `#`, not part of `&#…;` and not continued by
 * a word character or `-` (`#dba-alerts`, `#abcdefg`).
 */
export const HEX_RE = /(?<!&)#([0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{4}|[0-9a-fA-F]{3})(?![\w-])/g;
export const HEX_ALLOWED = new Set(['#fff', '#000', '#ffffff', '#000000']);

export const noHardcodedHex = {
  meta: {
    type: 'problem',
    docs: { description: 'A hardcoded hex color bypasses the theme; use a --da-color-* token' },
    schema: [],
    messages: {
      hex: "hardcoded hex color '{{hex}}' — use a --da-color-* token (ADR-013)",
    },
  },
  create(context) {
    return stringVisitors((node, text) => {
      for (const m of text.matchAll(HEX_RE)) {
        if (HEX_ALLOWED.has(m[0].toLowerCase())) continue;
        context.report({ node, messageId: 'hex', data: { hex: m[0] } });
      }
    });
  },
};

// ---------------------------------------------------------------- (b) px

/**
 * React does not append px to a number on these (react-dom 18.3.1
 * CSSProperty.js isUnitlessNumber), nor on their vendor-prefixed forms:
 * React adds `Webkit` / `ms` / `Moz` / `O` + the name with its first letter
 * upper-cased (`WebkitLineClamp`, `msFlexGrow`).
 */
const UNITLESS_BASE = [
  'animationIterationCount', 'aspectRatio', 'borderImageOutset', 'borderImageSlice',
  'borderImageWidth', 'boxFlex', 'boxFlexGroup', 'boxOrdinalGroup', 'columnCount',
  'columns', 'flex', 'flexGrow', 'flexPositive', 'flexShrink', 'flexNegative',
  'flexOrder', 'gridArea', 'gridRow', 'gridRowEnd', 'gridRowSpan', 'gridRowStart',
  'gridColumn', 'gridColumnEnd', 'gridColumnSpan', 'gridColumnStart', 'fontWeight',
  'lineClamp', 'lineHeight', 'opacity', 'order', 'orphans', 'scale', 'tabSize',
  'widows', 'zIndex', 'zoom', 'fillOpacity', 'floodOpacity', 'stopOpacity',
  'strokeDasharray', 'strokeDashoffset', 'strokeMiterlimit', 'strokeOpacity',
  'strokeWidth',
];
const VENDOR_PREFIXES = ['Webkit', 'ms', 'Moz', 'O'];
export const UNITLESS = new Set([
  ...UNITLESS_BASE,
  ...UNITLESS_BASE.flatMap((p) => VENDOR_PREFIXES.map((v) => v + p[0].toUpperCase() + p.slice(1))),
]);

/** A px length in a CSS value string; the number may carry a sign or decimals. */
export const PX_RE = /(?<![\w.])(\d+(?:\.\d+)?)px(?![\w-])/g;

/** Hairlines and borders: 0, 1, 2 px (and anything thinner) are allowed. */
const PX_ALLOWED_MAX = 2;

/**
 * The object literals a style expression can produce: through `a ? b : c`,
 * `a && b`, `a || b`, a call's arguments (`merge({ … })`), and spreads inside
 * those objects (`...(open && { padding: 12 })`), at any depth.
 */
const styleObjects = (expr, out = []) => {
  for (const leaf of valueLeaves(expr)) {
    if (leaf.type === 'ObjectExpression') {
      out.push(leaf);
      for (const p of leaf.properties) {
        if (p.type === 'SpreadElement') styleObjects(p.argument, out);
      }
    } else if (leaf.type === 'CallExpression') {
      for (const a of leaf.arguments) styleObjects(a.type === 'SpreadElement' ? a.argument : a, out);
    }
  }
  return out;
};

/** A variable that names a style object: `style`, or ending in `Style`. */
const STYLE_VAR_RE = /^(?:style|\w+Style)$/;

/**
 * An HTML `style="…"` / `style='…'` attribute inside a string or template
 * (generated markup); `${…}` parts of a template read as `\0`. The name
 * must start the attribute (`data-style=` is another attribute), and the
 * value runs to the quote that opened it, so `style="font-family: 'Arial';
 * padding: 12px"` is read whole.
 */
export const HTML_STYLE_RE = /(?<![\w:-])style\s*=\s*(?:"([^"]*)"|'([^']*)')/gi;

export const noHardcodedPx = {
  meta: {
    type: 'problem',
    docs: { description: 'A hardcoded px length in an inline style; use a --da-space-* / --da-font-size-* token' },
    schema: [],
    messages: {
      px: "hardcoded px '{{px}}' in {{prop}} — use a --da-space-* or --da-font-size-* token (ADR-013)",
    },
  },
  create(context) {
    const report = (node, prop, n) => {
      if (n <= PX_ALLOWED_MAX) return;
      context.report({ node, messageId: 'px', data: { px: `${n}px`, prop } });
    };
    const checkValue = (prop, value) => {
      for (const leaf of valueLeaves(value)) {
        // A number React renders as px: `padding: 12`, `margin: -8`.
        const num = leaf.type === 'UnaryExpression' && leaf.operator === '-' ? leaf.argument : leaf;
        if (num.type === 'Literal' && typeof num.value === 'number') {
          if (!UNITLESS.has(prop) && !prop.startsWith('--')) report(leaf, prop, Math.abs(num.value));
          continue;
        }
        for (const [node, text] of leafStrings(leaf)) {
          for (const m of text.matchAll(PX_RE)) report(node, prop, Number(m[1]));
        }
      }
    };
    const checkObjects = (expr) => {
      for (const obj of styleObjects(expr)) {
        for (const p of obj.properties) {
          // `...styles.td` is checked where it is written; `...(c && {…})` is
          // in styleObjects' list already.
          if (p.type !== 'Property') continue;
          const name = keyName(p);
          if (name !== null) checkValue(name, p.value);
        }
      }
    };
    const checkHtml = (node, text) => {
      for (const m of text.matchAll(HTML_STYLE_RE)) {
        for (const decl of (m[1] ?? m[2]).split(';')) {
          const at = decl.indexOf(':');
          if (at < 0) continue;
          const prop = decl.slice(0, at).trim();
          for (const px of decl.slice(at + 1).matchAll(PX_RE)) report(node, prop, Number(px[1]));
        }
      }
    };
    return {
      JSXAttribute(attr) {
        if (attr.name.type !== 'JSXIdentifier' || attr.name.name !== 'style') return;
        if (attr.value?.type !== 'JSXExpressionContainer') return;
        checkObjects(attr.value.expression);
      },
      VariableDeclarator(decl) {
        if (decl.id.type === 'Identifier' && STYLE_VAR_RE.test(decl.id.name)) checkObjects(decl.init);
      },
      Literal(node) {
        if (typeof node.value === 'string') checkHtml(node, node.value);
      },
      TemplateLiteral(node) {
        checkHtml(node, node.quasis.map((q) => q.value.cooked ?? q.value.raw).join('\0'));
      },
    };
  },
};

// ---------------------------------------------------------------- (c) text token

/** (c1) the Tailwind foreground class with the bare saturated token. */
export const SATURATED_CLASS_RE = /text-\[color:var\(--da-color-(error|warning)\)\]/g;
/**
 * (c2, value side) the bare saturated token; `-text` / `-soft` do not match
 * (the `)` anchors it). A `var(` right after `[color:` is the (c1) class
 * shape (`text-[color:var(…)]`), counted there and not again here; any
 * other `color:var(…)`, spaced or not, is a declaration and counts.
 */
export const SATURATED_TOKEN_RE = /(?<!\[color:)var\(--da-color-(error|warning)\)/g;
/**
 * (c2, inside a string) a CSS declaration whose value holds the bare token:
 * `color: var(--da-color-error)` in a style string or generated CSS. The
 * value ends at `,` `;` `}` or a line break, so a sibling `background:` on
 * the same line is not taken for the foreground. `.x{color:var(…)}` with no
 * spaces counts; only the class shape `[color:var(…)]` is left to (c1).
 */
export const SATURATED_CSS_RE = /(?<![\w-])(?:color|text|textColor)\s*:\s*[^,;}\n]*?(?<!\[color:)var\(--da-color-(error|warning)\)/g;
/** Foreground keys; background / border / stroke / fill keep the saturated hue on purpose. */
export const FOREGROUND_KEYS = new Set(['color', 'text', 'textColor']);

export const noSaturatedTextToken = {
  meta: {
    type: 'problem',
    docs: { description: 'The saturated error/warning token fails WCAG AA as text; use the -text variant' },
    schema: [],
    messages: {
      token: 'saturated var(--da-color-{{token}}) used as text color — fails WCAG AA contrast in light theme; use var(--da-color-{{token}}-text)',
    },
  },
  create(context) {
    const report = (node, token) => context.report({ node, messageId: 'token', data: { token } });
    // Strings already read as a foreground property's value: their tokens
    // are reported there (once, even under nested foreground keys), so the
    // string pass does not count them again.
    const asValue = new Set();
    const strings = stringVisitors((node, text) => {
      for (const m of text.matchAll(SATURATED_CLASS_RE)) report(node, m[1]);
      if (asValue.has(node)) return;
      for (const m of text.matchAll(SATURATED_CSS_RE)) report(node, m[1]);
    });
    return {
      ...strings,
      Property(prop) {
        if (!FOREGROUND_KEYS.has(keyName(prop))) return;
        // The whole value: ternary and logical branches, `${…}`
        // interpolations, call arguments (`pick('var(--da-color-error)')`).
        for (const [node, text] of subtreeStrings(prop.value)) {
          if (asValue.has(node)) continue;
          asValue.add(node);
          for (const m of text.matchAll(SATURATED_TOKEN_RE)) report(node, m[1]);
        }
      },
    };
  },
};

export const DESIGN_TOKEN_RULES = {
  'no-hardcoded-hex': noHardcodedHex,
  'no-hardcoded-px': noHardcodedPx,
  'no-saturated-text-token': noSaturatedTextToken,
};
