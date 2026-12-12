import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router';
import { api, ApiError, uploadAll } from '../api';
import { FilePicker } from '../Attachments';
import { HelpSuggestions } from '../HelpSuggestions';

export function NewTicketPage() {
  const navigate = useNavigate();
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const [fileProblems, setFileProblems] = useState<string[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const created = await api<{ id: number; message_id: number }>('/tickets', {
        method: 'POST',
        body: { subject, body },
      });
      const failed = await uploadAll(created.id, created.message_id, files);
      // The ticket page says which files didn't make it.
      navigate(`/tickets/${created.id}`, { replace: true, state: { failedFiles: failed } });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Something went wrong. Try again.');
      setBusy(false);
    }
  }

  return (
    <div className="max-w-2xl">
      <p className="mb-4">
        <Link to="/tickets">All tickets</Link>
      </p>
      <h1 className="mb-6 text-3xl font-bold">Open a ticket</h1>
      {error && (
        <div className="alert" role="alert">
          {error}
        </div>
      )}
      <form className="card space-y-4" onSubmit={submit}>
        <div>
          <label className="label" htmlFor="subject">
            Subject
          </label>
          <input
            id="subject"
            className="input"
            required
            minLength={3}
            maxLength={200}
            value={subject}
            onChange={(e) => setSubject(e.target.value)}
          />
        </div>
        <div>
          <label className="label" htmlFor="body">
            What do you need help with?
          </label>
          <p className="hint mb-1" id="body-hint">
            Include what you were doing, what you expected and what happened. Do not include member medical details or
            passwords.
          </p>
          <textarea
            id="body"
            className="input min-h-48"
            aria-describedby="body-hint"
            required
            maxLength={20000}
            value={body}
            onChange={(e) => setBody(e.target.value)}
          />
        </div>
        <HelpSuggestions text={`${subject}\n${body}`} />
        <FilePicker files={files} onChange={setFiles} problems={fileProblems} onProblems={setFileProblems} />
        <button className="button" type="submit" disabled={busy}>
          {busy && files.length > 0 ? 'Sending files…' : 'Send'}
        </button>
      </form>
    </div>
  );
}
