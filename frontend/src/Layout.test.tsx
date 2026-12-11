import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ME, mockApi, renderApp } from './test/helpers';

afterEach(() => vi.unstubAllGlobals());

const EMPTY = { tickets: [], page: 1, has_next: false };

describe('sign out', () => {
  it('retries with the current CSRF token when another tab replaced the session', async () => {
    const user = userEvent.setup();
    let meCalls = 0;
    let signedOut = false;
    const calls = mockApi((url, init) => {
      if (url === '/api/portal/me') {
        meCalls += 1;
        return { status: 200, body: meCalls === 1 ? ME : { ...ME, csrf_token: 'csrf-new' } };
      }
      if (url.startsWith('/api/portal/tickets')) return { status: 200, body: EMPTY };
      if (url === '/api/portal/logout') {
        const token = (init.headers as Record<string, string>)['X-CSRF-Token'];
        if (token !== 'csrf-new') return { status: 403, body: { detail: 'Reload the page and try again' } };
        signedOut = true;
        return { status: 200, body: { ok: true } };
      }
      return undefined;
    });
    renderApp('/tickets');
    await user.click(await screen.findByRole('button', { name: 'Sign out' }));
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    expect(signedOut).toBe(true);
    expect(calls.filter((c) => c.url === '/api/portal/logout')).toHaveLength(2);
  });

  it('stays signed in and says so when the server cannot be reached', async () => {
    const user = userEvent.setup();
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url.startsWith('/api/portal/tickets')) return { status: 200, body: EMPTY };
      if (url === '/api/portal/logout') return { status: 500, body: { detail: 'Something went wrong on our side.' } };
      return undefined;
    });
    renderApp('/tickets');
    await user.click(await screen.findByRole('button', { name: 'Sign out' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('We could not sign you out');
    expect(screen.getByRole('button', { name: 'Sign out' })).toBeInTheDocument();
  });
});
