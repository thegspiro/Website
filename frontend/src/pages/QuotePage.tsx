import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router';
import { api, ApiError, formatWhen, money, type QuoteDetail, type QuoteItem } from '../api';
import { hoursText } from './DepartmentPage';
import { QuoteBadge } from './QuotesPage';

type Choice = 'accept' | 'decline';

// The backend's reason keys (LOST_REASONS in models.py), in our customers' words.
const DECLINE_REASONS = [
  ['price', 'It costs too much'],
  ['timing', 'It isn’t the right time'],
  ['approval', 'It wasn’t approved'],
  ['elsewhere', 'We chose something else'],
  ['ourselves', 'We’ll do it ourselves'],
  ['other', 'Another reason'],
] as const;

const EVERY = { once: '', monthly: ' a month', yearly: ' a year' };

/** What is paid after the first payment, or '' if nothing repeats. */
function recurringText(items: QuoteItem[]): string {
  return (['monthly', 'yearly'] as const)
    .map((billing) => {
      const cents = items.filter((i) => i.billing === billing).reduce((sum, i) => sum + i.line_cents, 0);
      return cents ? `${money(cents)}${EVERY[billing]}` : '';
    })
    .filter(Boolean)
    .join(' and ');
}

export function QuotePage() {
  const { quoteId = '' } = useParams();
  const [data, setData] = useState<QuoteDetail | null>(null);
  const [error, setError] = useState('');
  const [confirming, setConfirming] = useState<Choice | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState('');
  const [reason, setReason] = useState('');
  const [comment, setComment] = useState('');

  const load = useCallback(() => {
    return api<QuoteDetail>(`/quotes/${encodeURIComponent(quoteId)}`).then(setData);
  }, [quoteId]);

  useEffect(() => {
    let active = true;
    api<QuoteDetail>(`/quotes/${encodeURIComponent(quoteId)}`)
      .then((result) => {
        if (active) setData(result);
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof ApiError ? err.message : 'Could not load this quote.');
      });
    return () => {
      active = false;
    };
  }, [quoteId]);

  async function answer(choice: Choice) {
    if (!data) return;
    setBusy(true);
    setError('');
    const body = {
      decision: choice,
      version: data.quote.version,
      ...(choice === 'decline' && { reason, comment }),
    };
    try {
      const result = await api<{ status: string; minutes_added: number }>(
        `/quotes/${encodeURIComponent(quoteId)}/decision`,
        { method: 'POST', body }
      );
      setDone(
        result.status === 'accepted'
          ? `Thank you. You accepted this quote${result.minutes_added ? ` and ${hoursText(result.minutes_added)} of support time was added to your department` : ''}. We’ll be in touch to get started.`
          : 'You declined this quote. If you’d like a different one, open a ticket and tell us what to change.'
      );
      setConfirming(null);
      await load();
    } catch (err: unknown) {
      setError(err instanceof ApiError ? err.message : 'Could not save your answer. Try again.');
    } finally {
      setBusy(false);
    }
  }

  if (!data)
    return error ? (
      <div className="alert" role="alert">
        {error}
      </div>
    ) : (
      <p role="status">Loading…</p>
    );

  const { quote, items } = data;
  const open = quote.status === 'sent' && !quote.expired;
  const recurring = recurringText(items);
  const hoursMinutes = Math.round(
    items.filter((i) => i.kind === 'hours').reduce((sum, i) => sum + Number(i.quantity) * 60, 0)
  );

  return (
    <div className="max-w-3xl space-y-6">
      <p>
        <Link to="/quotes">All quotes</Link>
      </p>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-3xl font-bold">{quote.title}</h1>
        <QuoteBadge quote={quote} />
      </div>
      <p className="hint">
        Quote #{quote.id}
        {quote.sent_at && ` · sent ${formatWhen(quote.sent_at)}`}
        {quote.valid_until && ` · valid until ${quote.valid_until}`}
        {quote.decided_at && ` · answered ${formatWhen(quote.decided_at)}`}
      </p>
      {done && (
        <div className="notice-ok" role="status">
          {done}
        </div>
      )}
      {error && (
        <div className="alert" role="alert">
          {error}
        </div>
      )}
      <section className="card" aria-label="Items">
        <table className="block w-full text-left sm:table">
          <thead className="sr-only sm:not-sr-only sm:table-header-group">
            <tr className="border-b border-rule text-sm text-muted">
              <th scope="col" className="py-2 pr-3">
                Item
              </th>
              <th scope="col" className="py-2 pr-3">
                Quantity
              </th>
              <th scope="col" className="py-2 pr-3">
                Price each
              </th>
              <th scope="col" className="py-2 text-right">
                Amount
              </th>
            </tr>
          </thead>
          <tbody className="block sm:table-row-group">
            {items.map((item, index) => (
              <tr
                key={index}
                className="flex flex-wrap items-baseline justify-between gap-x-3 border-b border-line py-3 sm:table-row"
              >
                <td className="block w-full wrap-anywhere sm:table-cell sm:w-auto sm:py-2 sm:pr-3">
                  {item.description}
                  {item.kind === 'hours' && <span className="hint"> · support hours</span>}
                </td>
                <td className="sm:table-cell sm:py-2 sm:pr-3">
                  {item.quantity}
                  <span className="hint sm:hidden"> × {`${money(item.unit_cents)}${EVERY[item.billing]}`}</span>
                </td>
                <td className="hidden sm:table-cell sm:py-2 sm:pr-3">{`${money(item.unit_cents)}${EVERY[item.billing]}`}</td>
                <td className="text-right sm:py-2">{money(item.line_cents)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot className="block sm:table-footer-group">
            <tr className="flex items-baseline justify-between sm:table-row">
              <th scope="row" colSpan={3} className="pt-3 sm:pr-3 sm:text-right">
                {recurring ? 'Total to start' : 'Total'}
              </th>
              <td className="pt-3 pl-3 text-right text-xl font-bold">{money(quote.total_cents)}</td>
            </tr>
          </tfoot>
        </table>
      </section>
      {recurring && <p>Then {recurring}.</p>}
      {quote.note && <p className="whitespace-pre-wrap wrap-anywhere">{quote.note}</p>}
      {open && hoursMinutes > 0 && (
        <p className="hint">Accepting adds {hoursText(hoursMinutes)} of support time to your department.</p>
      )}
      {quote.status === 'sent' && quote.expired && (
        <p>This quote has expired. If you still want the work done, open a ticket and ask for a new one.</p>
      )}
      {open && !confirming && (
        <div className="flex flex-wrap gap-3">
          <button type="button" className="button" onClick={() => setConfirming('accept')}>
            Accept quote
          </button>
          <button type="button" className="button-secondary" onClick={() => setConfirming('decline')}>
            Decline
          </button>
        </div>
      )}
      {open && confirming && (
        <div className="card space-y-3" role="group" aria-label="Confirm your answer">
          <p className="font-semibold">
            {confirming === 'accept'
              ? `Accept this quote for ${money(quote.total_cents)}${recurring ? ` to start, then ${recurring},` : ''} on behalf of your department?`
              : 'Decline this quote?'}
          </p>
          {confirming === 'decline' && (
            <>
              <div>
                <label htmlFor="reason">
                  Why? <span className="hint">(optional)</span>
                </label>
                <select id="reason" className="input" value={reason} onChange={(e) => setReason(e.target.value)}>
                  <option value="">Rather not say</option>
                  {DECLINE_REASONS.map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="comment">
                  Anything we should know? <span className="hint">(optional)</span>
                </label>
                <textarea
                  id="comment"
                  className="input"
                  rows={3}
                  maxLength={500}
                  value={comment}
                  onChange={(e) => setComment(e.target.value)}
                />
              </div>
            </>
          )}
          <div className="flex flex-wrap gap-3">
            <button type="button" className="button" disabled={busy} onClick={() => void answer(confirming)}>
              {confirming === 'accept' ? 'Yes, accept' : 'Yes, decline'}
            </button>
            <button type="button" className="button-secondary" disabled={busy} onClick={() => setConfirming(null)}>
              Go back
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
