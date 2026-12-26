/**
 * End times for the timed modes (`expires` of _silent_mode /
 * _state_maintenance): RFC3339 UTC without milliseconds, always computed from
 * `now`, so no example or default ever carries a fixed date. Used by
 * OperationalModeModal, the playground templates and the Config Template
 * Gallery's `{{expires:+N<h|d>}}` placeholders (#2033). Pure functions.
 */

const DEFAULT_MODE_MS = 24 * 60 * 60 * 1000;

function rfc3339(date) {
  return date.toISOString().replace(/\.\d{3}Z$/, 'Z');
}

function rfc3339After(now, ms) {
  return rfc3339(new Date(now.getTime() + ms));
}

/** The default end: 24 hours after `now`. */
function silentModeExpires(now = new Date()) {
  return rfc3339After(now, DEFAULT_MODE_MS);
}

/** An RFC3339 time as an <input type="datetime-local"> value, in the browser's zone. */
function toLocalInput(iso) {
  const d = new Date(iso);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

/** The RFC3339 UTC time of a datetime-local value, or '' when it is not one. */
function fromLocalInput(value) {
  const d = new Date(value);
  return value && !Number.isNaN(d.getTime()) ? rfc3339(d) : '';
}

export { silentModeExpires, rfc3339After, toLocalInput, fromLocalInput };
