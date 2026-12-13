import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { api, ApiError, type TicketSummary } from '../api';
import { TicketList } from '../TicketRow';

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
      {data && data.tickets.length > 0 && <TicketList tickets={data.tickets} />}
      {data && (data.page > 1 || data.has_next) && (
        <nav aria-label="Pages of tickets" className="mt-4 flex gap-4">
          {data.page > 1 && <Link to={`/tickets?page=${data.page - 1}`}>Newer tickets</Link>}
          {data.has_next && <Link to={`/tickets?page=${data.page + 1}`}>Older tickets</Link>}
        </nav>
      )}
    </div>
  );
}
