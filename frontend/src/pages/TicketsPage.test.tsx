import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { bodyOf, ME, mockApi, renderApp } from '../test/helpers';

afterEach(() => vi.unstubAllGlobals());

describe('tickets', () => {
  it('lists tickets with customer-facing status names and pages', async () => {
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/tickets?page=1')
        return {
          status: 200,
          body: {
            tickets: [
              {
                id: 3,
                subject: 'Upgrade help',
                status: 'new',
                created_at: '2026-12-11T10:00:00Z',
                last_activity_at: '2026-12-11T10:00:00Z',
              },
            ],
            page: 1,
            has_next: true,
          },
        };
      return undefined;
    });
    renderApp('/tickets');
    expect(await screen.findByRole('link', { name: 'Upgrade help' })).toHaveAttribute('href', '/tickets/3');
    expect(screen.getByText('Received')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Older tickets' })).toHaveAttribute('href', '/tickets?page=2');
  });

  it('opens a ticket and goes to it', async () => {
    const user = userEvent.setup();
    const calls = mockApi((url, init) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/tickets' && init.method === 'POST') return { status: 201, body: { id: 9 } };
      if (url === '/api/portal/tickets/9')
        return {
          status: 200,
          body: {
            ticket: {
              id: 9,
              subject: 'Printer',
              status: 'new',
              created_at: '2026-12-11T10:00:00Z',
              last_activity_at: '2026-12-11T10:00:00Z',
            },
            messages: [],
          },
        };
      return undefined;
    });
    renderApp('/tickets/new');
    await user.type(await screen.findByLabelText('Subject'), 'Printer');
    await user.type(screen.getByLabelText('What do you need help with?'), 'It jams.');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    expect(await screen.findByRole('heading', { name: 'Printer' })).toBeInTheDocument();
    const post = calls.find((c) => c.url === '/api/portal/tickets' && c.init.method === 'POST')!;
    expect(bodyOf(post.init)).toEqual({ subject: 'Printer', body: 'It jams.' });
  });
});
