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

  it('lets a resolved ticket be rated, and changes the rating', async () => {
    const user = userEvent.setup();
    const calls = mockApi((url, init) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/tickets/7/rating' && init.method === 'PUT') {
        const sent = bodyOf(init) as { score: number; comment: string };
        return { status: 200, body: { rating: { score: sent.score, comment: sent.comment.trim() } } };
      }
      if (url === '/api/portal/tickets/7')
        return {
          status: 200,
          body: {
            ...ticket('resolved', [{ id: 1, body: 'Hi', author_type: 'customer', author_name: 'Dana Ruiz' }]),
            rating: null,
          },
        };
      return undefined;
    });
    renderApp('/tickets/7');
    expect(await screen.findByRole('heading', { name: 'How did we do?' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Send rating' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Choose a rating first.');
    expect(calls.some((c) => c.init.method === 'PUT')).toBe(false);

    await user.click(screen.getByRole('radio', { name: 'Excellent' }));
    await user.type(screen.getByLabelText(/Anything to add/), 'Fast fix ');
    await user.click(screen.getByRole('button', { name: 'Send rating' }));
    expect(await screen.findByText('Thank you. Your rating is saved.')).toBeInTheDocument();
    const put = calls.find((c) => c.init.method === 'PUT')!;
    expect(bodyOf(put.init)).toEqual({ score: 5, comment: 'Fast fix ' });
    expect((put.init.headers as Record<string, string>)['X-CSRF-Token']).toBe('csrf-123');
    expect(screen.getByRole('button', { name: 'Update rating' })).toBeInTheDocument();
  });

  it('shows the saved rating and no form while the ticket is open', async () => {
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/tickets/7')
        return {
          status: 200,
          body: {
            ...ticket('closed', [{ id: 1, body: 'Hi', author_type: 'customer', author_name: 'Dana Ruiz' }]),
            rating: { score: 2, comment: 'Slow' },
          },
        };
      return undefined;
    });
    renderApp('/tickets/7');
    expect(await screen.findByRole('radio', { name: 'Poor' })).toBeChecked();
    expect(screen.getByLabelText(/Anything to add/)).toHaveValue('Slow');
    expect(screen.getByRole('button', { name: 'Update rating' })).toBeInTheDocument();
  });

  it('does not offer a rating on an open ticket', async () => {
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/tickets/7')
        return {
          status: 200,
          body: ticket('waiting_on_us', [{ id: 1, body: 'Hi', author_type: 'customer', author_name: 'Dana Ruiz' }]),
        };
      return undefined;
    });
    renderApp('/tickets/7');
    expect(await screen.findByLabelText('Add a reply')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'How did we do?' })).not.toBeInTheDocument();
  });
});
