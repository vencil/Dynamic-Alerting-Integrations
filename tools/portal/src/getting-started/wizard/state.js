---
title: "Getting Started — where the wizard's state lives"
purpose: |
  The choice (role, goal) lives in the address bar, so a link can open the
  wizard at a goal: `?component=wizard&role=platform&goal=import`. jsx-loader
  adds `role` / `goal` the same way when it redirects a retired onboarding key
  (TOOL_ALIASES). The ticks on next steps live in localStorage, so they
  survive a reload and stay out of shared links.

  Public API:
    readInitialState(roles, goals)  {role, goal} from the URL (query, or the
                                    role of an older `#role=` link), else from
                                    the stored progress; ids the table no
                                    longer has are dropped
    writeUrl(role, goal)            mirror the choice into the query string,
                                    keeping every other parameter
    loadProgress()                  {role, goal, done} from localStorage
    saveProgress(state)             write it back (quietly does nothing when
                                    storage is unavailable)
    doneKey(role, goal, stepId)     the key of one tick
---

const STORAGE_KEY = "da-getting-started";

function loadProgress() {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : null;
    if (parsed && typeof parsed === "object") {
      return {
        role: typeof parsed.role === "string" ? parsed.role : null,
        goal: typeof parsed.goal === "string" ? parsed.goal : null,
        done: parsed.done && typeof parsed.done === "object" ? parsed.done : {},
      };
    }
  } catch (e) { /* unreadable storage: start empty */ }
  return { role: null, goal: null, done: {} };
}

function saveProgress(state) {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch (e) { /* storage full or blocked: the ticks last for this visit only */ }
}

function readInitialState(roles, goals) {
  const query = new URLSearchParams(window.location.search);
  // Older links carried the role in the hash (`#role=tenant&option=...`);
  // the role still applies, the old option ids do not.
  const legacy = new URLSearchParams(window.location.hash.slice(1));
  const fromUrl = query.has("role") || legacy.has("role");
  const stored = fromUrl ? null : loadProgress();
  const roleId = fromUrl ? (query.get("role") || legacy.get("role")) : stored.role;
  const goalId = fromUrl ? query.get("goal") : stored.goal;
  const role = roles.some((r) => r.id === roleId) ? roleId : null;
  const goal = role && (goals[role] || []).some((g) => g.id === goalId) ? goalId : null;
  return { role, goal };
}

function writeUrl(role, goal) {
  const params = new URLSearchParams(window.location.search);
  if (role) params.set("role", role); else params.delete("role");
  if (goal) params.set("goal", goal); else params.delete("goal");
  const query = params.toString();
  window.history.replaceState(null, "", window.location.pathname + (query ? "?" + query : "") + window.location.hash);
}

function doneKey(role, goal, stepId) {
  return `${role}/${goal}/${stepId}`;
}

export { readInitialState, writeUrl, loadProgress, saveProgress, doneKey };
