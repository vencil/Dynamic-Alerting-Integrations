---
title: "_common — YAML scalar quoting"
purpose: |
  The one rule for writing a string value into generated YAML so that every
  reader (Go yaml.v3, PyYAML's YAML 1.1, js-yaml) reads back the same
  string. Used by the RBAC wizard's generator and the recipe builder; each
  used to carry its own copy, and the two disagreed (one quoted a
  number-looking value and left an empty value bare, the other did the
  opposite).

  Public API:
    yamlQuoted(s)   always a double-quoted scalar (JSON string syntax is a
                    valid YAML double-quoted scalar: `\`, `"` and control
                    characters escaped). For flow lists and for values that
                    may carry `*`, spaces or quotes.
    yamlScalar(s)   bare when the text is a safe plain scalar, quoted
                    otherwise. Bare only for [A-Za-z0-9_.-]+ that is not a
                    number to any reader (Number() accepts it, incl. `1e3`,
                    `0x1F`; or digits with `_`, which PyYAML reads as an int:
                    `1_000`), does not start with `-` or `.` (`.inf`, `.nan`
                    are floats) and is not a YAML 1.1 bool/null keyword in any
                    letter case (`yes`, `Off`, `~`, `null` …: PyYAML reads them
                    as bool/null, Go yaml.v3 as strings, so a bare one splits
                    the readers). `:` is never bare (`a:` reads as a mapping).

  Closure deps: none.
---

const YAML_KEYWORD_RE = /^(true|false|yes|no|on|off|null|y|n|~)$/i;
const PLAIN_SAFE_RE = /^[A-Za-z0-9_.-]+$/;

function yamlQuoted(s) {
  return JSON.stringify(String(s == null ? '' : s));
}

function yamlScalar(s) {
  const v = String(s == null ? '' : s);
  if (
    PLAIN_SAFE_RE.test(v)
    && Number.isNaN(Number(v))
    && !YAML_KEYWORD_RE.test(v)
    && !/^[-.]/.test(v)
    && !/^[+-]?[0-9][0-9_.]*$/.test(v)
  ) return v;
  return yamlQuoted(v);
}

export { yamlQuoted, yamlScalar };
