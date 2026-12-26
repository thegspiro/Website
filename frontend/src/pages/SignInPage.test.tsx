import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { bodyOf, ME, mockApi, renderApp } from '../test/helpers';

afterEach(() => vi.unstubAllGlobals());

describe('sign-in', () => {
  it('sends signed-out visitors to sign in, then asks for the code', async () => {
    const user = userEvent.setup();
    let signedIn = false;
    const calls = mockApi((url) => {
      if (url === '/api/portal/me') return signedIn ? { status: 200, body: ME } : { status: 401, body: {} };
      if (url === '/api/portal/login') return { status: 200, body: { next: 'code' } };
      if (url === '/api/portal/mfa') {
        signedIn = true;
        return { status: 200, body: ME };
      }
      if (url.startsWith('/api/portal/tickets'))
        return { status: 200, body: { tickets: [], page: 1, has_next: false } };
      return undefined;
    });

    renderApp('/tickets');
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
    await user.type(screen.getByLabelText('Email'), 'chief@example.org');
    await user.type(screen.getByLabelText('Password'), 'a long customer password');
    await user.click(screen.getByRole('button', { name: 'Continue' }));

    await user.type(await screen.findByLabelText('Code from your authenticator app'), '123456');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));

    expect(await screen.findByRole('heading', { name: 'Tickets' })).toBeInTheDocument();
    expect(await screen.findByText(/no tickets yet/i)).toBeInTheDocument();
    const login = calls.find((c) => c.url === '/api/portal/login');
    expect(bodyOf(login!.init)).toEqual({ email: 'chief@example.org', password: 'a long customer password' });
    const mfa = calls.find((c) => c.url === '/api/portal/mfa');
    expect(bodyOf(mfa!.init)).toEqual({ code: '123456' });
  });

  it('shows the server message when the password is wrong', async () => {
    const user = userEvent.setup();
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 401, body: {} };
      if (url === '/api/portal/login') return { status: 401, body: { detail: 'Incorrect email or password.' } };
      return undefined;
    });
    renderApp('/sign-in');
    await user.type(await screen.findByLabelText('Email'), 'chief@example.org');
    await user.type(screen.getByLabelText('Password'), 'wrong password!');
    await user.click(screen.getByRole('button', { name: 'Continue' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Incorrect email or password.');
    expect(screen.queryByLabelText('Code from your authenticator app')).not.toBeInTheDocument();
  });
});
