import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, ApiError, setCsrfToken } from './api';

function stubFetch(status: number, body: unknown) {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

afterEach(() => {
  setCsrfToken('');
  vi.unstubAllGlobals();
});

describe('api', () => {
  it('marks every call as coming from the portal', async () => {
    const fetchMock = stubFetch(200, { ok: true });
    await api('/me');
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/portal/me');
    expect(init.credentials).toBe('same-origin');
    expect((init.headers as Record<string, string>)['X-Requested-With']).toBe('logbook-portal');
    expect((init.headers as Record<string, string>)['X-CSRF-Token']).toBeUndefined();
    expect(init.body).toBeUndefined();
  });

  it('sends JSON and the CSRF token on writes', async () => {
    const fetchMock = stubFetch(201, { id: 4 });
    setCsrfToken('token-1');
    await api('/tickets', { method: 'POST', body: { subject: 'Hi' } });
    const init = (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1];
    const headers = init.headers as Record<string, string>;
    expect(headers['Content-Type']).toBe('application/json');
    expect(headers['X-CSRF-Token']).toBe('token-1');
    expect(init.body).toBe('{"subject":"Hi"}');
  });

  it('turns error answers into ApiError with the server message', async () => {
    stubFetch(409, { detail: 'This ticket is closed.' });
    await expect(api('/tickets/1/messages', { method: 'POST', body: {} })).rejects.toMatchObject({
      status: 409,
      message: 'This ticket is closed.',
    });
  });

  it('reports a network failure plainly', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new TypeError('Failed to fetch');
      })
    );
    const err = await api('/me').catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(0);
  });
});
