import { useState } from 'react';
import { Link, NavLink, Outlet, useNavigate } from 'react-router';
import { AccountChangedError, useAuth } from './auth';

function tabClass({ isActive }: { isActive: boolean }): string {
  const base = 'inline-flex items-center gap-2 border-b-[3px] px-2 py-3 font-semibold no-underline sm:px-3';
  return isActive
    ? `${base} border-brand text-brand dark:border-red-300 dark:text-red-200`
    : `${base} border-transparent text-slate-700 hover:border-slate-300 hover:text-slate-900 dark:text-slate-200 dark:hover:text-white`;
}

function TabIcon({ name }: { name: string }) {
  return (
    <svg className="hidden size-4 sm:block" aria-hidden="true" focusable="false">
      <use href={`/static/img/icons.svg#${name}`} />
    </svg>
  );
}

function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? '')
    .join('');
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
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 pt-3">
          <Link to="/" className="flex items-center gap-2 font-bold text-slate-900 no-underline dark:text-white">
            <img src="/static/img/logo-128.png" alt="" width="32" height="32" />
            <span>The Logbook support</span>
          </Link>
          {me && (
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-sm text-slate-700 dark:text-slate-200">{me.department.name}</span>
              <Link to="/account" className="flex items-center gap-2 font-semibold no-underline">
                <span
                  aria-hidden="true"
                  className="flex size-9 items-center justify-center rounded-full bg-red-50 text-sm font-extrabold text-brand-dark dark:bg-red-950 dark:text-red-100"
                >
                  {initials(me.user.name)}
                </span>
                <span className="underline underline-offset-2">Account</span>
              </Link>
              <button type="button" className="button-secondary py-1" onClick={handleSignOut}>
                Sign out
              </button>
            </div>
          )}
        </div>
        {me ? (
          <nav aria-label="Portal" className="mx-auto mt-1 flex max-w-5xl flex-wrap gap-1 px-2 sm:px-1">
            <NavLink to="/" end className={tabClass}>
              <TabIcon name="layout-dashboard" />
              Home
            </NavLink>
            <NavLink to="/tickets" className={tabClass}>
              <TabIcon name="ticket" />
              Tickets
            </NavLink>
            <NavLink to="/quotes" className={tabClass}>
              <TabIcon name="file-text" />
              Quotes
            </NavLink>
            <NavLink to="/department" className={tabClass}>
              <TabIcon name="building-2" />
              Department
            </NavLink>
          </nav>
        ) : (
          <div className="h-3" />
        )}
      </header>
      <main id="main" className="mx-auto w-full max-w-5xl flex-1 px-4 py-8">
        {signOutError && (
          <div className="alert" role="alert">
            {signOutError}
          </div>
        )}
        <Outlet />
      </main>
      <footer className="border-t border-slate-200 py-6 text-sm text-slate-600 dark:border-slate-800 dark:text-slate-300">
        <div className="mx-auto max-w-5xl px-4">
          <a href="/">Main site</a> · <a href="/help/">Help</a> · <a href="/contact">Contact</a>
        </div>
      </footer>
    </div>
  );
}
