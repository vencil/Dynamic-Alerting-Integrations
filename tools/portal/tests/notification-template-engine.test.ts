/**
 * notification-previewer/template-engine.js — template processing + export.
 *
 * Extracted from notification-previewer.jsx (PR-portal-17), previously
 * 0%-covered. generateYAML/generateJSON were de-coupled from the
 * RECEIVER_TYPES UI global (receiverLabel is now an argument). generateJSON
 * stamps a Date timestamp, so tests assert structure, not generated_at.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, it, expect } from 'vitest';
import {
  validateTemplate,
  extractVariables,
  renderTemplatePreview,
  generateYAML,
  generateJSON,
} from '../src/interactive/tools/notification-previewer/template-engine.js';

describe('the built-in templates', () => {
  it('do not read a severity from .GroupLabels: the default group_by has none', () => {
    const page = readFileSync(resolve(__dirname, '../src/interactive/tools/notification-previewer.jsx'), 'utf-8');
    expect(page).toContain('.CommonLabels.severity');
    expect(page).not.toContain('.GroupLabels.severity');
  });
});

describe('validateTemplate', () => {
  it('accepts balanced {{ }} braces', () => {
    expect(validateTemplate('Alert: {{.alert.name}} is {{.status}}')).toEqual([]);
  });

  it('flags an unclosed {{', () => {
    const errs = validateTemplate('Hello {{.name');
    expect(errs.length).toBeGreaterThan(0);
  });

  it('flags an unmatched }}', () => {
    const errs = validateTemplate('Hello .name}}');
    expect(errs.length).toBeGreaterThan(0);
  });
});

describe('extractVariables', () => {
  it('extracts {{.Var}} references and de-duplicates', () => {
    expect(extractVariables('{{.a}} {{.b}} {{.a}}')).toEqual(['{{.a}}', '{{.b}}']);
  });

  it('matches dotted paths and ignores plain text', () => {
    expect(extractVariables('Sev: {{.alert.severity}} — plain')).toEqual(['{{.alert.severity}}']);
  });

  it('returns empty for a template with no variables', () => {
    expect(extractVariables('no vars here')).toEqual([]);
  });
});

describe('renderTemplatePreview', () => {
  it('substitutes nested variables from alert data', () => {
    const out = renderTemplatePreview('{{.alert.name}} = {{.status}}', { alert: { name: 'HighCPU' }, status: 'firing' });
    expect(out).toBe('HighCPU = firing');
  });

  it('marks missing keys with a [key?] placeholder', () => {
    expect(renderTemplatePreview('{{.missing}}', {})).toBe('[missing?]');
  });
});

describe('generateYAML', () => {
  it('emits the receiver label and both templates', () => {
    const template = { titleTemplate: 'T', bodyTemplate: 'line1\nline2', customLabels: { team: 'sre' } };
    const yaml = generateYAML('slack', template, 'Slack');
    expect(yaml).toContain('Slack');
    expect(yaml).toContain('slack:');
    expect(yaml).toContain('T');
    expect(yaml).toContain('line1');
    expect(yaml).toContain('team: "sre"'); // Q7 fix: customLabels values are JSON.stringify-quoted
  });
});

describe('generateJSON', () => {
  it('emits valid JSON with the de-coupled receiver label', () => {
    const template = { titleTemplate: 'T', bodyTemplate: 'B', customLabels: { team: 'sre' } };
    const parsed = JSON.parse(generateJSON('webhook', template, 'Webhook'));
    expect(parsed.receiver_type).toBe('webhook');
    expect(parsed.receiver_label).toBe('Webhook');
    expect(parsed.template.title_template).toBe('T');
    expect(parsed.template.body_template).toBe('B');
    expect(parsed.template.custom_labels).toEqual({ team: 'sre' });
    expect(typeof parsed.generated_at).toBe('string'); // timestamp present, value not asserted
  });
});

// Every built-in preset writes `{{ .GroupLabels.x }}`, with spaces. The engine
// used to accept only `{{.X}}`, so the preview showed the template source.
describe('spaced references and pipes', () => {
  const data = {
    GroupLabels: { alertname: 'HighCPU', severity: 'critical' },
    Alerts: [{ Status: 'firing' }, { Status: 'firing' }, { Status: 'resolved' }],
  };

  it('substitutes {{ .Path }} and lists it as a used variable', () => {
    const src = 'A: {{ .GroupLabels.alertname }}';
    expect(extractVariables(src)).toEqual(['{{ .GroupLabels.alertname }}']);
    expect(renderTemplatePreview(src, data)).toBe('A: HighCPU');
  });

  it('applies the Alertmanager functions the presets use', () => {
    expect(renderTemplatePreview('[{{ .GroupLabels.severity | toUpper }}]', data)).toBe('[CRITICAL]');
    expect(renderTemplatePreview('{{ .Alerts.Firing | len }}', data)).toBe('2');
  });

  // What Alertmanager v0.35.1's template package writes for the same data.
  it('writes toJson with the names and escapes Alertmanager writes', () => {
    const alert = {
      Status: 'firing', Labels: { tenant: 't', Status: 'kept' }, Annotations: { summary: 'x > 1 & y' },
      StartsAt: '2027-01-02T00:00:00Z', EndsAt: '0001-01-01T00:00:00Z', GeneratorURL: '', Fingerprint: 'f',
    };
    expect(renderTemplatePreview('{{ toJson .Alerts }}', { Alerts: [alert] })).toBe(
      '[{"status":"firing","labels":{"Status":"kept","tenant":"t"},"annotations":{"summary":"x \\u003e 1 \\u0026 y"},'
      + '"startsAt":"2027-01-02T00:00:00Z","endsAt":"0001-01-01T00:00:00Z","generatorURL":"","fingerprint":"f"}]',
    );
    expect(renderTemplatePreview('{{ .Status | toJson }}', { Status: 'firing' })).toBe('"firing"');
  });

  it('shows the source of a function it does not know, instead of a guess', () => {
    expect(renderTemplatePreview('{{ .GroupLabels.severity | upper }}', data)).toBe('{{ .GroupLabels.severity | upper }}');
    expect(renderTemplatePreview('{{ .GroupLabels.severity | constructor }}', data)).toBe('{{ .GroupLabels.severity | constructor }}');
  });

  it('a value holding $& or another reference is inserted as is', () => {
    expect(renderTemplatePreview('{{ .a }}', { a: '$& {{ .b }}', b: 'no' })).toBe('$& {{ .b }}');
  });
});

describe('what Alertmanager would do with it', () => {
  const data = {
    Status: 'firing',
    GroupLabels: { alertname: 'HighCPU', severity: 'critical', name: '磁碟' },
    Alerts: [{ Status: 'firing', Labels: { alertname: 'HighCPU' } }],
  };
  const same = (src: string) => expect(renderTemplatePreview(src, data)).toBe(src);

  it('len counts the keys of a map and the bytes of a string', () => {
    expect(renderTemplatePreview('{{ .GroupLabels | len }}', data)).toBe('3');
    expect(renderTemplatePreview('{{ len .GroupLabels.name }}', data)).toBe('6');
  });

  it('shows the source where a function would be given a type it rejects', () => {
    same('{{ .Alerts.Firing | toUpper }}');
    same('{{ .Alerts.Firing | len | toUpper }}');
    same('{{ .Alerts.Firing | len | len }}');
  });

  it('shows the source of a whole object, not [object Object]', () => {
    same('{{ .GroupLabels }}');
  });

  it('reads only fields the data has', () => {
    expect(renderTemplatePreview('{{ .GroupLabels.constructor }} {{ .Alerts.length }}', data)).toBe('[constructor?] [length?]');
  });

  it('leaves blocks as written, and resolves again after them', () => {
    const block = '{{ if .GroupLabels.x }}{{ range .Alerts.Firing }}{{ .Status }}{{ end }}{{ .Status }}{{ end }}';
    expect(renderTemplatePreview(`${block} {{ .Status }}`, data)).toBe(`${block} firing`);
    same('{{- range .Alerts -}} {{ .Labels.alertname }} {{- end }}');
  });

  it('lists the fields used in a block, not the block keywords', () => {
    expect(extractVariables('{{ range .Alerts }}{{ .Labels.alertname }}{{ end }}{{ if .Status }}y{{ end }}'))
      .toEqual(['{{ .Labels.alertname }}']);
  });

  it('reads {{- … -}} and takes the white space outside it', () => {
    const src = 'a  {{- .GroupLabels.alertname -}}  b';
    expect(extractVariables(src)).toEqual(['{{- .GroupLabels.alertname -}}']);
    expect(renderTemplatePreview(src, data)).toBe('aHighCPUb');
  });

  it('is not misled by braces or references in quoted text or a comment', () => {
    same('{{ if eq .Status "}}" }}{{ .Status }}{{ end }}');
    same('{{ if eq .Status "}" }}{{ .Status }}{{ end }}');
    same('{{ printf "{{ .Status }}" }}');
    same('{{ printf `{{ .Status }}` }}');
    same('{{/* don\'t: {{ .Status }} */}}');
    expect(extractVariables('{{ printf "{{ .Status }}" }}')).toEqual([]);
  });

  it('{{- keeps a full-width space, as Go does', () => {
    expect(renderTemplatePreview('a\u3000 {{- .Status }}', data)).toBe('a\u3000firing');
  });

  it('stays fast on a long run of spaces', () => {
    const src = `${' '.repeat(100000)}x`;
    const start = performance.now();
    expect(renderTemplatePreview(src, data)).toBe(src);
    expect(performance.now() - start).toBeLessThan(1000);
  });

  it('reads {{ toJson . }}, the whole data', () => {
    expect(extractVariables('{{ toJson . }}')).toEqual(['{{ toJson . }}']);
    expect(renderTemplatePreview('{{ toJson . }}', data)).toBe(
      '{"status":"firing","alerts":[{"status":"firing","labels":{"alertname":"HighCPU"}}],"groupLabels":{"alertname":"HighCPU","name":"磁碟","severity":"critical"}}',
    );
  });
});
