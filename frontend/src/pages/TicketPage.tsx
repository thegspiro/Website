import { useEffect, useState, type FormEvent } from 'react';
import { Link, useParams } from 'react-router';
import { api, ApiError, formatWhen, type TicketMessage, type TicketSummary } from '../api';
import { StatusBadge } from './TicketsPage';

interface TicketDetail {
  ticket: TicketSummary;
  messages: TicketMessage[];
}

export function TicketPage() {
  const { ticketId } = useParams();
  const id = Number.parseInt(ticketId ?? '', 10);
  const [data, setData] = useState<TicketDetail | null>(null);
  const [error, setError] = useState(Number.isInteger(id) && id > 0 ? '' : 'Ticket not found');
  const [reply, setReply] = useState('');
  const [replyError, setReplyError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!(Number.isInteger(id) && id > 0)) return;
    let active = true;
    api<TicketDetail>(`/tickets/${id}`)
      .then((result) => {
        if (active) setData(result);
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof ApiError ? err.message : 'Could not load this ticket.');
      });
    return () => {
      active = false;
    };
  }, [id]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setReplyError('');
    try {
      await api(`/tickets/${id}/messages`, { method: 'POST', body: { body: reply } });
      setReply('');
      setData(await api<TicketDetail>(`/tickets/${id}`));
    } catch (err) {
      setReplyError(err instanceof ApiError ? err.message : 'Something went wrong. Try again.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="max-w-3xl">
      <p className="mb-4">
        <Link to="/tickets">All tickets</Link>
      </p>
      {error && (
        <div className="alert" role="alert">
          {error}
        </div>
      )}
      {!data && !error && <p role="status">Loading…</p>}
      {data && (
        <>
          <div className="mb-6 flex flex-wrap items-start justify-between gap-3">
            <div>
              <h1 className="text-3xl font-bold">{data.ticket.subject}</h1>
              <p className="hint">
                #{data.ticket.id} · opened {formatWhen(data.ticket.created_at)}
              </p>
            </div>
            <StatusBadge status={data.ticket.status} />
          </div>
          <ol className="space-y-4" aria-label="Conversation">
            {data.messages.map((message) => (
              <li
                key={message.id}
                className={`card ${message.author_type === 'admin' ? 'border-l-4 border-l-brand dark:border-l-red-300' : ''}`}
              >
                <p className="hint mb-2">
                  <strong className="text-slate-900 dark:text-white">{message.author_name}</strong> ·{' '}
                  {formatWhen(message.created_at)}
                </p>
                <p className="break-words whitespace-pre-wrap">{message.body}</p>
              </li>
            ))}
          </ol>
          {data.ticket.status === 'closed' ? (
            <p className="card mt-6">
              This ticket is closed. <Link to="/tickets/new">Open a new ticket</Link> if you need more help.
            </p>
          ) : (
            <form className="card mt-6 space-y-3" onSubmit={submit}>
              <label className="label" htmlFor="reply">
                Add a reply
              </label>
              {replyError && (
                <div className="alert" role="alert">
                  {replyError}
                </div>
              )}
              <textarea
                id="reply"
                className="input min-h-32"
                required
                maxLength={20000}
                value={reply}
                onChange={(e) => setReply(e.target.value)}
              />
              <button className="button" type="submit" disabled={busy}>
                Send reply
              </button>
            </form>
          )}
        </>
      )}
    </div>
  );
}
