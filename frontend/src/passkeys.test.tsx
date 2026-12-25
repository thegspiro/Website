import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { bodyOf, ME, mockApi, renderApp, type Route } from './test/helpers';
import { toBytes, toText } from './passkeys';

afterEach(() => vi.unstubAllGlobals());

const bytes = (...values: number[]) => new Uint8Array(values).buffer;
const EMPTY = { tickets: [], page: 1, has_next: false };
const PHONE = { id: 7, name: 'Phone', created_at: '2026-12-25T10:00:00Z', last_used_at: null };

/** Give the page a browser that has passkeys. */
function browser(calls: { get?: () => Promise<unknown>; create?: () => Promise<unknown> }) {
  const credentials = { get: vi.fn(calls.get), create: vi.fn(calls.create) };
  vi.stubGlobal('PublicKeyCredential', class {});
  vi.stubGlobal('navigator', Object.assign(Object.create(window.navigator) as Navigator, { credentials }));
  return credentials;
}

describe('base64url', () => {
  it('goes both ways, without padding', () => {
    expect(toText(bytes(251, 255, 0))).toBe('-_8A');
    expect(toText(bytes(1))).toBe('AQ');
    expect([...toBytes('-_8A')]).toEqual([251, 255, 0]);
    expect([...toBytes('AQ')]).toEqual([1]);
  });
});

