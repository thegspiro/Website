import { useState } from 'react';
import { Link, NavLink, Outlet, useNavigate } from 'react-router';
import { AccountChangedError, useAuth } from './auth';

function tabClass({ isActive }: { isActive: boolean }): string {
  const base = 'inline-flex items-center gap-2 border-b-[3px] py-3 font-semibold no-underline sm:px-3';
  return isActive
    ? `${base} border-link text-link`
    : `${base} border-transparent text-ink-2 hover:border-line-strong hover:text-ink`;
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
      <header className="border-b-[1.5px] border-rule bg-surface">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-3 px-4 pt-3">
          <Link to="/" className="flex min-w-0 items-center gap-2 text-ink no-underline hover:text-ink">
            <img src="/static/img/logo-128.png" alt="" width="40" height="40" />
            <span className="min-w-0">
              <span className="block leading-tight font-extrabold">
                The Logbook {/* Signed in, a phone has no room for the last word. */}
                <span className={me ? 'max-sm:sr-only' : undefined}>support</span>
              </span>
              {me && <span className="block truncate text-sm text-muted">{me.department.name}</span>}
            </span>
          </Link>
          {me && (
            <div className="flex shrink-0 items-center gap-3">
              <Link to="/account" className="flex min-h-11 items-center gap-2 font-semibold no-underline">
                <span
                  aria-hidden="true"
                  className="flex size-9 items-center justify-center rounded-md bg-band text-sm font-bold text-ink"
                >
                  {initials(me.user.name)}
                </span>
                {/* Phones show only the initials; the word stays for screen readers. */}
                <span className="sr-only underline underline-offset-2 sm:not-sr-only">Account</span>
              </Link>
              <button type="button" className="button-secondary px-3 py-1 whitespace-nowrap" onClick={handleSignOut}>
                Sign out
              </button>
            </div>
          )}
        </div>
        {me ? (
          <nav
            aria-label="Portal"
            className="mx-auto mt-1 flex max-w-5xl flex-wrap justify-between gap-x-1 px-4 sm:justify-start sm:px-1"
          >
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
      <footer className="border-t-[1.5px] border-rule py-6 text-sm text-muted">
        <div className="mx-auto max-w-5xl px-4">
          <a href="/">Main site</a> · <a href="/help/">Help</a> · <a href="/contact">Contact</a>
        </div>
      </footer>
    </div>
  );
}
