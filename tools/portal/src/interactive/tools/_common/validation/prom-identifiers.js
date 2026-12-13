---
title: "_common — Prometheus identifier validators"
purpose: |
  The alert-name and label-key rules the wizards check typed identifiers
  against. Alert Builder and Routing Trace each carried their own copy of
  the same two regexes; this is the one copy both import.

  LABEL_KEY_RE is the portal's convention ([a-z][a-z0-9_]*: lowercase +
  underscore), stricter than Prometheus' own label-name grammar
  ([a-zA-Z_][a-zA-Z0-9_]*): the wizards warn on what the convention
  rejects, they do not block on it.

  Public API:
    isValidAlertName(s)   -> bool   /^[A-Za-z][A-Za-z0-9_]*$/
    isValidLabelKey(s)    -> bool   /^[a-z][a-z0-9_]*$/

  Closure deps: none.
---

const ALERT_NAME_RE = /^[A-Za-z][A-Za-z0-9_]*$/;
const LABEL_KEY_RE = /^[a-z][a-z0-9_]*$/;

function isValidAlertName(s) {
  return typeof s === 'string' && ALERT_NAME_RE.test(s);
}
function isValidLabelKey(s) {
  return typeof s === 'string' && LABEL_KEY_RE.test(s);
}

export { isValidAlertName, isValidLabelKey };
