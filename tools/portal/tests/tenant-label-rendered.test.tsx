/**
 * ADR-035: Alert Builder and Routing Trace judge the `tenant` label with the
 * shared tenant-id rule. A Tenant Manager deep link (`?tenant_id=`) seeds that
 * label, so a bad id arrives without being typed; the page must say so.
 * (Alert Builder shows labels on a later step; its gate is pinned in
 * alert-builder-builder.test.ts.)
 */
import { describe, it, expect, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';
import RoutingTrace from '../src/interactive/tools/routing-trace.jsx';

afterEach(() => window.history.replaceState(null, '', '/'));

describe('tenant label judged by the tenant-id rule', () => {
  it('routing-trace says a seeded tenant label is no tenant id', () => {
    window.history.replaceState(null, '', '/?tenant_id=Db_A');
    render(<RoutingTrace />);
    expect(screen.getByTestId('tenant-label-invalid')).toBeTruthy();
  });

  it('routing-trace stays quiet on a valid seeded id', () => {
    window.history.replaceState(null, '', '/?tenant_id=db-a');
    render(<RoutingTrace />);
    expect(screen.queryByTestId('tenant-label-invalid')).toBeNull();
  });

});
