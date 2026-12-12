import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router';
import { api, ApiError, type InviteDetails, type Me } from '../api';
import { useAuth } from '../auth';

function readToken(): string {
  return window.location.hash.replace(/^#/, '').trim();
}

function svgDataUrl(svg: string): string {
  return `data:image/svg+xml;base64,${window.btoa(svg)}`;
}

function groupSecret(secret: string): string {
  return secret.replace(/(.{4})/g, '$1 ').trim();
}

export function InvitePage() {
  const { signedIn } = useAuth();
  const navigate = useNavigate();
  const started = useRef(false);
  const [token] = useState(readToken);
  const [details, setDetails] = useState<InviteDetails | null>(null);
  const [loadError, setLoadError] = useState(token ? '' : 'This invite link is incomplete. Copy the whole link.');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [code, setCode] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!token || started.current) return;
    started.current = true;
    // Keep the token out of the address bar, history and bookmarks.
    window.history.replaceState(null, '', window.location.pathname);
    api<InviteDetails>('/invite/start', { method: 'POST', body: { token } })
      .then(setDetails)
      .catch((err: unknown) => {
        setLoadError(err instanceof ApiError ? err.message : 'Something went wrong. Try again.');
      });
  }, [token]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!details) return;
    if (password.length < details.min_password_length) {
      setError(`Use at least ${details.min_password_length} characters for your password.`);
      return;
    }
    if (password !== confirm) {
      setError('The two passwords do not match.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const me = await api<Me>('/invite/complete', { method: 'POST', body: { token, password, code } });
      signedIn(me);
      navigate('/tickets', { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Something went wrong. Try again.');
      setCode('');
    } finally {
      setBusy(false);
    }
  }

  if (loadError) {
    return (
      <div className="mx-auto max-w-lg">
        <h1 className="mb-4 text-3xl font-bold">Set up your sign-in</h1>
        <div className="alert" role="alert">
          {loadError}
        </div>
        <p>
          <a href="/contact">Contact support</a> for a new link.
        </p>
      </div>
    );
  }
  if (!details) return <p role="status">Checking your invite…</p>;

  return (
    <div className="mx-auto max-w-2xl">
      <h1 className="mb-2 text-3xl font-bold">Welcome, {details.name}</h1>
      <p className="mb-6">
        Set up your sign-in for <strong>{details.department}</strong>. You will sign in as{' '}
        <strong>{details.email}</strong>.
      </p>
      {error && (
        <div className="alert" role="alert">
          {error}
        </div>
      )}
      <form className="space-y-6" onSubmit={submit}>
        <section className="card space-y-3" aria-labelledby="step-app">
          <h2 id="step-app" className="text-xl font-semibold">
            1. Add an authenticator
          </h2>
          <p>
            Scan this code with an authenticator app such as Google Authenticator, Microsoft Authenticator or 1Password.
          </p>
          <img
            src={svgDataUrl(details.qr_svg)}
            alt="QR code for your authenticator app"
            width={200}
            height={200}
            className="rounded bg-white p-2"
          />
          <p className="hint">
            Can&apos;t scan it? Enter this key instead: <code className="font-mono">{groupSecret(details.secret)}</code>
          </p>
        </section>
        <section className="card space-y-4" aria-labelledby="step-password">
          <h2 id="step-password" className="text-xl font-semibold">
            2. Choose a password and confirm
          </h2>
          <div>
            <label className="label" htmlFor="new-password">
              Password
            </label>
            <p className="hint mb-1" id="password-hint">
              At least {details.min_password_length} characters. A short sentence works well.
            </p>
            <input
              id="new-password"
              className="input"
              type="password"
              autoComplete="new-password"
              aria-describedby="password-hint"
              required
              minLength={details.min_password_length}
              maxLength={1024}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          <div>
            <label className="label" htmlFor="confirm-password">
              Password again
            </label>
            <input
              id="confirm-password"
              className="input"
              type="password"
              autoComplete="new-password"
              required
              maxLength={1024}
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
            />
          </div>
          <div>
            <label className="label" htmlFor="invite-code">
              Code your authenticator app shows
            </label>
            <input
              id="invite-code"
              className="input tracking-widest"
              inputMode="numeric"
              autoComplete="one-time-code"
              pattern="[0-9 ]{6,7}"
              required
              maxLength={7}
              value={code}
              onChange={(e) => setCode(e.target.value)}
            />
          </div>
          <button className="button" type="submit" disabled={busy}>
            Finish setup
          </button>
        </section>
      </form>
    </div>
  );
}
