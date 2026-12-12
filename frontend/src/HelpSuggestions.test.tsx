import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { bodyOf, ME, mockApi, renderApp } from './test/helpers';

afterEach(() => vi.unstubAllGlobals());

const WAIT = { timeout: 3000 };

describe('help suggestions on a new ticket', () => {
  it('shows matching guides for the draft, opening in a new tab', async () => {
    const user = userEvent.setup();
    const calls = mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/help-suggestions')
        return {
          status: 200,
          body: {
            suggestions: [
              { url: '/help/admin/backups/', title: 'Backups', snippet: 'Run a nightly backup.' },
              { url: 'https://example.com/elsewhere', title: 'Elsewhere', snippet: '' },
            ],
          },
        };
      return undefined;
    });
    renderApp('/tickets/new');
    await user.type(await screen.findByLabelText('Subject'), 'Backup failed');
    const link = await screen.findByRole('link', { name: 'Backups' }, WAIT);
    expect(link).toHaveAttribute('href', '/help/admin/backups/');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.getByText('Run a nightly backup.')).toBeInTheDocument();
    // Only links into /help are shown.
    expect(screen.queryByRole('link', { name: 'Elsewhere' })).not.toBeInTheDocument();
    const asked = calls.filter((c) => c.url === '/api/portal/help-suggestions');
    // Typing is debounced: one request for the finished subject, sent as a POST body.
    expect(asked).toHaveLength(1);
    expect(asked[0]!.init.method).toBe('POST');
    expect(bodyOf(asked[0]!.init)).toEqual({ text: 'Backup failed' });
  });

  it('shows nothing when the API fails, and the form still works', async () => {
    const user = userEvent.setup();
    const calls = mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/help-suggestions') return { status: 429, body: { detail: 'Too many requests.' } };
      return undefined;
    });
    renderApp('/tickets/new');
    await user.type(await screen.findByLabelText('Subject'), 'Printer jams');
    await waitFor(() => expect(calls.some((c) => c.url === '/api/portal/help-suggestions')).toBe(true), WAIT);
    expect(screen.queryByText('These guides might help')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled();
  });

  it('never cuts an emoji in half at the length limit', async () => {
    const calls = mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/help-suggestions') return { status: 200, body: { suggestions: [] } };
      return undefined;
    });
    renderApp('/tickets/new');
    const body = await screen.findByLabelText('What do you need help with?');
    fireEvent.change(body, { target: { value: `${'a'.repeat(1999)}🔥🔥 more` } });
    await waitFor(() => expect(calls.some((c) => c.url === '/api/portal/help-suggestions')).toBe(true), WAIT);
    const sent = bodyOf(calls.find((c) => c.url === '/api/portal/help-suggestions')!.init) as { text: string };
    // Subject is empty, so the draft starts with the body.
    expect(sent.text).toBe(`${'a'.repeat(1999)}🔥`);
    expect(Array.from(sent.text)).toHaveLength(2000);
  });

  it('does not ask for very short drafts', async () => {
    const user = userEvent.setup();
    const calls = mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      return undefined;
    });
    renderApp('/tickets/new');
    await user.type(await screen.findByLabelText('Subject'), 'Hi');
    await new Promise((resolve) => setTimeout(resolve, 900));
    expect(calls.some((c) => c.url === '/api/portal/help-suggestions')).toBe(false);
  });
});
