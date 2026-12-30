import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ME, mockApi, renderApp } from './test/helpers';

afterEach(() => vi.unstubAllGlobals());

const EMPTY = { tickets: [], page: 1, has_next: false };

describe('portal footer', () => {
  it('links back to the main site without naming a fixed domain', async () => {
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url.startsWith('/api/portal/tickets')) return { status: 200, body: EMPTY };
      return undefined;
    });
    renderApp('/tickets');
    expect(await screen.findByRole('link', { name: 'Main site' })).toHaveAttribute('href', '/');
  });
});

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

  it('switches to the account another tab signed in to when the retry fails', async () => {
    const user = userEvent.setup();
    const OTHER = {
      user: { ...ME.user, id: 2, name: 'Sam Lee', email: 'sam@example.org' },
      department: { id: 2, name: 'Elm Grove Rescue' },
      csrf_token: 'csrf-other',
    };
    let meCalls = 0;
    const tokens: string[] = [];
    const calls = mockApi((url, init) => {
      if (url === '/api/portal/me') {
        meCalls += 1;
        return { status: 200, body: meCalls === 1 ? ME : OTHER };
      }
      if (url.startsWith('/api/portal/tickets')) return { status: 200, body: EMPTY };
      if (url === '/api/portal/logout') {
        const token = (init.headers as Record<string, string>)['X-CSRF-Token'] ?? '';
        tokens.push(token);
        if (token !== 'csrf-other') return { status: 403, body: { detail: 'Reload the page and try again' } };
        return { status: 500, body: { detail: 'Something went wrong on our side.' } };
      }
      return undefined;
    });
    renderApp('/tickets');
    await user.click(await screen.findByRole('button', { name: 'Sign out' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('signed in as Sam Lee (Elm Grove Rescue)');
    // The tab no longer shows the old department, and the page reloaded its data.
    expect(screen.getByText('Elm Grove Rescue')).toBeInTheDocument();
    expect(screen.queryByText(ME.department.name)).not.toBeInTheDocument();
    expect(calls.filter((c) => c.url.startsWith('/api/portal/tickets'))).toHaveLength(2);
    expect(tokens).toEqual(['csrf-123', 'csrf-other']);
  });

  it('keeps the old token if fetching the current session fails', async () => {
    const user = userEvent.setup();
    let meCalls = 0;
    const tokens: string[] = [];
    mockApi((url, init) => {
      if (url === '/api/portal/me') {
        meCalls += 1;
        return meCalls === 1 ? { status: 200, body: ME } : { status: 500, body: { detail: 'Down' } };
      }
      if (url.startsWith('/api/portal/tickets')) return { status: 200, body: EMPTY };
      if (url === '/api/portal/logout') {
        tokens.push((init.headers as Record<string, string>)['X-CSRF-Token'] ?? '');
        return { status: 403, body: { detail: 'Reload the page and try again' } };
      }
      return undefined;
    });
    renderApp('/tickets');
    await user.click(await screen.findByRole('button', { name: 'Sign out' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('We could not sign you out');
    expect(screen.getByText(ME.department.name)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Sign out' }));
    await waitFor(() => expect(tokens).toEqual(['csrf-123', 'csrf-123']));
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

describe('portal header', () => {
  it('names the page, the department and the account even where a phone shows less', async () => {
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url.startsWith('/api/portal/tickets')) return { status: 200, body: EMPTY };
      return undefined;
    });
    renderApp('/tickets');
    expect(
      await screen.findByRole('link', { name: new RegExp(`The Logbook support\\s*${ME.department.name}`) })
    ).toHaveAttribute('href', '/');
    expect(screen.getByRole('link', { name: 'Account' })).toHaveAttribute('href', '/account');
  });
});
