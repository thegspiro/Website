import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { api, ApiError, formatWhen, STATUS_LABELS, type TicketSummary } from '../api';

interface TicketList {
  tickets: TicketSummary[];
  page: number;
  has_next: boolean;
}

export function TicketsPage() {
  const [params] = useSearchParams();
  const page = Math.max(1, Number.parseInt(params.get('page') ?? '1', 10) || 1);
  const [data, setData] = useState<TicketList | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    api<TicketList>(`/tickets?page=${page}`)
      .then((result) => {
        if (active) setData(result);
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof ApiError ? err.message : 'Could not load your tickets.');
      });
    return () => {
      active = false;
    };
  }, [page]);

  return (
    <div>
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-3xl font-bold">Tickets</h1>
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
      {data && data.tickets.length === 0 && (
        <div className="card">
          <p>Your department has no tickets yet. Open one when you need help and we will reply here.</p>
        </div>
      )}
      {data && data.tickets.length > 0 && (
        <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white dark:divide-slate-700 dark:border-slate-700 dark:bg-slate-900">
          {data.tickets.map((ticket) => (
            <li key={ticket.id} className="flex flex-wrap items-center justify-between gap-2 px-5 py-4">
              <div>
                <Link to={`/tickets/${ticket.id}`} className="font-semibold">
                  {ticket.subject}
                </Link>
                <p className="hint">
                  #{ticket.id} · updated {formatWhen(ticket.last_activity_at)}
                </p>
              </div>
              <StatusBadge status={ticket.status} />
            </li>
          ))}
        </ul>
      )}
      {data && (data.page > 1 || data.has_next) && (
        <nav aria-label="Pages of tickets" className="mt-4 flex gap-4">
          {data.page > 1 && <Link to={`/tickets?page=${data.page - 1}`}>Newer tickets</Link>}
          {data.has_next && <Link to={`/tickets?page=${data.page + 1}`}>Older tickets</Link>}
        </nav>
      )}
    </div>
  );
}

export function StatusBadge({ status }: { status: TicketSummary['status'] }) {
  const waiting = status === 'waiting_on_customer';
  const done = status === 'resolved' || status === 'closed';
  const tone = waiting
    ? 'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-100'
    : done
      ? 'border-slate-300 bg-slate-100 text-slate-700 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200'
      : 'border-sky-300 bg-sky-50 text-sky-900 dark:border-sky-700 dark:bg-sky-950 dark:text-sky-100';
  return <span className={`rounded-full border px-3 py-1 text-sm font-semibold ${tone}`}>{STATUS_LABELS[status]}</span>;
}
