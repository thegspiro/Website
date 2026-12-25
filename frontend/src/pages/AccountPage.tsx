import { useEffect, useState, type FormEvent } from 'react';
import { api, ApiError, formatWhen } from '../api';
import { useAuth } from '../auth';
import { askToCreate, passkeyProblem, passkeysSupported, type CreateOptions, type Passkey } from '../passkeys';

// Must match backend/app/passkeys.py.
const MAX_PASSKEYS = 10;

function AddPasskey({ onAdded }: { onAdded: (passkey: Passkey) => void }) {
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const options = await api<CreateOptions>('/passkeys/options', { method: 'POST', body: { password } });
      const credential = await askToCreate(options);
      const added = await api<Passkey>('/passkeys', { method: 'POST', body: { name, credential } });
      setName('');
      setPassword('');
      onAdded(added);
    } catch (err) {
      setError(passkeyProblem(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="mt-6 space-y-4" onSubmit={(event) => void submit(event)} aria-labelledby="add-passkey">
      <h3 id="add-passkey" className="text-lg font-semibold">
        Add a passkey
      </h3>
      {error && (
        <div className="alert" role="alert">
          {error}
        </div>
      )}
      <div>
        <label className="label" htmlFor="passkey-name">
          Name
        </label>
        <p className="hint mb-1" id="passkey-name-hint">
          So you can tell them apart, for example &ldquo;Station laptop&rdquo;.
        </p>
        <input
          id="passkey-name"
          className="input"
          type="text"
          autoComplete="off"
          aria-describedby="passkey-name-hint"
          required
          maxLength={80}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </div>
      <div>
        <label className="label" htmlFor="passkey-password">
          Your current password
        </label>
        <input
          id="passkey-password"
          className="input"
          type="password"
          autoComplete="current-password"
          required
          maxLength={1024}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </div>
      <button className="button" type="submit" disabled={busy}>
        {busy ? 'Waiting for your device…' : 'Add passkey'}
      </button>
    </form>
  );
}

function Passkeys() {
  const [passkeys, setPasskeys] = useState<Passkey[] | null>(null);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [removing, setRemoving] = useState<number | null>(null);

  useEffect(() => {
    let active = true;
    api<{ passkeys: Passkey[] }>('/passkeys')
      .then((data) => {
        if (active) setPasskeys(data.passkeys);
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof ApiError ? err.message : 'Could not load your passkeys.');
      });
    return () => {
      active = false;
    };
  }, []);

  async function remove(passkey: Passkey) {
    setRemoving(passkey.id);
    setError('');
    setStatus('');
    try {
      await api(`/passkeys/${passkey.id}`, { method: 'DELETE' });
    } catch (err) {
      // 404: it was already removed, in another tab for example.
      if (!(err instanceof ApiError) || err.status !== 404) {
        setError(err instanceof ApiError ? err.message : 'Could not remove that passkey. Try again.');
        setRemoving(null);
        return;
      }
    }
    setPasskeys((current) => (current ?? []).filter((p) => p.id !== passkey.id));
    setStatus(`${passkey.name} was removed. Delete it from your device or password manager too.`);
    setRemoving(null);
  }

  return (
    <section className="card" aria-labelledby="passkeys">
      <h2 id="passkeys" className="mb-3 text-xl font-semibold">
        Passkeys
      </h2>
      <p className="mb-4">
        Sign in with your fingerprint, face or device PIN instead of a password and code. Your password and
        authenticator still work if you lose the device.
      </p>
      {error && (
        <div className="alert" role="alert">
          {error}
        </div>
      )}
      <div role="status">{status && <p className="notice-ok">{status}</p>}</div>
      {passkeys && passkeys.length > 0 && (
        <ul className="divide-y divide-slate-200 dark:divide-slate-700">
          {passkeys.map((passkey) => (
            <li key={passkey.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <div className="min-w-0">
                <p className="font-semibold break-words">{passkey.name}</p>
                <p className="hint">
                  Added {formatWhen(passkey.created_at)} ·{' '}
                  {passkey.last_used_at ? `last used ${formatWhen(passkey.last_used_at)}` : 'not used yet'}
                </p>
              </div>
              <button
                type="button"
                className="button-secondary py-1"
                aria-label={`Remove ${passkey.name}`}
                disabled={removing !== null}
                onClick={() => void remove(passkey)}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}
      {!passkeysSupported() ? (
        <p className="hint">This browser can&apos;t add passkeys. Try an up-to-date browser.</p>
      ) : (
        passkeys &&
        (passkeys.length < MAX_PASSKEYS ? (
          <AddPasskey
            onAdded={(added) => {
              setPasskeys((current) => [...(current ?? []), added]);
              setStatus(`${added.name} was added. Use it the next time you sign in.`);
            }}
          />
        ) : (
          <p className="hint">You have {MAX_PASSKEYS} passkeys, the most allowed. Remove one to add another.</p>
        ))
      )}
    </section>
  );
}

export function AccountPage() {
  const { me } = useAuth();
  return (
    <div className="max-w-3xl space-y-8">
      <div>
        <h1 className="text-3xl font-bold">Your account</h1>
        <p className="hint mt-1">
          {me?.user.name} · {me?.user.email}
        </p>
      </div>
      <Passkeys />
    </div>
  );
}
