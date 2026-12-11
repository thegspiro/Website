import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { api, ApiError, setCsrfToken, type Me } from './api';

interface AuthState {
  me: Me | null;
  loading: boolean;
  signedIn: (me: Me) => void;
  signOut: () => Promise<void>;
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

  const signOut = useCallback(async () => {
    try {
      await api('/logout', { method: 'POST' });
    } finally {
      setCsrfToken('');
      setMe(null);
    }
  }, []);

  const value = useMemo(() => ({ me, loading, signedIn, signOut }), [me, loading, signedIn, signOut]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const value = useContext(AuthContext);
  if (!value) throw new Error('useAuth must be used inside AuthProvider');
  return value;
}
