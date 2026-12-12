import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ME, mockApi, renderApp } from './test/helpers';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const DEPARTMENT = {
  department: { name: 'Oakville Fire Department', department_type: 'volunteer', location: '', hosting: 'unraid' },
  plan: { name: '', renews_on: null, minutes_bought: 0, minutes_used: 0 },
  contacts: [],
};

function serve(me: typeof ME, exportAnswer: { status: number; body: unknown }) {
  return mockApi((url, init) => {
    if (url === '/api/portal/me') return { status: 200, body: me };
    if (url === '/api/portal/department') return { status: 200, body: DEPARTMENT };
    if (url === '/api/portal/department/export' && init.method === 'POST') return exportAnswer;
    return undefined;
  });
}

function stubDownloads() {
  const created = vi.fn((blob: Blob) => {
    void blob;
    return 'blob:export';
  });
  const revoked = vi.fn();
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: created, revokeObjectURL: revoked }));
  const clicks: HTMLAnchorElement[] = [];
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    clicks.push(this);
  });
  return { created, revoked, clicks };
}

describe('department data export', () => {
  it('lets the primary contact download the department as a JSON file', async () => {
    const user = userEvent.setup();
    const { created, revoked, clicks } = stubDownloads();
    const calls = serve(ME, {
      status: 200,
      body: { format: 1, exported_at: '2026-12-12T15:00:00Z', tickets: [] },
    });
    renderApp('/department');
    await user.click(await screen.findByRole('button', { name: 'Download your data' }));
    expect(await screen.findByText('Downloaded.')).toBeInTheDocument();
    const post = calls.find((c) => c.url === '/api/portal/department/export')!;
    expect(new Headers(post.init.headers).get('X-CSRF-Token')).toBe('csrf-123');
    expect(clicks).toHaveLength(1);
    expect(clicks[0]!.download).toBe('department-export-2026-12-12.json');
    const blob = created.mock.calls[0]![0];
    expect(JSON.parse(await blob.text())).toEqual({ format: 1, exported_at: '2026-12-12T15:00:00Z', tickets: [] });
    expect(revoked).toHaveBeenCalledWith('blob:export');
  });

  it('shows why a download was refused', async () => {
    const user = userEvent.setup();
    stubDownloads();
    serve(ME, { status: 429, body: { detail: 'Too many requests. Try again later.' } });
    renderApp('/department');
    await user.click(await screen.findByRole('button', { name: 'Download your data' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Too many requests. Try again later.');
  });

  it('is not offered to other contacts', async () => {
    serve({ ...ME, user: { ...ME.user, is_primary: false } }, { status: 403, body: {} });
    renderApp('/department');
    expect(await screen.findByRole('heading', { name: 'Oakville Fire Department' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Download your data' })).not.toBeInTheDocument();
  });
});
