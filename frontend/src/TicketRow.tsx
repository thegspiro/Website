import { Link } from 'react-router';
import { formatWhen, STATUS_LABELS, type TicketStatus, type TicketSummary } from './api';

// The dot repeats the badge's colour so the list can be scanned at a glance;
// the badge carries the words, so colour is never the only signal.
const DOT: Record<TicketStatus, string> = {
  new: 'bg-sky-700',
  waiting_on_us: 'bg-sky-700',
  waiting_on_customer: 'bg-amber-600',
  resolved: 'bg-line-strong',
  closed: 'bg-line-strong',
};

export function TicketRow({ ticket }: { ticket: TicketSummary }) {
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 py-4">
      <span aria-hidden="true" className={`size-2.5 shrink-0 rounded-full ${DOT[ticket.status]}`} />
      <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
        <Link to={`/tickets/${ticket.id}`} className="font-semibold">
          {ticket.subject}
        </Link>
        <p className="hint">
          #{ticket.id} · updated {formatWhen(ticket.last_activity_at)}
        </p>
      </div>
      <StatusBadge status={ticket.status} />
    </li>
  );
}

export function TicketList({ tickets }: { tickets: TicketSummary[] }) {
  return (
    <ul className="divide-y divide-line border-y border-t-rule border-b-rule">
      {tickets.map((ticket) => (
        <TicketRow key={ticket.id} ticket={ticket} />
      ))}
    </ul>
  );
}

export function StatusBadge({ status }: { status: TicketSummary['status'] }) {
  const waiting = status === 'waiting_on_customer';
  const done = status === 'resolved' || status === 'closed';
  const tone = waiting
    ? 'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-100'
    : done
      ? 'border-line bg-surface-2 text-ink-2'
      : 'border-sky-300 bg-sky-50 text-sky-900 dark:border-sky-700 dark:bg-sky-950 dark:text-sky-100';
  return <span className={`rounded-md border px-3 py-1 text-sm font-semibold ${tone}`}>{STATUS_LABELS[status]}</span>;
}
