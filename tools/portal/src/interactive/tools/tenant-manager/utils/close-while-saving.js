---
title: "Tenant Manager — closing an editor while its save is running"
purpose: |
  The useConfirm() options an editor dialog asks with when it is closed
  after Save was sent and before the answer: closing does not take the
  request back. Used by CustomAlertsModal and ThresholdsModal, which also
  lock editing while a save runs, so there is nothing unsent to lose.
---

const t = window.__t || ((zh, en) => en);

const CLOSE_WHILE_SAVING = {
  title: t('還在儲存', 'Still saving'),
  consequence: t('關閉視窗不會取消儲存，修改仍可能生效。', 'Closing does not cancel the save; your changes may still be applied.'),
  confirmLabel: t('仍要關閉', 'Close anyway'),
  cancelLabel: t('等它完成', 'Wait'),
};

export { CLOSE_WHILE_SAVING };
