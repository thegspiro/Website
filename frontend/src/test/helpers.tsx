import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { vi } from 'vitest';
import { App } from '../App';
import { AuthProvider } from '../auth';
import { setCsrfToken } from '../api';

export type Route = (url: string, init: RequestInit) => { status: number; body: unknown } | undefined;

export const ME = {
  user: { id: 1, name: 'Dana Ruiz', email: 'chief@example.org', role: 'Chief', is_primary: true },
  department: { id: 1, name: 'Oakville Fire Department' },
  csrf_token: 'csrf-123',
};

/** Replace fetch with a router of canned API answers; unknown calls fail the test. */
export function mockApi(route: Route) {
  const calls: { url: string; init: RequestInit }[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = String(input);
    calls.push({ url, init });
    const answer = route(url, init);
    if (!answer) throw new Error(`unexpected request ${init.method ?? 'GET'} ${url}`);
    return new Response(JSON.stringify(answer.body), {
      status: answer.status,
      headers: { 'Content-Type': 'application/json' },
    });
  });
  vi.stubGlobal('fetch', fetchMock);
  return calls;
}

export function renderApp(path: string) {
  setCsrfToken('');
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>
  );
}

export function bodyOf(init: RequestInit): unknown {
  return JSON.parse(String(init.body));
}
