import { screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ME, mockApi, renderApp } from '../test/helpers';

afterEach(() => vi.unstubAllGlobals());

function ticket(id: number, subject: string, status: string) {
  return { id, subject, status, created_at: '2026-12-11T10:00:00Z', last_activity_at: '2026-12-11T10:00:00Z' };
}

const DEPARTMENT = {
  department: { name: 'Oakville Fire Department', department_type: 'Fire', location: '', hosting: '' },
  plan: { name: 'Support', renews_on: '2027-01-01', minutes_bought: 600, minutes_used: 75 },
  contacts: [],
};

const QUOTES = {
  quotes: [
    { id: 4, title: 'Install help', status: 'sent', total_cents: 50000, valid_until: null, expired: false },
    { id: 5, title: 'Old quote', status: 'sent', total_cents: 100, valid_until: null, expired: true },
    { id: 6, title: 'Training', status: 'accepted', total_cents: 100, valid_until: null, expired: false },
  ],
};

function routes(overrides: Record<string, { status: number; body: unknown }> = {}) {
  return mockApi((url) => {
    if (url in overrides) return overrides[url];
    if (url === '/api/portal/me') return { status: 200, body: ME };
    if (url === '/api/portal/department') return { status: 200, body: DEPARTMENT };
    if (url === '/api/portal/quotes') return { status: 200, body: QUOTES };
    if (url === '/api/portal/tickets?page=1')
      return {
        status: 200,
        body: {
          tickets: [
            ticket(1, 'Help upgrading', 'waiting_on_customer'),
            ticket(2, 'Second station', 'waiting_on_us'),
            ticket(3, 'Import records', 'resolved'),
          ],
          page: 1,
          has_next: false,
        },
      };
    return undefined;
  });
}

describe('home', () => {
  it('is the first page after sign-in and sums up hours, tickets and quotes', async () => {
    routes();
    renderApp('/');
    expect(await screen.findByRole('heading', { name: 'Here’s where things stand' })).toBeInTheDocument();
    expect(screen.getByText('Hello, Dana')).toBeInTheDocument();

    const hours = await screen.findByRole('region', { name: 'Support hours' });
    expect(within(hours).getByText('8.75 h')).toBeInTheDocument();
    expect(within(hours).getByText('of 10 h')).toBeInTheDocument();
    expect(within(hours).getByText('Renews 2027-01-01')).toBeInTheDocument();

    const open = screen.getByRole('region', { name: 'Open tickets' });
    expect(within(open).getByText('2')).toBeInTheDocument();
    expect(within(open).getByText('1 waiting on you')).toBeInTheDocument();

    // Only quotes still open for an answer count: not expired, not decided.
    const quotes = screen.getByRole('region', { name: 'Quotes' });
    expect(within(quotes).getByText('1')).toBeInTheDocument();
    expect(within(quotes).getByRole('link', { name: 'Review “Install help”' })).toHaveAttribute('href', '/quotes/4');

    const recent = screen.getByRole('region', { name: 'Recent tickets' });
    expect(within(recent).getByRole('link', { name: 'Help upgrading' })).toHaveAttribute('href', '/tickets/1');
    expect(within(recent).getByText('Waiting on you')).toBeInTheDocument();
    expect(within(recent).getByText('Resolved')).toBeInTheDocument();

    expect(screen.getByRole('link', { name: 'Home' })).toHaveAttribute('aria-current', 'page');
  });

  it('says when the count may be higher and when there are no prepaid hours', async () => {
    routes({
      '/api/portal/department': {
        status: 200,
        body: { ...DEPARTMENT, plan: { name: '', renews_on: null, minutes_bought: 0, minutes_used: 0 } },
      },
      '/api/portal/tickets?page=1': {
        status: 200,
        body: { tickets: [ticket(1, 'Help upgrading', 'new')], page: 1, has_next: true },
      },
      '/api/portal/quotes': { status: 200, body: { quotes: [] } },
    });
    renderApp('/');
    const open = await screen.findByRole('region', { name: 'Open tickets' });
    expect(within(open).getByText('1+')).toBeInTheDocument();
    // Older tickets are not loaded, so Home must not give an all-clear.
    expect(within(open).queryByText('Nothing waiting on you')).not.toBeInTheDocument();
    expect(within(open).getByText('None waiting on you in your 1 latest tickets')).toBeInTheDocument();
    expect(screen.getByText('No prepaid hours.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'See all quotes' })).toHaveAttribute('href', '/quotes');
  });

  it('marks the waiting count as a lower bound when there are older tickets', async () => {
    routes({
      '/api/portal/tickets?page=1': {
        status: 200,
        body: { tickets: [ticket(1, 'Help upgrading', 'waiting_on_customer')], page: 1, has_next: true },
      },
    });
    renderApp('/');
    const open = await screen.findByRole('region', { name: 'Open tickets' });
    expect(within(open).getByText('1+ waiting on you')).toBeInTheDocument();
  });

  it('shows the error when the summary cannot load', async () => {
    routes({ '/api/portal/quotes': { status: 500, body: { detail: 'Something went wrong on our side.' } } });
    renderApp('/');
    expect(await screen.findByRole('alert')).toHaveTextContent('Something went wrong on our side.');
  });
});
