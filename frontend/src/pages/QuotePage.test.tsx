import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { bodyOf, ME, mockApi, renderApp } from '../test/helpers';

afterEach(() => vi.unstubAllGlobals());

const QUOTE = {
  quote: {
    id: 4,
    title: 'Install and first year',
    status: 'sent',
    total_cents: 155000,
    valid_until: '2027-01-31',
    expired: false,
    sent_at: '2026-12-12T10:00:00Z',
    decided_at: null,
    note: 'Thanks for asking.',
    version: 'v1',
  },
  items: [
    {
      description: 'Remote install',
      kind: 'service',
      billing: 'once',
      quantity: '1',
      unit_cents: 60000,
      line_cents: 60000,
    },
    {
      description: 'Prepaid support',
      kind: 'hours',
      billing: 'once',
      quantity: '10',
      unit_cents: 9500,
      line_cents: 95000,
    },
  ],
};

describe('quotes', () => {
  it('lists quotes with their state', async () => {
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/quotes')
        return {
          status: 200,
          body: {
            quotes: [
              { ...QUOTE.quote, id: 5, title: 'Old offer', expired: true },
              { ...QUOTE.quote, status: 'accepted' },
            ],
          },
        };
      return undefined;
    });
    renderApp('/quotes');
    expect(await screen.findByRole('link', { name: 'Old offer' })).toHaveAttribute('href', '/quotes/5');
    expect(screen.getByText('Expired')).toBeInTheDocument();
    expect(screen.getByText('Accepted')).toBeInTheDocument();
  });

  it('gives the unit price beside the quantity where the Unit price column is hidden', async () => {
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/quotes/4') return { status: 200, body: QUOTE };
      return undefined;
    });
    renderApp('/quotes/4');
    const row = (await screen.findByText('Remote install')).closest('tr') as HTMLElement;
    const [, quantity, unitPrice, amount] = within(row).getAllByRole('cell', { hidden: true });
    expect(quantity).toHaveTextContent('1 × $600.00');
    expect(within(quantity as HTMLElement).getByText(/× \$600\.00/)).toHaveClass('sm:hidden');
    expect(unitPrice).toHaveClass('hidden', 'sm:table-cell');
    expect(amount).toHaveTextContent('$600.00');
  });

  it('accepts a quote after confirming, sending the version that was shown', async () => {
    const user = userEvent.setup();
    let answered = false;
    const calls = mockApi((url, init) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/quotes/4/decision' && init.method === 'POST') {
        answered = true;
        return { status: 200, body: { status: 'accepted', minutes_added: 600 } };
      }
      if (url === '/api/portal/quotes/4')
        return {
          status: 200,
          body: answered ? { ...QUOTE, quote: { ...QUOTE.quote, status: 'accepted' } } : QUOTE,
        };
      return undefined;
    });
    renderApp('/quotes/4');
    expect(await screen.findByText('$1,550.00')).toBeInTheDocument();
    expect(screen.getByText(/Accepting adds 10 h/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Accept quote' }));
    expect(screen.getByText(/Accept this quote for \$1,550.00/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Yes, accept' }));
    expect(await screen.findByText(/10 h of support time was added/)).toBeInTheDocument();
    const post = calls.find((c) => c.init.method === 'POST');
    expect(post && bodyOf(post.init)).toEqual({ decision: 'accept', version: 'v1' });
    expect(screen.queryByRole('button', { name: 'Accept quote' })).not.toBeInTheDocument();
  });

  it('says what is paid again each month and year', async () => {
    const user = userEvent.setup();
    const items = [
      { ...QUOTE.items[0], billing: 'monthly', unit_cents: 5000, line_cents: 5000 },
      { ...QUOTE.items[0], billing: 'yearly', unit_cents: 90000, line_cents: 90000 },
    ];
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/quotes/4') return { status: 200, body: { ...QUOTE, items } };
      return undefined;
    });
    renderApp('/quotes/4');
    expect(await screen.findByText('Total to start')).toBeInTheDocument();
    expect(screen.getByText('Then $50.00 a month and $900.00 a year.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Accept quote' }));
    expect(screen.getByText(/to start, then \$50.00 a month and \$900.00 a year, on behalf/)).toBeInTheDocument();
  });

  it('shows why an answer was refused', async () => {
    const user = userEvent.setup();
    mockApi((url, init) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/quotes/4/decision' && init.method === 'POST')
        return { status: 409, body: { detail: 'This quote changed. Reload it before answering.' } };
      if (url === '/api/portal/quotes/4') return { status: 200, body: QUOTE };
      return undefined;
    });
    renderApp('/quotes/4');
    await user.click(await screen.findByRole('button', { name: 'Decline' }));
    await user.click(screen.getByRole('button', { name: 'Yes, decline' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('This quote changed');
  });

  it('sends why a quote was declined, if they say', async () => {
    const user = userEvent.setup();
    const calls = mockApi((url, init) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/quotes/4/decision' && init.method === 'POST')
        return { status: 200, body: { status: 'declined', minutes_added: 0 } };
      if (url === '/api/portal/quotes/4') return { status: 200, body: QUOTE };
      return undefined;
    });
    renderApp('/quotes/4');
    await user.click(await screen.findByRole('button', { name: 'Decline' }));
    await user.selectOptions(screen.getByLabelText(/Why\?/), 'It wasn’t approved');
    await user.type(screen.getByLabelText(/Anything we should know/), 'Try us in July');
    await user.click(screen.getByRole('button', { name: 'Yes, decline' }));
    expect(await screen.findByText(/You declined this quote/)).toBeInTheDocument();
    const post = calls.find((c) => c.init.method === 'POST');
    expect(post && bodyOf(post.init)).toEqual({
      decision: 'decline',
      version: 'v1',
      reason: 'approval',
      comment: 'Try us in July',
    });
  });

  it('offers no buttons on an expired quote', async () => {
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/quotes/4')
        return { status: 200, body: { ...QUOTE, quote: { ...QUOTE.quote, expired: true } } };
      return undefined;
    });
    renderApp('/quotes/4');
    expect(await screen.findByText(/This quote has expired/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Accept quote' })).not.toBeInTheDocument();
  });
});
