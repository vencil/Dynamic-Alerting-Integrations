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
 *                                are allowed, `&#NNNN;` is an entity, not a color;
 *                                a digits-only `#123` counts only where the text
 *                                is styling (isColorHex), else it is an issue number
 *   da/no-hardcoded-px           a px length in a style object — a JSX
 *                                `style={...}` (through ternaries, `&&`, call
 *                                arguments, spreads and names this file
 *                                declares), a variable named `style` /
 *                                `…Style`, or an entry of a `styles` /
 *                                `…Styles` sheet — `'14px'` in a value
 *                                (every px number in it), `px(14)`, or a bare
 *                                number on a property React turns into px (not
 *                                opacity / zIndex / flex / ...); also an HTML
 *                                `style="…"` or a `{ prop: …; }` CSS block
 *                                inside a string or template;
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
 * holds to eslint-directive-baseline.json (#4887): a new one is reviewed as
 * the directive and its baseline line in the same diff.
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
 * a word character or `-` (`#dba-alerts`, `#abcdefg`). The one definition of
 * a hex color: scripts/tools/dx/scan_component_health.py reads this rule's
 * counts from eslint-suppressions.json instead of matching hex itself (#4476).
 */
export const HEX_RE = /(?<!&)#([0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{4}|[0-9a-fA-F]{3})(?![\w-])/g;
export const HEX_ALLOWED = new Set(['#fff', '#000', '#ffffff', '#000000']);

/**
 * An issue number (`(#3778)`, `PR #944`) has only decimal digits, so a match
 * with a letter a–f is always a color. A digits-only match (`#333`, `#1302`)
 * is a color only where the text is styling (#4476):
 *   - inside a Tailwind arbitrary value or property: `bg-[#333]`,
 *     `border-[color:#444]`, `[background:#333]`;
 *   - the string is the hex alone (`'#333'`), except JSX text (`<p>#304</p>`
 *     is a reference shown to the reader) and the value of a JSX link
 *     attribute (JSX_LINK_NAMES: `href="#303"`, `to="#303"`);
 *   - it sits in a CSS declaration `prop: …` (lowercase property name, same
 *     declaration): `border: 1px solid #333`, `.x{color:#444}` — unless the
 *     hex opens a parenthesis that follows no function name, as in
 *     `tiers: busy 10–30 (#944)`;
 *   - it is an argument of a CSS function: `linear-gradient(#111, #222)`;
 *   - it is an attribute value in markup (`fill="#333"`), not `href` /
 *     `xlink:href` (MARKUP_LINK_NAMES: `href="#303"` is an anchor). A
 *     `data:` URI never takes the JSX attribute's link exemption: its text
 *     is the resource, so `src={`data:…<rect fill="#333"/>`}` is read as
 *     markup;
 *   - the string is (a branch of, an argument or array element in) the
 *     value of a property, JSX attribute or `x.style.y =` assignment whose
 *     name is about color (isColorName: `borderColor`, `background`,
 *     `stopColor`, `boxShadow`; not `backgroundJob`, `fillRate`).
 * Anything else — prose, `desc: '… (#3778)'`, a template of help text — is
 * read as an issue number and not reported.
 */
export const HEX_CSS_DECL_BEFORE_RE = /(?:^|[\s;{"'`])[a-z][a-z-]*\s*:[^;{}\n]*$/;
export const HEX_BARE_PAREN_BEFORE_RE = /(?:^|[^\w-])\(\s*$/;
export const HEX_CSS_FUNC_BEFORE_RE = /[a-z][a-z-]*\([^()]*$/;
/**
 * A Tailwind arbitrary value `bg-[#333]`, `text-[color:#444]` or arbitrary
 * property `[background:#333]` (not a `[#123]` link label).
 */
export const HEX_ARBITRARY_BEFORE_RE = /(?:[\w:]-\[|(?:^|[\s"'`:!])\[[a-z][a-z-]*:)[^\]\s]*$/;
export const HEX_ATTR_BEFORE_RE = /([\w:-]+)\s*=\s*["']?$/;
/**
 * JSX attributes whose `#…` value is a fragment link, not a color. Only a
 * JSX attribute takes it: an object property named `to` or `id`
 * (`{ from: '#111', to: '#222' }`) is not a link.
 */
export const JSX_LINK_NAMES = new Set(['href', 'xlinkHref', 'xlink:href', 'to', 'id', 'action', 'src']);
/** SVG animation elements, whose `to` is the animated value (`<animate to="#333"/>`), not a link. */
export const SVG_ANIMATION_ELEMENTS = new Set(['animate', 'set', 'animateColor', 'animateTransform', 'animateMotion']);
/** Attributes in a markup string whose `#…` value is a fragment link. */
export const MARKUP_LINK_NAMES = new Set(['href', 'xlink:href']);
/**
 * A name about color: ending in color / colour / shadow / gradient
 * (`borderColor`, `stopColor`, `boxShadow`), or a CSS property whose value
 * holds a color (`background`, `border`, `borderTop`, `outline`, `fill`,
 * `stroke`); kebab or camel case. `backgroundJob` and `fillRate` are not.
 */
export const isColorName = (name) => /(?:colou?r|shadow|gradient)$/i.test(name)
  || /^(?:background(?:-?image)?|border(?:-?(?:top|right|bottom|left|block|inline)(?:-?(?:start|end))?)?|outline|fill|stroke)$/i.test(name);

/**
 * The name of the property, JSX attribute or style assignment a string is
 * the value of, through ternary branches, `&&` / `||` / `??`, a template,
 * `{…}`, a call's arguments and an array's elements; null otherwise. An
 * assignment to `x.style.y` names `y`.
 */
const slotName = (node) => {
  let child = node;
  let parent = node.parent;
  while (parent) {
    if (parent.type === 'TemplateLiteral' || parent.type === 'JSXExpressionContainer'
        || parent.type === 'LogicalExpression' || parent.type === 'ArrayExpression'
        || (parent.type === 'CallExpression' && parent.callee !== child)
        || (parent.type === 'ConditionalExpression' && parent.test !== child)) {
      child = parent;
      parent = parent.parent;
      continue;
    }
    if (parent.type === 'Property' && parent.value === child) return { name: keyName(parent), jsx: false };
    if (parent.type === 'JSXAttribute') {
      const n = parent.name;
      const el = parent.parent && parent.parent.name && parent.parent.name.type === 'JSXIdentifier'
        ? parent.parent.name.name : null;
      if (n.type === 'JSXIdentifier') return { name: n.name, jsx: true, el };
      if (n.type === 'JSXNamespacedName') return { name: `${n.namespace.name}:${n.name.name}`, jsx: true, el };
      return null;
    }
    if (parent.type === 'AssignmentExpression' && parent.right === child
        && parent.left.type === 'MemberExpression' && !parent.left.computed
        && parent.left.property.type === 'Identifier') return { name: parent.left.property.name, jsx: false };
    return null;
  }
  return null;
};

/** Whether the hex match at `index` of `text` (held by `node`) is a color. */
export const isColorHex = (node, text, index, hex) => {
  if (/[a-f]/i.test(hex)) return true;
  // Only the current declaration matters: cut at the last `;` `{` `}` or
  // line break (keeping it, the boundary the patterns anchor on), so a long
  // template is not rescanned from its start for every match.
  let cut = -1;
  for (const c of [';', '{', '}', '\n']) cut = Math.max(cut, text.lastIndexOf(c, index - 1));
  const before = text.slice(Math.max(cut, 0), index);
  if (HEX_ARBITRARY_BEFORE_RE.test(before)) return true;
  const slot = slotName(node);
  const name = slot === null ? null : slot.name;
  // A template's later chunks (after `${}`) belong to the URI its first
  // chunk opens, so the whole template is a data URI when quasis[0] is.
  const lead = node.type === 'TemplateElement' && node.parent.type === 'TemplateLiteral'
    ? (node.parent.quasis[0].value.cooked ?? node.parent.quasis[0].value.raw) : text;
  const dataUri = /^\s*data:/i.test(lead);
  const svgAnimTo = name === 'to' && slot.jsx && SVG_ANIMATION_ELEMENTS.has(slot.el);
  if (slot !== null && slot.jsx && !dataUri && !svgAnimTo && JSX_LINK_NAMES.has(name)) return false;
  if (text.trim() === hex && node.type !== 'JSXText') return true;
  if (HEX_CSS_DECL_BEFORE_RE.test(before) && !HEX_BARE_PAREN_BEFORE_RE.test(before)) return true;
  if (HEX_CSS_FUNC_BEFORE_RE.test(before)) return true;
  const attr = HEX_ATTR_BEFORE_RE.exec(before);
  if (attr) return !MARKUP_LINK_NAMES.has(attr[1]);
  return name !== null && isColorName(name);
};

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
        if (!isColorHex(node, text, m.index, m[0])) continue;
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
 * What a name stands for in this file: the initializer of the one `const` /
 * `let` / `var` that declares it and is never assigned again (`style={s}`),
 * or, for `a.b`, the value of property `b` in what `a` stands for
 * (`style={styles.td}`); null when it cannot be known here (a parameter, an
 * import, a reassigned variable, a computed member).
 */
const resolveName = (sourceCode, node, depth = 0) => {
  if (depth > 8) return null;
  if (node.type === 'Identifier') {
    let scope = sourceCode.getScope(node);
    let variable = null;
    while (scope && !variable) {
      variable = scope.set.get(node.name) ?? null;
      scope = scope.upper;
    }
    if (!variable || variable.defs.length !== 1) return null;
    const def = variable.defs[0];
    if (def.type !== 'Variable' || def.node.id.type !== 'Identifier' || !def.node.init) return null;
    if (variable.references.some((r) => r.isWrite() && !r.init)) return null;
    return def.node.init;
  }
  if (node.type === 'MemberExpression' && !node.computed && node.property.type === 'Identifier') {
    const target = resolveName(sourceCode, node.object, depth + 1);
    if (!target) return null;
    for (const leaf of valueLeaves(target)) {
      const obj = leaf.type === 'ObjectExpression' ? leaf : resolveName(sourceCode, leaf, depth + 1);
      if (obj?.type !== 'ObjectExpression') continue;
      const prop = obj.properties.find((p) => p.type === 'Property' && keyName(p) === node.property.name);
      if (prop) return prop.value;
    }
  }
  return null;
};

/**
 * The object literals a style expression can produce: through `a ? b : c`,
 * `a && b`, `a || b`, a call's arguments (`merge({ … })`), spreads inside
 * those objects (`...(open && { padding: 12 })`), and names this file
 * declares (`style={s}`, `...styles.td`, see resolveName), at any depth.
 */
const styleObjects = (sourceCode, expr, out = [], depth = 0) => {
  if (!expr || depth > 8) return out;
  for (const leaf of valueLeaves(expr)) {
    if (leaf.type === 'ObjectExpression') {
      out.push(leaf);
      for (const p of leaf.properties) {
        if (p.type === 'SpreadElement') styleObjects(sourceCode, p.argument, out, depth + 1);
      }
    } else if (leaf.type === 'CallExpression') {
      for (const a of leaf.arguments) {
        styleObjects(sourceCode, a.type === 'SpreadElement' ? a.argument : a, out, depth + 1);
      }
    } else if (leaf.type === 'Identifier' || leaf.type === 'MemberExpression') {
      styleObjects(sourceCode, resolveName(sourceCode, leaf), out, depth + 1);
    }
  }
  return out;
};

/** A variable that names a style object: `style`, or ending in `Style`. */
const STYLE_VAR_RE = /^(?:style|\w+Style)$/;
/**
 * A variable that names a style sheet — an object of style objects:
 * `styles`, or ending in `Styles` (`const styles = { td: { … } }`). Each
 * property's value is a style object; an arrow function's object body
 * counts too (`badge: (c) => ({ … })`).
 */
const STYLESHEET_VAR_RE = /^(?:styles|\w+Styles)$/;

/**
 * A CSS rule block inside a string or template: `{ prop: value; … }`, as in
 * a `<style>` element's text, `style.textContent = \`…\``, or generated CSS.
 * Only lowercase `prop:` declarations count, so a JS or JSON object written
 * into a string (`{"padding": "12px"}`, `{ padding: 12 }` with no px) is
 * not read as CSS.
 */
export const CSS_BLOCK_RE = /\{([^{}]*)\}/g;
const CSS_DECL_RE = /^\s*(-?[a-z][a-z-]*)\s*:([\s\S]*)$/;

/** A call that returns a px length: `px(12)` (the callee is named px). */
const PX_CALLEE = 'px';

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
    const { sourceCode } = context;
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
        // `padding: px(12)`.
        if (leaf.type === 'CallExpression' && leaf.callee.type === 'Identifier'
            && leaf.callee.name === PX_CALLEE) {
          const arg = leaf.arguments[0];
          const n = arg?.type === 'UnaryExpression' && arg.operator === '-' ? arg.argument : arg;
          if (n?.type === 'Literal' && typeof n.value === 'number') report(leaf, prop, Math.abs(n.value));
          continue;
        }
        for (const [node, text] of leafStrings(leaf)) {
          for (const m of text.matchAll(PX_RE)) report(node, prop, Number(m[1]));
        }
      }
    };
    // One object literal is checked once, however many ways reach it (its
    // `…Style` declaration, a `style={s}` that names it, a spread of it).
    const checked = new WeakSet();
    const checkObjects = (expr) => {
      for (const obj of styleObjects(sourceCode, expr)) {
        if (checked.has(obj)) continue;
        checked.add(obj);
        for (const p of obj.properties) {
          // Spreads are in styleObjects' list already (or cannot be known here).
          if (p.type !== 'Property') continue;
          const name = keyName(p);
          if (name !== null) checkValue(name, p.value);
        }
      }
    };
    const checkSheet = (expr) => {
      for (const sheet of styleObjects(sourceCode, expr)) {
        for (const p of sheet.properties) {
          if (p.type !== 'Property') continue;
          for (const leaf of valueLeaves(p.value)) {
            const body = (leaf.type === 'ArrowFunctionExpression' && leaf.expression) ? leaf.body : leaf;
            checkObjects(body);
          }
        }
      }
    };
    const checkDecls = (node, decls) => {
      for (const decl of decls) {
        const m = CSS_DECL_RE.exec(decl);
        if (!m) continue;
        for (const px of m[2].matchAll(PX_RE)) report(node, m[1], Number(px[1]));
      }
    };
    const checkHtml = (node, text) => {
      for (const m of text.matchAll(HTML_STYLE_RE)) checkDecls(node, (m[1] ?? m[2]).split(';'));
      for (const m of text.matchAll(CSS_BLOCK_RE)) checkDecls(node, m[1].split(';'));
    };
    return {
      JSXAttribute(attr) {
        if (attr.name.type !== 'JSXIdentifier' || attr.name.name !== 'style') return;
        if (attr.value?.type !== 'JSXExpressionContainer') return;
        checkObjects(attr.value.expression);
      },
      VariableDeclarator(decl) {
        if (decl.id.type !== 'Identifier') return;
        if (STYLE_VAR_RE.test(decl.id.name)) checkObjects(decl.init);
        else if (STYLESHEET_VAR_RE.test(decl.id.name)) checkSheet(decl.init);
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
/**
 * The saturated tokens a foreground value reaches through a name this file
 * declares (#1075): `const c = 'var(--da-color-error)'; … { color: c }`,
 * `color: SEV.crit.fg`, `color: bad ? c : 'var(--da-color-fg)'`, a chain of
 * such names, or a `${c}` inside a template. Names are followed with
 * resolveName (one never-reassigned declaration, a non-computed member of
 * an object literal); a parameter or an import — a JSX prop handed down
 * from another component — is not followed. Strings written in the value
 * itself are the Property pass's, not this one's.
 */
const indirectSaturated = (sourceCode, node, depth = 0, out = []) => {
  if (!node || depth > 8) return out;
  for (const leaf of valueLeaves(node)) {
    if (leaf.type === 'TemplateLiteral') {
      for (const e of leaf.expressions) indirectSaturated(sourceCode, e, depth + 1, out);
      continue;
    }
    if (leaf.type !== 'Identifier' && leaf.type !== 'MemberExpression') continue;
    const target = resolveName(sourceCode, leaf);
    if (!target) continue;
    for (const t of valueLeaves(target)) {
      if (t.type === 'Identifier' || t.type === 'MemberExpression') {
        indirectSaturated(sourceCode, t, depth + 1, out);
        continue;
      }
      for (const [, text] of leafStrings(t)) {
        for (const m of text.matchAll(SATURATED_TOKEN_RE)) out.push(m[1]);
      }
      if (t.type === 'TemplateLiteral') {
        for (const e of t.expressions) indirectSaturated(sourceCode, e, depth + 1, out);
      }
    }
  }
  return out;
};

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
        for (const token of indirectSaturated(context.sourceCode, prop.value)) report(prop.value, token);
      },
    };
  },
};

export const DESIGN_TOKEN_RULES = {
  'no-hardcoded-hex': noHardcodedHex,
  'no-hardcoded-px': noHardcodedPx,
  'no-saturated-text-token': noSaturatedTextToken,
};
