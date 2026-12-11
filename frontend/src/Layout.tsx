import { useState } from 'react';
import { Link, NavLink, Outlet, useNavigate } from 'react-router';
import { AccountChangedError, useAuth } from './auth';

function navClass({ isActive }: { isActive: boolean }): string {
  return isActive
    ? 'font-semibold text-slate-900 no-underline dark:text-white'
    : 'text-slate-700 no-underline hover:text-brand dark:text-slate-200';
}

export function Layout() {
  const { me, signOut } = useAuth();
  const navigate = useNavigate();
  const [signOutError, setSignOutError] = useState('');

  async function handleSignOut() {
    setSignOutError('');
    try {
      await signOut();
    } catch (err) {
      setSignOutError(
        err instanceof AccountChangedError
          ? `This browser was signed in as ${err.me.user.name} (${err.me.department.name}) in another tab, so this page now shows that account. We could not sign it out; try again.`
          : 'We could not sign you out. Check your connection and try again.'
      );
      return;
    }
    navigate('/sign-in', { replace: true });
  }

  return (
    <div className="flex min-h-screen flex-col">
      <header className="border-b border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <Link to="/" className="flex items-center gap-2 font-bold text-slate-900 no-underline dark:text-white">
            <img src="/static/img/logo-128.png" alt="" width="32" height="32" />
            <span>The Logbook support</span>
          </Link>
          {me && (
            <nav aria-label="Portal" className="flex flex-wrap items-center gap-4">
              <NavLink to="/tickets" className={navClass}>
                Tickets
              </NavLink>
              <NavLink to="/department" className={navClass}>
                {me.department.name}
              </NavLink>
              <button type="button" className="button-secondary py-1" onClick={handleSignOut}>
                Sign out
              </button>
            </nav>
          )}
        </div>
      </header>
      <main id="main" className="mx-auto w-full max-w-5xl flex-1 px-4 py-8">
        {signOutError && (
          <div className="alert" role="alert">
            {signOutError}
          </div>
        )}
        {/* Remount the page when the account changes so it reloads that account's data. */}
        <Outlet key={me?.user.id ?? 0} />
      </main>
      <footer className="border-t border-slate-200 py-6 text-sm text-slate-600 dark:border-slate-800 dark:text-slate-300">
        <div className="mx-auto max-w-5xl px-4">
          <a href="/">thelogbook.us</a> · <a href="/help/">Help</a> · <a href="/contact">Contact</a>
        </div>
      </footer>
    </div>
  );
}
