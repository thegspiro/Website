import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { bodyOf, ME, mockApi, renderApp } from '../test/helpers';

afterEach(() => vi.unstubAllGlobals());

function ticket(status: string, messages: { id: number; body: string; author_type: string; author_name: string }[]) {
  return {
    ticket: {
      id: 7,
      subject: 'Backups',
      status,
      created_at: '2026-12-11T10:00:00Z',
      last_activity_at: '2026-12-11T10:00:00Z',
    },
    messages: messages.map((m) => ({ ...m, created_at: '2026-12-11T10:00:00Z' })),
  };
}

describe('ticket page', () => {
  it('shows messages as plain text and sends a reply with the CSRF token', async () => {
    const user = userEvent.setup();
    let replied = false;
    const calls = mockApi((url, init) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/tickets/7/messages' && init.method === 'POST') {
        replied = true;
        return { status: 201, body: { id: 3, status: 'waiting_on_us' } };
      }
      if (url === '/api/portal/tickets/7') {
        const messages = [
          { id: 1, body: '<img src=x onerror=alert(1)>', author_type: 'customer', author_name: 'Dana Ruiz' },
          { id: 2, body: 'Use mysqldump.', author_type: 'admin', author_name: 'The Logbook support' },
        ];
        if (replied) messages.push({ id: 3, body: 'Thanks!', author_type: 'customer', author_name: 'Dana Ruiz' });
        return { status: 200, body: ticket(replied ? 'waiting_on_us' : 'waiting_on_customer', messages) };
      }
      return undefined;
    });

    const { container } = renderApp('/tickets/7');
    expect(await screen.findByRole('heading', { name: 'Backups' })).toBeInTheDocument();
    expect(screen.getByText('Waiting on you')).toBeInTheDocument();
    expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeInTheDocument();
    expect(container.querySelector('img[src="x"]')).toBeNull();

    await user.type(screen.getByLabelText('Add a reply'), 'Thanks!');
    await user.click(screen.getByRole('button', { name: 'Send reply' }));
    const conversation = await screen.findByRole('list', { name: 'Conversation' });
    expect(await within(conversation).findByText('Thanks!')).toBeInTheDocument();
    expect(screen.getByText('With support')).toBeInTheDocument();

    const post = calls.find((c) => c.init.method === 'POST')!;
    expect(bodyOf(post.init)).toEqual({ body: 'Thanks!' });
    expect((post.init.headers as Record<string, string>)['X-CSRF-Token']).toBe('csrf-123');
  });

  it('offers a new ticket instead of a reply when closed', async () => {
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/tickets/7')
        return {
          status: 200,
          body: ticket('closed', [{ id: 1, body: 'Hi', author_type: 'customer', author_name: 'Dana Ruiz' }]),
        };
      return undefined;
    });
    renderApp('/tickets/7');
    expect(await screen.findByText(/This ticket is closed/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Add a reply')).not.toBeInTheDocument();
  });
});