describe('signing in with a passkey', () => {
  const answer: Route = (url) => {
    if (url === '/api/portal/me') return { status: 401, body: {} };
    if (url === '/api/portal/passkey/options')
      return {
        status: 200,
        body: { challenge: 'AQ', rpId: 'thelogbook.us', timeout: 1, userVerification: 'required' },
      };
    if (url === '/api/portal/passkey/sign-in') return { status: 200, body: ME };
    if (url.startsWith('/api/portal/tickets')) return { status: 200, body: EMPTY };
    return undefined;
  };

  it('is not offered by a browser without passkeys', async () => {
    mockApi(answer);
    renderApp('/sign-in');
    expect(await screen.findByLabelText('Password')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Sign in with a passkey' })).not.toBeInTheDocument();
  });

  it('sends the answer and opens the page asked for', async () => {
    const user = userEvent.setup();
    const credentials = browser({
      get: () =>
        Promise.resolve({
          id: 'Ag',
          rawId: bytes(2),
          type: 'public-key',
          response: {
            clientDataJSON: bytes(3),
            authenticatorData: bytes(4),
            signature: bytes(5),
            userHandle: bytes(6),
          },
        }),
    });
    const calls = mockApi(answer);
    renderApp('/tickets');
    await user.click(await screen.findByRole('button', { name: 'Sign in with a passkey' }));
    expect(await screen.findByRole('heading', { name: 'Tickets' })).toBeInTheDocument();
    expect(credentials.get).toHaveBeenCalledWith({
      publicKey: expect.objectContaining({ challenge: toBytes('AQ'), rpId: 'thelogbook.us', allowCredentials: [] }),
    });
    expect(bodyOf(calls.find((c) => c.url === '/api/portal/passkey/sign-in')!.init)).toEqual({
      credential: {
        id: 'Ag',
        rawId: 'Ag',
        type: 'public-key',
        response: { clientDataJSON: 'Aw', authenticatorData: 'BA', signature: 'BQ', userHandle: 'Bg' },
      },
    });
  });

  it('explains a cancelled request and keeps the password form', async () => {
    const user = userEvent.setup();
    browser({ get: () => Promise.reject(new DOMException('', 'NotAllowedError')) });
    mockApi(answer);
    renderApp('/sign-in');
    await user.click(await screen.findByRole('button', { name: 'Sign in with a passkey' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('cancelled or timed out');
    expect(screen.getByLabelText('Password')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Sign in with a passkey' })).toBeEnabled();
  });
});

describe('account page', () => {
  const OPTIONS = {
    rp: { id: 'thelogbook.us', name: 'The Logbook support' },
    user: { id: 'AQ', name: 'chief@example.org', displayName: 'Dana Ruiz' },
    challenge: 'Ag',
    pubKeyCredParams: [],
    timeout: 1,
    excludeCredentials: [{ id: 'Aw', type: 'public-key' }],
    authenticatorSelection: {},
    attestation: 'none',
  };
  const made = {
    id: 'BA',
    rawId: bytes(4),
    type: 'public-key',
    response: { clientDataJSON: bytes(5), attestationObject: bytes(6) },
  };

  it('is reached from the header, adds a passkey and removes it', async () => {
    const user = userEvent.setup();
    const credentials = browser({ create: () => Promise.resolve(made) });
    const calls = mockApi((url, init) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url.startsWith('/api/portal/tickets')) return { status: 200, body: EMPTY };
      if (url === '/api/portal/passkeys/options') return { status: 200, body: OPTIONS };
      if (url === '/api/portal/passkeys')
        return init.method === 'POST' ? { status: 201, body: PHONE } : { status: 200, body: { passkeys: [] } };
      if (url === '/api/portal/passkeys/7') return { status: 200, body: { ok: true } };
      return undefined;
    });
    renderApp('/tickets');
    await user.click(await screen.findByRole('link', { name: 'Account' }));
    await user.type(await screen.findByLabelText('Name'), 'Phone');
    await user.type(screen.getByLabelText('Your current password'), 'a long password');
    await user.click(screen.getByRole('button', { name: 'Add passkey' }));

    const item = await screen.findByRole('listitem');
    expect(within(item).getByText('Phone')).toBeInTheDocument();
    expect(within(item).getByText(/not used yet/)).toBeInTheDocument();
    expect(screen.getByLabelText('Your current password')).toHaveValue('');
    expect(credentials.create).toHaveBeenCalledWith({
      publicKey: expect.objectContaining({
        challenge: toBytes('Ag'),
        user: { ...OPTIONS.user, id: toBytes('AQ') },
        excludeCredentials: [{ id: toBytes('Aw'), type: 'public-key' }],
      }),
    });
    const posts = calls.filter((c) => c.init.method === 'POST').map((c) => bodyOf(c.init));
    expect(posts).toEqual([
      { password: 'a long password' },
      {
        name: 'Phone',
        credential: {
          id: 'BA',
          rawId: 'BA',
          type: 'public-key',
          response: { clientDataJSON: 'BQ', attestationObject: 'Bg' },
        },
      },
    ]);

    await user.click(screen.getByRole('button', { name: 'Remove Phone' }));
    await waitFor(() => expect(screen.queryByRole('listitem')).not.toBeInTheDocument());
    expect(screen.getByRole('status')).toHaveTextContent('Phone was removed');
  });

  it('shows a wrong password without asking the device', async () => {
    const user = userEvent.setup();
    const credentials = browser({ create: () => Promise.resolve(made) });
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/passkeys') return { status: 200, body: { passkeys: [PHONE] } };
      if (url === '/api/portal/passkeys/options')
        return { status: 400, body: { detail: 'That password is not right.' } };
      return undefined;
    });
    renderApp('/account');
    await user.type(await screen.findByLabelText('Name'), 'Laptop');
    await user.type(screen.getByLabelText('Your current password'), 'wrong');
    await user.click(screen.getByRole('button', { name: 'Add passkey' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('That password is not right.');
    expect(credentials.create).not.toHaveBeenCalled();
  });

  it('lists passkeys but offers no form where the browser has none', async () => {
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/passkeys') return { status: 200, body: { passkeys: [PHONE] } };
      return undefined;
    });
    renderApp('/account');
    expect(await screen.findByText('Phone')).toBeInTheDocument();
    expect(screen.getByText(/can't add passkeys/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Your current password')).not.toBeInTheDocument();
  });
});
