import { useState, type FormEvent } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router';
import { api, ApiError, type Me } from '../api';
import { useAuth } from '../auth';
import { askToSignIn, passkeyProblem, passkeysSupported, type SignInOptions } from '../passkeys';

export function SignInPage() {
  const { me, loading, signedIn } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [step, setStep] = useState<'password' | 'code'>('password');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const from = (location.state as { from?: string } | null)?.from;
  const destination = from && from.startsWith('/') && !from.startsWith('//') ? from : '/';

  if (loading) return <p role="status">Loading…</p>;
  if (me) return <Navigate to={destination} replace />;

  async function submitPassword(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      await api('/login', { method: 'POST', body: { email, password } });
      setPassword('');
      setStep('code');
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Something went wrong. Try again.');
    } finally {
      setBusy(false);
    }
  }

  async function submitCode(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const data = await api<Me>('/mfa', { method: 'POST', body: { code } });
      signedIn(data);
      navigate(destination, { replace: true });
    } catch (err) {
      if (err instanceof ApiError && err.status === 401 && err.message.includes('timed out')) {
        setStep('password');
      }
      setError(err instanceof ApiError ? err.message : 'Something went wrong. Try again.');
      setCode('');
    } finally {
      setBusy(false);
    }
  }

  async function signInWithPasskey() {
    setBusy(true);
    setError('');
    try {
      const options = await api<SignInOptions>('/passkey/options', { method: 'POST' });
      const credential = await askToSignIn(options);
      const data = await api<Me>('/passkey/sign-in', { method: 'POST', body: { credential } });
      signedIn(data);
      navigate(destination, { replace: true });
    } catch (err) {
      setError(passkeyProblem(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-md">
      <h1 className="mb-2 text-3xl font-bold">Sign in</h1>
      <p className="hint mb-6">For departments with a support plan or an open request.</p>
      {error && (
        <div className="alert" role="alert">
          {error}
        </div>
      )}
      {step === 'password' ? (
        <form className="card space-y-4" onSubmit={submitPassword}>
          <div>
            <label className="label" htmlFor="email">
              Email
            </label>
            <input
              id="email"
              className="input"
              type="text"
              inputMode="email"
              spellCheck={false}
              autoCapitalize="none"
              autoComplete="username"
              required
              maxLength={254}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>
          <div>
            <label className="label" htmlFor="password">
              Password
            </label>
            <input
              id="password"
              className="input"
              type="password"
              autoComplete="current-password"
              required
              maxLength={1024}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          <button className="button w-full" type="submit" disabled={busy}>
            Continue
          </button>
        </form>
      ) : (
        <form className="card space-y-4" onSubmit={submitCode}>
          <div>
            <label className="label" htmlFor="code">
              Code from your authenticator app
            </label>
            <input
              id="code"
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
          <button className="button w-full" type="submit" disabled={busy}>
            Sign in
          </button>
        </form>
      )}
      {step === 'password' && passkeysSupported() && (
        <button
          type="button"
          className="button-secondary mt-4 w-full"
          disabled={busy}
          onClick={() => void signInWithPasskey()}
        >
          Sign in with a passkey
        </button>
      )}
      <p className="hint mt-6">
        Locked out or lost your phone? <a href="/contact">Contact support</a> and we will send you a new sign-in link.
      </p>
    </div>
  );
}
