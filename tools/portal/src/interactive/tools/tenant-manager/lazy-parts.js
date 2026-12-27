// The parts of tenant-manager loaded on demand (#4868 P5). Every import() of
// the portal source lives in a file named lazy-parts.js, in this shape and no
// other: the helper's import, then one `export const X = lazyChunk(() =>
// import('./...'), 'X')` per part. ESLint refuses import() everywhere else;
// tests/no-direct-dynamic-import.test.ts checks every lazy-parts.js has this
// shape. A chunk a deploy renamed then renders the reload prompt.
import { lazyChunk } from '../_common/components/lazy-chunk.jsx';

export const CustomAlertsModal = lazyChunk(() => import('./components/CustomAlertsModal.jsx'), 'CustomAlertsModal');
export const FederationTokensModal = lazyChunk(() => import('./components/FederationTokensModal.jsx'), 'FederationTokensModal');
export const GroupDetailPanel = lazyChunk(() => import('./components/GroupDetailPanel.jsx'), 'GroupDetailPanel');
export const OperationalModeModal = lazyChunk(() => import('./components/OperationalModeModal.jsx'), 'OperationalModeModal');
export const RoutingModal = lazyChunk(() => import('./components/RoutingModal.jsx'), 'RoutingModal');
export const ThresholdsModal = lazyChunk(() => import('./components/ThresholdsModal.jsx'), 'ThresholdsModal');
