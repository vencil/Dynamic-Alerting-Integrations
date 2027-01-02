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

// Go's `{{- ` and ` -}}` also take the white space outside the braces.
const OPEN = '(?:\\s*\\{\\{-\\s|\\{\\{)\\s*';
const CLOSE = '\\s*(?:\\s-\\}\\}\\s*|\\}\\})';
// `{{ range … }}`, `{{ end }}` and the like: they start or end a block.
const BLOCK = `${OPEN}(if|range|with|define|block|end)\\b[^}]*\\}\\}`;
// One `{{ … }}` that reads alert data: an optional leading function, the path,
// then pipes. Spaces inside the braces are optional, as in Go templates.
// Anything else ({{ else }}, {{ template }}) is left as written.
const EXPRESSION = `${OPEN}(?:(\\w+)\\s+)?(\\.[\\w.]*)((?:\\s*\\|\\s*\\w+)*)${CLOSE}`;
const ACTION = new RegExp(`${BLOCK}|${EXPRESSION}`, 'g');

// The functions of an EXPRESSION in the order they run. A bare `{{ . }}` has
// none and names no field, so it is not a reference.
const functionsOf = (lead, pipes) => [...(lead ? [lead] : []), ...(pipes.match(/\w+/g) || [])];
const isReference = (path, names) => path !== '.' || names.length > 0;

function extractVariables(template) {
  const found = Array.from(template.matchAll(ACTION))
    .filter(([, block, lead, path, pipes]) => !block && isReference(path, functionsOf(lead, pipes)))
    .map(([source]) => source.trim());
  return Array.from(new Set(found));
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
  toJson: (v) => JSON.stringify(v),
};

// `.Alerts.Firing` / `.Alerts.Resolved` are methods of Alertmanager's list;
// any other key is a field the data itself has.
function readKey(value, key) {
  if (Array.isArray(value)) {
    return key === 'Firing' || key === 'Resolved' ? value.filter((a) => a.Status === key.toLowerCase()) : undefined;
  }
  return Object.hasOwn(value, key) ? value[key] : undefined;
}

// What this preview cannot work out is shown as its source, not as a guess:
// an unknown function, a type a function does not take, a whole object, and
// everything in a block (`.` is another value in {{ range }} and {{ with }},
// and an {{ if }} may not print at all).
function renderTemplatePreview(template, alertData) {
  let depth = 0;
  try {
    return template.replace(ACTION, (source, block, lead, path, pipes) => {
      if (block) {
        depth = Math.max(0, depth + (block === 'end' ? -1 : 1));
        return source;
      }
      const names = functionsOf(lead, pipes);
      if (depth > 0 || !isReference(path, names) || names.some((n) => !Object.hasOwn(FUNCTIONS, n))) return source;
      let value = alertData;
      for (const key of path.split('.')) {
        if (!key) continue;
        value = readKey(value, key);
        if (!value) return `[${key}?]`;
      }
      const result = names.reduce((v, n) => (v === undefined ? v : FUNCTIONS[n](v)), value);
      return result === undefined || typeof result === 'object' ? source : String(result);
    });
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
