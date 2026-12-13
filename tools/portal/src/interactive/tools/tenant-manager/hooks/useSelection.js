---
title: "Tenant Manager — useSelection"
purpose: |
  The tenants ticked for a batch action. `toggle` and `clear` keep their
  identity across renders, so memoised cards are not re-rendered by them.
---

import { useCallback, useState } from 'react';

function useSelection() {
  const [selected, setSelected] = useState(() => new Set());
  const toggle = useCallback((name) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }, []);
  const selectAll = useCallback((names) => setSelected(new Set(names)), []);
  const clear = useCallback(() => setSelected(new Set()), []);
  return { selected, toggle, selectAll, clear };
}

export { useSelection };
