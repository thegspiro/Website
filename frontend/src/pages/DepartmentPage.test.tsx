import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ME, mockApi, renderApp } from '../test/helpers';
import { hoursText } from './DepartmentPage';

afterEach(() => vi.unstubAllGlobals());

const DEPARTMENT = {
  department: {
    name: 'Oakville Fire Department',
    department_type: 'volunteer',
    location: 'Oakville',
    hosting: 'unraid',
  },
  contacts: [{ id: 1, name: 'Dana Ruiz', role: 'Chief', email: 'chief@example.org', phone: '', is_primary: true }],
};

function serve(plan: unknown) {
  mockApi((url) => {
    if (url === '/api/portal/me') return { status: 200, body: ME };
    if (url === '/api/portal/department') return { status: 200, body: { ...DEPARTMENT, plan } };
    return undefined;
  });
}

describe('department page', () => {
  it('formats hours like the admin pages', () => {
    expect(hoursText(60)).toBe('1 h');
    expect(hoursText(90)).toBe('1.5 h');
    expect(hoursText(20)).toBe('0.33 h');
    expect(hoursText(0)).toBe('0 h');
  });

  it('shows the plan and the hours left', async () => {
    serve({ name: 'Standard monthly', renews_on: '2027-06-01', minutes_bought: 600, minutes_used: 90 });
    renderApp('/department');
    expect(await screen.findByText('8.5 h left')).toBeInTheDocument();
    expect(screen.getByText('Standard monthly')).toBeInTheDocument();
    expect(screen.getByText('2027-06-01')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: '1.5 h used of 10 h' })).toBeInTheDocument();
  });

  it('never shows negative hours when more time was used than bought', async () => {
    serve({ name: '', renews_on: null, minutes_bought: 60, minutes_used: 120 });
    renderApp('/department');
    expect(await screen.findByText('0 h left')).toBeInTheDocument();
    expect(screen.getByText('None on file')).toBeInTheDocument();
  });

  it('explains when no hours were bought', async () => {
    serve({ name: '', renews_on: null, minutes_bought: 0, minutes_used: 0 });
    renderApp('/department');
    expect(await screen.findByText(/No prepaid support hours/)).toBeInTheDocument();
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });
});
