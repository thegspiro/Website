import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import { api, ApiError, money, QUOTE_STATUS_LABELS, type QuoteSummary } from '../api';

export function QuoteBadge({ quote }: { quote: Pick<QuoteSummary, 'status' | 'expired'> }) {
  const expired = quote.status === 'sent' && quote.expired;
  const tone = expired
    ? 'border-slate-300 bg-slate-100 text-slate-700 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200'
    : quote.status === 'sent'
      ? 'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-100'
      : quote.status === 'accepted'
        ? 'border-green-300 bg-green-50 text-green-900 dark:border-green-700 dark:bg-green-950 dark:text-green-100'
        : 'border-slate-300 bg-slate-100 text-slate-700 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200';
  return (
    <span className={`rounded-full border px-3 py-1 text-sm font-semibold ${tone}`}>
      {expired ? 'Expired' : QUOTE_STATUS_LABELS[quote.status]}
    </span>
  );
}

export function QuotesPage() {
  const [quotes, setQuotes] = useState<QuoteSummary[] | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    api<{ quotes: QuoteSummary[] }>('/quotes')
      .then((result) => {
        if (active) setQuotes(result.quotes);
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof ApiError ? err.message : 'Could not load your quotes.');
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <div>
      <h1 className="mb-6 text-3xl font-bold">Quotes</h1>
      {error && (
        <div className="alert" role="alert">
          {error}
        </div>
      )}
      {!quotes && !error && <p role="status">Loading…</p>}
      {quotes && quotes.length === 0 && (
        <div className="card">
          <p>
            No quotes yet. When we price work for your department, it appears here for you to accept or decline. To ask
            for one, <Link to="/tickets/new">open a ticket</Link>.
          </p>
        </div>
      )}
      {quotes && quotes.length > 0 && (
        <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white dark:divide-slate-700 dark:border-slate-700 dark:bg-slate-900">
          {quotes.map((quote) => (
            <li key={quote.id} className="flex flex-wrap items-center justify-between gap-2 px-5 py-4">
              <div>
                <Link to={`/quotes/${quote.id}`} className="font-semibold">
                  {quote.title}
                </Link>
                <p className="hint">
                  #{quote.id} · {money(quote.total_cents)}
                  {quote.valid_until && quote.status === 'sent' && ` · valid until ${quote.valid_until}`}
                </p>
              </div>
              <QuoteBadge quote={quote} />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
