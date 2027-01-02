---
title: "Notification Previewer — template engine"
purpose: |
  Pure template processing + export serialization for the notification
  previewer: brace-balance validation, {{ .Var }} extraction, Go-template-style
  preview rendering against sample alert data, and YAML / JSON export.

  Pre-PR-portal-17 these were inline in notification-previewer.jsx (901 LOC)
  with 0% coverage. generateYAML/generateJSON were de-coupled from the
  RECEIVER_TYPES UI-metadata global: they now take receiverLabel as an arg
  (the orchestrator passes RECEIVER_TYPES[type].label), so the engine carries
  no UI config. generateJSON still stamps generated_at via Date (non-pure by
  design); tests assert structure, not the timestamp.

  Public API:
    validateTemplate(template)             -> [{ line, msg }]
    extractVariables(template)             -> string[] of {{ .Var }}, as written
    renderTemplatePreview(template, data)  -> rendered string
    generateYAML(receiverType, template, receiverLabel)  -> string
    generateJSON(receiverType, template, receiverLabel)  -> string

  Closure deps: window.__t for bilingual messages (falls back to English).
---

// i18n fallback (moved with the cluster from notification-previewer.jsx).
const t = window.__t || ((zh, en) => en);

/* ── Template variable validator ── */
function validateTemplate(template) {
  let openCount = 0;
  let errors = [];

  let match;
  const regex = /\{\{|\}\}/g;
  while ((match = regex.exec(template)) !== null) {
    if (match[0] === '{{') openCount++;
    else openCount--;

    if (openCount < 0) {
      errors.push({
        line: template.substring(0, match.index).split('\n').length,
        msg: t('未配對的 }}', 'Unmatched }}'),
      });
      openCount = 0;
    }
  }

  if (openCount > 0) {
    errors.push({ line: 1, msg: t('未關閉的 {{', 'Unclosed {{') });
  }

  return errors;
}

