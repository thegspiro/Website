import { useState, type FormEvent } from 'react';
import { api, ApiError, RATING_LABELS, type TicketRating } from './api';

/** "How did we do?" on a resolved or closed ticket. Rating again replaces
 * the department's earlier rating. */
export function RatingForm({ ticketId, rating }: { ticketId: number; rating: TicketRating | null }) {
  const [saved, setSaved] = useState<TicketRating | null>(rating);
  const [score, setScore] = useState<number | null>(rating?.score ?? null);
  const [comment, setComment] = useState(rating?.comment ?? '');
  const [error, setError] = useState('');
  const [thanks, setThanks] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (score === null) {
      setError('Choose a rating first.');
      return;
    }
    setBusy(true);
    setError('');
    setThanks(false);
    try {
      const result = await api<{ rating: TicketRating }>(`/tickets/${ticketId}/rating`, {
        method: 'PUT',
        body: { score, comment },
      });
      setSaved(result.rating);
      setComment(result.rating.comment);
      setThanks(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Something went wrong. Try again.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card mt-6 space-y-3" onSubmit={submit} aria-labelledby="rate-heading">
      <h2 id="rate-heading" className="text-xl font-bold">
        How did we do?
      </h2>
      <p className="hint">
        {saved
          ? 'You can change your rating at any time.'
          : 'Tell us how this one went. We use ratings to improve support.'}
      </p>
      {error && (
        <div className="alert" role="alert">
          {error}
        </div>
      )}
      {thanks && (
        <div className="notice-ok" role="status">
          Thank you. Your rating is saved.
        </div>
      )}
      <fieldset>
        <legend className="label">Rating</legend>
        <div className="flex flex-wrap gap-2">
          {RATING_LABELS.map(([value, label]) => (
            <label
              key={value}
              className={`cursor-pointer rounded-md border-2 px-3 py-2 font-semibold has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 ${
                score === value
                  ? 'border-brand bg-brand text-white dark:border-red-300 dark:bg-red-300 dark:text-slate-950'
                  : 'border-slate-300 bg-white text-slate-900 hover:border-brand dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100'
              }`}
            >
              <input
                type="radio"
                name="score"
                value={value}
                className="sr-only"
                checked={score === value}
                onChange={() => setScore(value)}
              />
              {label}
            </label>
          ))}
        </div>
      </fieldset>
      <label className="label" htmlFor="rating-comment">
        Anything to add? <span className="hint font-normal">(optional)</span>
      </label>
      <textarea
        id="rating-comment"
        className="input min-h-20"
        maxLength={1000}
        value={comment}
        onChange={(e) => setComment(e.target.value)}
      />
      <button className="button" type="submit" disabled={busy}>
        {saved ? 'Update rating' : 'Send rating'}
      </button>
    </form>
  );
}
