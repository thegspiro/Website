import { useState } from 'react';
import { api, ApiError } from './api';
import { useAuth } from './auth';

/** Save a JSON document as a file without leaving the page. */
function saveJson(document: unknown, filename: string) {
  const blob = new Blob([JSON.stringify(document, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const link = window.document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

/**
 * The primary contact can download everything the portal holds for the
 * department as one JSON file. Other contacts see nothing here.
 */
export function DepartmentExport() {
  const { me } = useAuth();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState(false);

  if (!me?.user.is_primary) return null;

  async function download() {
    setBusy(true);
    setError('');
    setDone(false);
    try {
      const document = await api<{ exported_at?: string }>('/department/export', { method: 'POST' });
      const day = (document.exported_at ?? new Date().toISOString()).slice(0, 10);
      saveJson(document, `department-export-${day}.json`);
      setDone(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not download your data. Try again.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="export">
      <h2 id="export" className="mb-3 text-xl font-semibold">
        Your data
      </h2>
      <p className="mb-4">
        Download your department&apos;s details, contacts, quotes and tickets, with their conversations, as one JSON
        file. It lists attached files by name only. Download the files themselves from each ticket.
      </p>
      {error && (
        <div className="alert" role="alert">
          {error}
        </div>
      )}
      <button className="button" type="button" onClick={() => void download()} disabled={busy}>
        {busy ? 'Preparing…' : 'Download your data'}
      </button>
      <p className="hint mt-2" role="status">
        {done ? 'Downloaded.' : ''}
      </p>
    </section>
  );
}
