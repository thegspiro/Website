import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { api, ApiError, setCsrfToken, type Me } from './api';

interface AuthState {
  me: Me | null;
  loading: boolean;
  signedIn: (me: Me) => void;
  signOut: () => Promise<void>;
}

/** Sign-out failed and the browser is now signed in to a different account. */
export class AccountChangedError extends Error {
  readonly me: Me;

  constructor(me: Me) {
    super('Signed in to another account');
    this.name = 'AccountChangedError';
    this.me = me;
  }
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    api<Me>('/me')
      .then((data) => {
        if (!active) return;
        setCsrfToken(data.csrf_token);
        setMe(data);
      })
      .catch((err: unknown) => {
        if (!(err instanceof ApiError) || err.status !== 401) console.error('portal: /me failed', err);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const signedIn = useCallback((data: Me) => {
    setCsrfToken(data.csrf_token);
    setMe(data);
  }, []);

  // Only report signed out once the server has ended the session. Signing in
  // again in another tab replaces the session and its CSRF token, so a 403
  // here means this tab's token is stale: fetch the current session and retry
  // with its token for that one call. If the retry fails, the browser is still
  // signed in to the current session, so the tab switches to it rather than
  // keep showing an account its writes no longer go to. A 401 means the
  // session is already gone. Anything else leaves the user signed in and is
  // passed to the caller to show.
  const signOut = useCallback(async () => {
    try {
      await api('/logout', { method: 'POST' });
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      if (err.status === 403) {
        let current: Me | null = null;
        try {
          current = await api<Me>('/me');
          await api('/logout', { method: 'POST', csrfToken: current.csrf_token });
        } catch (retryErr) {
          if (!(retryErr instanceof ApiError) || retryErr.status !== 401) {
            if (current) {
              setCsrfToken(current.csrf_token);
              setMe(current);
              if (current.user.id !== me?.user.id) throw new AccountChangedError(current);
            }
            throw retryErr;
          }
        }
      } else if (err.status !== 401) {
        throw err;
      }
    }
    setCsrfToken('');
    setMe(null);
  }, [me]);

  const value = useMemo(() => ({ me, loading, signedIn, signOut }), [me, loading, signedIn, signOut]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const value = useContext(AuthContext);
  if (!value) throw new Error('useAuth must be used inside AuthProvider');
  return value;
}
