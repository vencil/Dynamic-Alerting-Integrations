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
 *   da/no-hardcoded-px           a px length in a JSX `style={...}` object:
 *                                `'14px'` in a value (every px number in it),
 *                                or a bare number on a property React turns
 *                                into px (not opacity / zIndex / flex / ...);
 *                                0, 1 and 2 px (hairlines) and below are allowed
 *   da/no-saturated-text-token   the saturated var(--da-color-error|warning)
 *                                as a foreground text color: the Tailwind
 *                                `text-[color:var(--da-color-error)]` class,
 *                                a `color:` / `text:` / `textColor:` property
 *                                whose value (any ternary or `&&`/`||` branch)
 *                                is that bare token, or a CSS declaration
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

// ---------------------------------------------------------------- (a) hex

/**
 * 3, 4, 6 or 8 hex digits after `#`, not part of `&#…;` and not continued by
 * a word character or `-` (`#dba-alerts`, `#abcdefg`).
 */
export const HEX_RE = /(?<!&)#([0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{4}|[0-9a-fA-F]{3})(?![0-9a-fA-F\w-])/g;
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

/** React does not append px to a number on these (react-dom isUnitlessNumber). */
export const UNITLESS = new Set([
  'animationIterationCount', 'aspectRatio', 'borderImageOutset', 'borderImageSlice',
  'borderImageWidth', 'boxFlex', 'boxFlexGroup', 'boxOrdinalGroup', 'columnCount',
  'columns', 'flex', 'flexGrow', 'flexPositive', 'flexShrink', 'flexNegative',
  'flexOrder', 'gridArea', 'gridRow', 'gridRowEnd', 'gridRowSpan', 'gridRowStart',
  'gridColumn', 'gridColumnEnd', 'gridColumnSpan', 'gridColumnStart', 'fontWeight',
  'lineClamp', 'lineHeight', 'opacity', 'order', 'orphans', 'scale', 'tabSize',
  'widows', 'zIndex', 'zoom', 'fillOpacity', 'floodOpacity', 'stopOpacity',
  'strokeDasharray', 'strokeDashoffset', 'strokeMiterlimit', 'strokeOpacity',
  'strokeWidth',
]);

/** A px length in a CSS value string; the number may carry a sign or decimals. */
export const PX_RE = /(?<![\w.])(\d+(?:\.\d+)?)px(?![\w-])/g;

/** Hairlines and borders: 0, 1, 2 px (and anything thinner) are allowed. */
const PX_ALLOWED_MAX = 2;

/** The objects a `style={...}` expression can evaluate to. */
const styleObjects = (expr) => valueLeaves(expr).filter((n) => n.type === 'ObjectExpression');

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
    return {
      JSXAttribute(attr) {
        if (attr.name.type !== 'JSXIdentifier' || attr.name.name !== 'style') return;
        if (attr.value?.type !== 'JSXExpressionContainer') return;
        for (const obj of styleObjects(attr.value.expression)) {
          for (const p of obj.properties) {
            if (p.type !== 'Property') continue; // `...styles.td` is checked where it is written
            const name = keyName(p);
            if (name !== null) checkValue(name, p.value);
          }
        }
      },
    };
  },
};

// ---------------------------------------------------------------- (c) text token

/** (c1) the Tailwind foreground class with the bare saturated token. */
export const SATURATED_CLASS_RE = /text-\[color:var\(--da-color-(error|warning)\)\]/g;
/**
 * (c2, value side) the bare saturated token; `-text` / `-soft` do not match
 * (the `)` anchors it). A `var(` glued to `color:` is the (c1) class shape,
 * counted there and not again here.
 */
export const SATURATED_TOKEN_RE = /(?<!color:)var\(--da-color-(error|warning)\)/g;
/**
 * (c2, inside a string) a CSS declaration whose value holds the bare token:
 * `color: var(--da-color-error)` in a style string or generated CSS. The
 * value ends at `,` `;` `}` or a line break, so a sibling `background:` on
 * the same line is not taken for the foreground.
 */
export const SATURATED_CSS_RE = /(?<![\w-])(?:color|text|textColor)\s*:\s*[^,;}\n]*?(?<!color:)var\(--da-color-(error|warning)\)/g;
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
    // are reported there, so the string pass does not count them again.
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
        for (const leaf of valueLeaves(prop.value)) {
          for (const [node, text] of leafStrings(leaf)) {
            asValue.add(node);
            for (const m of text.matchAll(SATURATED_TOKEN_RE)) report(node, m[1]);
          }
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
