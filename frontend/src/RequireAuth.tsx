import { Fragment, type ReactNode } from 'react';
import { Navigate, useLocation } from 'react-router';
import { useAuth } from './auth';

export function RequireAuth({ children }: { children: ReactNode }) {
  const { me, loading } = useAuth();
  const location = useLocation();
  if (loading) {
    return <p role="status">Loading…</p>;
  }
  if (!me) {
    return <Navigate to="/sign-in" replace state={{ from: location.pathname }} />;
  }
  // Remount the page when the account changes (for example after another tab
  // signs in as someone else) so it reloads that account's data. Public pages
  // sit outside this, so they keep their state when the session check ends.
  return <Fragment key={me.user.id}>{children}</Fragment>;
}
