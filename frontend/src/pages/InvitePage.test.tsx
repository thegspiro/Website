import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { bodyOf, ME, mockApi, renderApp } from '../test/helpers';

const DETAILS = {
  name: 'Dana Ruiz',
  email: 'chief@example.org',
  department: 'Oakville Fire Department',
  secret: 'JBSWY3DPEHPK3PXPJBSWY3DP',
  otpauth_uri: 'otpauth://totp/x',
  qr_svg: '<svg xmlns="http://www.w3.org/2000/svg"></svg>',
  min_password_length: 12,
};

const DEPARTMENT = {
  department: { name: 'Oakville Fire Department', department_type: 'Fire', location: '', hosting: '' },
  plan: { name: '', renews_on: null, minutes_bought: 0, minutes_used: 0 },
  contacts: [],
};

beforeEach(() => {
  window.history.replaceState(null, '', '/portal/invite#invite-token-abcdefghijklmnop');
});
afterEach(() => vi.unstubAllGlobals());

describe('invite', () => {
  it('reads the token from the link, hides it, and finishes setup', async () => {
    const user = userEvent.setup();
    const calls = mockApi((url) => {
      if (url === '/api/portal/me') return { status: 401, body: {} };
      if (url === '/api/portal/invite/start') return { status: 200, body: DETAILS };
      if (url === '/api/portal/invite/complete') return { status: 200, body: ME };
      if (url.startsWith('/api/portal/tickets'))
        return { status: 200, body: { tickets: [], page: 1, has_next: false } };
      if (url === '/api/portal/department') return { status: 200, body: DEPARTMENT };
      if (url === '/api/portal/quotes') return { status: 200, body: { quotes: [] } };
      return undefined;
    });
    renderApp('/invite');

    expect(await screen.findByRole('heading', { name: 'Welcome, Dana Ruiz' })).toBeInTheDocument();
    expect(window.location.hash).toBe('');
    expect(screen.getByText('JBSW Y3DP EHPK 3PXP JBSW Y3DP')).toBeInTheDocument();
    expect(screen.getByAltText('QR code for your authenticator app').getAttribute('src')).toMatch(
      /^data:image\/svg\+xml;base64,/
    );
    const start = calls.filter((c) => c.url === '/api/portal/invite/start');
    expect(start).toHaveLength(1);
    expect(bodyOf(start[0]!.init)).toEqual({ token: 'invite-token-abcdefghijklmnop' });

    await user.type(screen.getByLabelText('Password'), 'a long customer password');
    await user.type(screen.getByLabelText('Password again'), 'a different password!');
    await user.type(screen.getByLabelText('Code your authenticator app shows'), '123456');
    await user.click(screen.getByRole('button', { name: 'Finish setup' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('The two passwords do not match.');
    expect(calls.some((c) => c.url === '/api/portal/invite/complete')).toBe(false);

    await user.clear(screen.getByLabelText('Password again'));
    await user.type(screen.getByLabelText('Password again'), 'a long customer password');
    await user.click(screen.getByRole('button', { name: 'Finish setup' }));
    // A new contact lands on the portal's home page.
    expect(await screen.findByRole('heading', { name: 'Here’s where things stand' })).toBeInTheDocument();
    const complete = calls.find((c) => c.url === '/api/portal/invite/complete');
    expect(bodyOf(complete!.init)).toEqual({
      token: 'invite-token-abcdefghijklmnop',
      password: 'a long customer password',
      code: '123456',
    });
  });

  it('explains a used or expired link', async () => {
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 401, body: {} };
      if (url === '/api/portal/invite/start')
        return {
          status: 404,
          body: { detail: 'This invite link has expired or was already used. Ask for a new one.' },
        };
      return undefined;
    });
    renderApp('/invite');
    expect(await screen.findByRole('alert')).toHaveTextContent('expired or was already used');
  });

  it('keeps the invite when the browser is already signed in to another account', async () => {
    const OTHER = { ...ME, user: { ...ME.user, id: 2, name: 'Sam Lee' } };
    let resolveMe: (() => void) | undefined;
    const meAnswered = new Promise<void>((resolve) => {
      resolveMe = resolve;
    });
    mockApi((url) => {
      if (url === '/api/portal/me') {
        resolveMe?.();
        return { status: 200, body: OTHER };
      }
      if (url === '/api/portal/invite/start') return { status: 200, body: DETAILS };
      return undefined;
    });
    renderApp('/invite');
    await meAnswered;
    // The session check has finished and shows the other account in the header.
    expect(await within(screen.getByRole('banner')).findByText(ME.department.name)).toBeInTheDocument();
    expect(await screen.findByRole('heading', { name: 'Welcome, Dana Ruiz' })).toBeInTheDocument();
    expect(screen.queryByText(/invite link is incomplete/)).not.toBeInTheDocument();
  });
});