// A whole `{{ … }}`. Quoted text and comments are skipped over, so a brace or
// a reference inside them is not taken for the end, or for another action.
const ACTION = /\{\{(?:"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`[^`]*`|\/\*[\s\S]*?\*\/|[^"'`/{}]|\/(?!\*)|\{(?!\{)|\}(?!\}))*\}\}/g;
// `{{ range … }}`, `{{ end }}` and the like: they start or end a block.
const BLOCK = /^(if|range|with|define|block|end)\b/;
// What reads alert data: an optional leading function, the path, then pipes.
// Anything else (`else`, `template "x"`, `printf "…"`) is left as written.
const EXPRESSION = /^(?:(\w+)\s+)?(\.[\w.]*)((?:\s*\|\s*\w+)*)$/;

// The actions of *template*, in order. Go's `{{- ` and ` -}}` also take the
// white space outside the braces: trimBefore / trimAfter.
function parseActions(template) {
  return Array.from(template.matchAll(ACTION), ({ 0: source, index }) => {
    const trimBefore = /^\{\{-\s/.test(source);
    const trimAfter = /\s-\}\}$/.test(source);
    const body = source.slice(trimBefore ? 3 : 2, trimAfter ? -3 : -2).trim();
    const block = BLOCK.exec(body);
    const [, lead, path, pipes] = (!block && EXPRESSION.exec(body)) || [];
    const names = path ? [...(lead ? [lead] : []), ...(pipes.match(/\w+/g) || [])] : [];
    return {
      source, index, trimBefore, trimAfter, names,
      block: block && block[1],
      // A bare `{{ . }}` names no field and has no function: not a reference.
      path: path === '.' && !names.length ? undefined : path,
    };
  });
}

function extractVariables(template) {
  return Array.from(new Set(parseActions(template).filter((a) => a.path).map((a) => a.source)));
}

/* ── Template preview renderer ── */
// The Alertmanager template functions the presets and the variable list use.
// undefined: Alertmanager rejects a value of that type.
const onString = (fn) => (v) => (typeof v === 'string' ? fn(v) : undefined);
const FUNCTIONS = {
  toUpper: onString((v) => v.toUpperCase()),
  toLower: onString((v) => v.toLowerCase()),
  len: (v) => {
    if (typeof v === 'string') return new TextEncoder().encode(v).length; // Go counts bytes
    return v !== null && typeof v === 'object' ? Object.keys(v).length : undefined;
  },
  toJson: (v) => JSON.stringify(asJson(v))
    .replace(/[<>&\u2028\u2029]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, '0')}`), // as Go writes them
};

// Alertmanager's JSON names of the fields of its template data and of an
// alert, in the order it writes them. What is not listed is a set of labels
// or annotations, whose own names it keeps and sorts.
const DATA_JSON = { Receiver: 'receiver', Status: 'status', Alerts: 'alerts', NotificationReason: 'notification_reason', GroupLabels: 'groupLabels', CommonLabels: 'commonLabels', CommonAnnotations: 'commonAnnotations', RouteLabels: 'routeLabels', ExternalURL: 'externalURL' };
const ALERT_JSON = { Status: 'status', Labels: 'labels', Annotations: 'annotations', StartsAt: 'startsAt', EndsAt: 'endsAt', GeneratorURL: 'generatorURL', Fingerprint: 'fingerprint' };

function asJson(v) {
  const fields = (names, o) => Object.fromEntries(Object.entries(names)
    .filter(([name]) => Object.hasOwn(o, name)).map(([name, json]) => [json, asJson(o[name])]));
  if (Array.isArray(v)) return v.map((alert) => fields(ALERT_JSON, alert));
  if (v === null || typeof v !== 'object') return v;
  return Array.isArray(v.Alerts) ? fields(DATA_JSON, v) : Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : 1)));
}

// `.Alerts.Firing` / `.Alerts.Resolved` are methods of Alertmanager's list;
// any other key is a field the data itself has.
function readKey(value, key) {
  if (Array.isArray(value)) {
    return key === 'Firing' || key === 'Resolved' ? value.filter((a) => a.Status === key.toLowerCase()) : undefined;
  }
  return Object.hasOwn(value, key) ? value[key] : undefined;
}

// The text of one reference, or undefined where it cannot be worked out.
function resolveReference({ path, names }, alertData) {
  if (names.some((n) => !Object.hasOwn(FUNCTIONS, n))) return undefined;
  let value = alertData;
  for (const key of path.split('.')) {
    if (!key) continue;
    value = readKey(value, key);
    if (!value) return `[${key}?]`;
  }
  const result = names.reduce((v, n) => (v === undefined ? v : FUNCTIONS[n](v)), value);
  return result === undefined || typeof result === 'object' ? undefined : String(result);
}

// What this preview cannot work out is shown as its source, not as a guess:
// an unknown function, a type a function does not take, a whole object, and
// everything in a block (`.` is another value in {{ range }} and {{ with }},
// and an {{ if }} may not print at all).
function renderTemplatePreview(template, alertData) {
  const isSpace = (c) => c === ' ' || c === '\t' || c === '\r' || c === '\n'; // what Go trims
  let out = '';
  let depth = 0;
  let from = 0; // where the text not written yet starts
  try {
    for (const action of parseActions(template)) {
      if (action.block) depth = Math.max(0, depth + (action.block === 'end' ? -1 : 1));
      const text = action.path && depth === 0 ? resolveReference(action, alertData) : undefined;
      let to = action.index;
      if (text !== undefined && action.trimBefore) while (to > from && isSpace(template[to - 1])) to--;
      out += template.slice(from, to) + (text ?? action.source);
      from = action.index + action.source.length;
      if (text !== undefined && action.trimAfter) while (isSpace(template[from])) from++;
    }
    return out + template.slice(from);
  } catch (e) {
    return t('[無法預覽 - 範本錯誤]', '[Preview failed - template error]');
  }
}

/* ── Export functionality ── */
// Re-indent a multi-line field's continuation lines to the YAML block-scalar column.
// Shared by titleTemplate + bodyTemplate so the two can't drift apart — that drift
// (body re-indented, title not) was exactly the Q6 bug this module just fixed.
function indentContinuationLines(text, indent = '    ') {
  return text.split('\n').join(`\n${indent}`);
}

function generateYAML(receiverType, template, receiverLabel) {
  const yaml = `# Notification Template for ${receiverLabel}
# Auto-generated by Notification Template Editor

${receiverType}:
  # Title/Subject template
  titleTemplate: |
    ${indentContinuationLines(template.titleTemplate)}

  # Body/Message template
  bodyTemplate: |
    ${indentContinuationLines(template.bodyTemplate)}

  # Custom labels (if applicable)
  customLabels:
${Object.entries(template.customLabels).map(([k, v]) => `    ${k}: ${JSON.stringify(v)}`).join('\n')}
`;
  return yaml;
}

function generateJSON(receiverType, template, receiverLabel) {
  return JSON.stringify(
    {
      receiver_type: receiverType,
      receiver_label: receiverLabel,
      template: {
        title_template: template.titleTemplate,
        body_template: template.bodyTemplate,
        custom_labels: template.customLabels,
      },
      generated_at: new Date().toISOString(),
    },
    null,
    2
  );
}

export { validateTemplate, extractVariables, renderTemplatePreview, generateYAML, generateJSON };
