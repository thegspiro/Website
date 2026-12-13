import { useEffect, useState, type ReactNode } from 'react';
import { Link } from 'react-router';
import { api, ApiError, type DepartmentInfo, type QuoteSummary, type TicketSummary } from '../api';
import { useAuth } from '../auth';
import { TicketList } from '../TicketRow';
import { hoursText } from './DepartmentPage';

interface TicketPage {
  tickets: TicketSummary[];
  page: number;
  has_next: boolean;
}

interface Summary {
  department: DepartmentInfo;
  tickets: TicketPage;
  quotes: QuoteSummary[];
}

const RECENT = 5;

function isOpen(ticket: TicketSummary): boolean {
  return ticket.status !== 'resolved' && ticket.status !== 'closed';
}

/** A ring that fills with the hours used. SVG attributes, not styles: the
 *  portal's CSP allows no inline styles. */
function HoursRing({ used, bought }: { used: number; bought: number }) {
  const share = bought > 0 ? Math.min(1, Math.max(0, used / bought)) : 0;
  const leftShare = 1 - share;
  const tone =
    used > bought ? 'stroke-red-800' : leftShare < 0.2 ? 'stroke-amber-600' : 'stroke-green-700 dark:stroke-green-400';
  // r = 15.9155 makes the circumference 100, so the dash is a percentage.
  return (
    <svg viewBox="0 0 36 36" className="size-20 shrink-0" aria-hidden="true">
      <circle
        cx="18"
        cy="18"
        r="15.9155"
        fill="none"
        strokeWidth="4"
        className="stroke-slate-200 dark:stroke-slate-700"
      />
      {leftShare > 0 && (
        <circle
          cx="18"
          cy="18"
          r="15.9155"
          fill="none"
          strokeWidth="4"
          strokeLinecap="round"
          strokeDasharray={`${(leftShare * 100).toFixed(1)} 100`}
          transform="rotate(-90 18 18)"
          className={tone}
        />
      )}
    </svg>
  );
}

function Tile({ label, children }: { label: string; children: ReactNode }) {
  return (
    <section aria-label={label} className="card flex items-center gap-5 rounded-2xl shadow-sm">
      {children}
    </section>
  );
}

export function HomePage() {
  const { me } = useAuth();
  const [data, setData] = useState<Summary | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    Promise.all([
      api<DepartmentInfo>('/department'),
      api<TicketPage>('/tickets?page=1'),
      api<{ quotes: QuoteSummary[] }>('/quotes'),
    ])
      .then(([department, tickets, quotes]) => {
        if (active) setData({ department, tickets, quotes: quotes.quotes });
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof ApiError ? err.message : 'Could not load your summary.');
      });
    return () => {
      active = false;
    };
  }, []);

  const firstName = me?.user.name.split(' ')[0] ?? '';
  const open = data ? data.tickets.tickets.filter(isOpen) : [];
  // Only the first page of tickets is loaded; say "or more" when there may be others.
  const more = data?.tickets.has_next ? '+' : '';
  const waitingOnYou = open.filter((t) => t.status === 'waiting_on_customer').length;
  const toAnswer = data ? data.quotes.filter((q) => q.status === 'sent' && !q.expired) : [];
  const plan = data?.department.plan;

  return (
    <div>
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          {firstName && <p className="hint">Hello, {firstName}</p>}
          <h1 className="text-3xl font-bold tracking-tight">Here’s where things stand</h1>
        </div>
        <Link to="/tickets/new" className="button">
          Open a ticket
        </Link>
      </div>
      {error && (
        <div className="alert" role="alert">
          {error}
        </div>
      )}
      {!data && !error && <p role="status">Loading…</p>}
      {data && plan && (
        <>
          <div className="grid gap-5 md:grid-cols-3">
            <Tile label="Support hours">
              {plan.minutes_bought > 0 ? (
                <>
                  <HoursRing used={plan.minutes_used} bought={plan.minutes_bought} />
                  <div>
                    <p className="hint font-semibold">Support hours left</p>
                    <p className="text-3xl font-extrabold">
                      {hoursText(Math.max(plan.minutes_bought - plan.minutes_used, 0))}
                    </p>
                    <p className="hint">of {hoursText(plan.minutes_bought)}</p>
                    {plan.renews_on && <p className="hint">Renews {plan.renews_on}</p>}
                  </div>
                </>
              ) : (
                <div>
                  <p className="hint font-semibold">Support hours</p>
                  <p className="mt-1">No prepaid hours.</p>
                  <p className="hint">Ask us for a quote any time.</p>
                </div>
              )}
            </Tile>
            <Tile label="Open tickets">
              <div>
                <p className="hint font-semibold">Open tickets</p>
                <p className="text-3xl font-extrabold">
                  {open.length}
                  {more}
                </p>
                {waitingOnYou > 0 ? (
                  <p className="mt-1 inline-block rounded-full border border-amber-300 bg-amber-50 px-3 py-0.5 text-sm font-semibold text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-100">
                    {waitingOnYou}
                    {more} waiting on you
                  </p>
                ) : more ? (
                  <p className="hint">None waiting on you in your {data.tickets.tickets.length} latest tickets</p>
                ) : (
                  <p className="hint">Nothing waiting on you</p>
                )}
              </div>
            </Tile>
            <Tile label="Quotes">
              <div>
                <p className="hint font-semibold">Quotes to answer</p>
                <p className="text-3xl font-extrabold">{toAnswer.length}</p>
                {toAnswer[0] ? (
                  <p className="mt-1 text-sm">
                    <Link to={`/quotes/${toAnswer[0].id}`} className="font-semibold">
                      Review “{toAnswer[0].title}”
                    </Link>
                  </p>
                ) : (
                  <p className="hint">
                    <Link to="/quotes">See all quotes</Link>
                  </p>
                )}
              </div>
            </Tile>
          </div>

          <section aria-labelledby="recent" className="mt-8">
            <div className="mb-3 flex items-baseline justify-between gap-3">
              <h2 id="recent" className="text-xl font-semibold">
                Recent tickets
              </h2>
              <Link to="/tickets" className="font-semibold">
                All tickets
              </Link>
            </div>
            {data.tickets.tickets.length > 0 ? (
              <TicketList tickets={data.tickets.tickets.slice(0, RECENT)} />
            ) : (
              <div className="card">
                <p>Your department has no tickets yet. Open one when you need help and we will reply here.</p>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
