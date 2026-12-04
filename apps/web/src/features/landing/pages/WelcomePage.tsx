import { useEffect, useState, type FormEvent } from 'react';
import { Link, Navigate, useNavigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Smartphone } from 'lucide-react';
import { useAuthStore } from '@watchsphere/shared/stores';

import { api } from '@/services/api';
import { Logo } from '@/components/ws/AppShell';
import { PrimaryButton, inputClass } from '@/components/ws/ui';

export const APP_STORE_URL = 'https://apps.apple.com/app/id6758529928';

// Mirrors EMAIL_OTP_RESEND_COOLDOWN_SECONDS on the server.
const RESEND_COOLDOWN_SECONDS = 60;

/** Public landing page with the login card (design pages 1–2). Served at / and /login. */
export function WelcomePage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const login = useAuthStore((s) => s.login);
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  const role = useAuthStore((s) => (s.user as { role?: string } | null)?.role);

  // Email + password as in the design; "email me a code" keeps the mobile
  // passwordless sign-in (WhatsApp number identifies the account, the code
  // goes to its email address).
  const [mode, setMode] = useState<'password' | 'code'>('password');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [phone, setPhone] = useState('');
  const [code, setCode] = useState('');
  const [codeSent, setCodeSent] = useState(false);
  const [resendTimer, setResendTimer] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    if (resendTimer <= 0) return;
    const timer = setTimeout(() => setResendTimer((s) => s - 1), 1000);
    return () => clearTimeout(timer);
  }, [resendTimer]);

  if (isAuthenticated) return <Navigate to={role === 'admin' ? '/admin' : '/app'} replace />;

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const finish = (data: any) => {
    const { user, access_token, refresh_token } = data;
    // Unapproved accounts may sign in on mobile (pending screen); the web keeps them out.
    if (user && user.approved === false && user.role !== 'admin') {
      setError(t('auth.login.pendingApproval'));
      return;
    }
    localStorage.setItem('auth_token', access_token);
    if (refresh_token) localStorage.setItem('refresh_token', refresh_token);
    login(user, access_token);
    navigate(user.role === 'admin' ? '/admin' : '/app');
  };

  const sendCode = async () => {
    await api.post('/auth/passwordless/request-code', { whatsapp_phone: phone });
    setCodeSent(true);
    setResendTimer(RESEND_COOLDOWN_SECONDS);
    // The server answers the same for unknown numbers; so does this text.
    setNotice(t('auth.login.codeSentNotice'));
  };

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError('');
    setNotice('');
    setLoading(true);
    try {
      if (mode === 'password') {
        const params = new URLSearchParams({ username: email, password });
        const res = await api.post('/auth/login', params.toString(), {
          headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        });
        finish(res.data);
      } else if (codeSent) {
        const res = await api.post('/auth/passwordless/verify-code', {
          whatsapp_phone: phone,
          code,
        });
        finish(res.data);
      } else {
        await sendCode();
      }
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
    } catch (err: any) {
      const detail = err.response?.data?.detail;
      if (typeof detail === 'string' && detail.toLowerCase().includes('pending approval')) {
        setError(t('auth.login.pendingApproval'));
      } else {
        setError(typeof detail === 'string' ? detail : t('auth.login.failed'));
      }
    } finally {
      setLoading(false);
    }
  };

  const switchMode = (next: 'password' | 'code') => {
    setMode(next);
    setError('');
    setNotice('');
    setCodeSent(false);
    setCode('');
    setResendTimer(0);
  };

  const label = 'mb-2 block text-[15px] font-semibold text-ws-text';

  return (
    <div className="flex min-h-screen flex-col bg-ws-bg font-sans text-ws-text">
      <header className="mx-auto flex w-full max-w-[1260px] items-center justify-between px-5 py-6 sm:px-8">
        <Link to="/">
          <Logo className="h-7 sm:h-8" />
        </Link>
        <Link to="/contact" className="text-[16px] text-ws-text hover:opacity-70">
          Contact
        </Link>
      </header>

      <main className="mx-auto flex w-full max-w-[1260px] flex-1 flex-col gap-10 px-5 pb-12 sm:px-8 lg:flex-row lg:items-center lg:justify-between lg:gap-16 lg:py-12">
        <section className="max-w-[560px]">
          <h1 className="text-[38px] font-bold leading-[1.05] tracking-[-0.04em] sm:text-[52px] lg:text-[64px]">
            Every dealer offer.
            <br />
            One market.
          </h1>
          <p className="mt-6 text-[17px] leading-[1.65] text-ws-text/75 sm:text-[19px]">
            WatchSphere collects WTS and WTB offers from hundreds of dealer groups and sorts them by
            reference – with alerts, price trends and checks. On iPhone and in your browser.
          </p>
          <a
            href={APP_STORE_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="mt-8 inline-flex h-[50px] items-center gap-3 rounded-xl bg-ws-black px-5 text-[16px] font-semibold text-white hover:bg-black"
          >
            <Smartphone className="h-5 w-5" strokeWidth={1.8} />
            Get the iPhone app
          </a>
        </section>

        <section className="w-full rounded-3xl border border-ws-border bg-white p-6 sm:p-9 lg:max-w-[437px]">
          <h2 className="text-[26px] font-bold">Log in</h2>
          <p className="mt-1 text-[16px] text-ws-grey">Welcome back to WatchSphere.</p>

          <form onSubmit={onSubmit} className="mt-6 space-y-5">
            {mode === 'password' ? (
              <>
                <div>
                  <label htmlFor="email" className={label}>
                    Email
                  </label>
                  <input
                    id="email"
                    type="email"
                    autoComplete="email"
                    required
                    placeholder="name@company.com"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    className={inputClass}
                  />
                </div>
                <div>
                  <label htmlFor="password" className={label}>
                    Password
                  </label>
                  <input
                    id="password"
                    type="password"
                    autoComplete="current-password"
                    required
                    placeholder="Password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    className={inputClass}
                  />
                  <div className="mt-3 text-right">
                    <Link
                      to="/forgot-password"
                      className="text-[15px] font-semibold text-ws-blue-text hover:underline"
                    >
                      Forgot password?
                    </Link>
                  </div>
                </div>
              </>
            ) : (
              <>
                <div>
                  <label htmlFor="phone" className={label}>
                    WhatsApp number
                  </label>
                  <input
                    id="phone"
                    type="tel"
                    autoComplete="tel"
                    required
                    placeholder="+49 151 2345678"
                    value={phone}
                    disabled={codeSent}
                    onChange={(e) => setPhone(e.target.value)}
                    className={inputClass}
                  />
                </div>
                {codeSent && (
                  <div>
                    <label htmlFor="code" className={label}>
                      Code from your email
                    </label>
                    <input
                      id="code"
                      inputMode="numeric"
                      autoComplete="one-time-code"
                      required
                      placeholder="123456"
                      value={code}
                      onChange={(e) => setCode(e.target.value)}
                      className={inputClass}
                    />
                    <button
                      type="button"
                      disabled={resendTimer > 0 || loading}
                      onClick={() => {
                        setError('');
                        setLoading(true);
                        sendCode()
                          .catch(() => setError(t('auth.login.codeSendFailed')))
                          .finally(() => setLoading(false));
                      }}
                      className="mt-3 text-[15px] font-semibold text-ws-blue-text disabled:text-ws-grey"
                    >
                      {resendTimer > 0 ? `Resend code in ${resendTimer}s` : 'Resend code'}
                    </button>
                  </div>
                )}
              </>
            )}

            {error && (
              <p role="alert" className="rounded-xl bg-ws-red-light px-4 py-3 text-[14px] text-ws-red-text">
                {error}
              </p>
            )}
            {notice && !error && (
              <p className="rounded-xl bg-ws-blue-light px-4 py-3 text-[14px] text-ws-blue-text">{notice}</p>
            )}

            <PrimaryButton type="submit" disabled={loading} className="w-full">
              {loading
                ? 'Please wait…'
                : mode === 'password' || codeSent
                  ? 'Log in'
                  : 'Email me a code'}
            </PrimaryButton>

            <button
              type="button"
              onClick={() => switchMode(mode === 'password' ? 'code' : 'password')}
              className="block w-full text-center text-[14px] font-medium text-ws-grey hover:text-ws-text"
            >
              {mode === 'password' ? 'Log in with a code instead' : 'Log in with password instead'}
            </button>
          </form>

          <div className="mt-6 border-t border-ws-border pt-6 text-center">
            <p className="text-[16px] text-ws-text/75">
              No account yet?{' '}
              <Link to="/register" className="font-semibold text-ws-blue-text hover:underline">
                Request access
              </Link>
            </p>
            <p className="mt-1 text-[14px] leading-relaxed text-ws-grey">
              New accounts need to be approved by our team, usually within a day.
            </p>
          </div>
        </section>
      </main>

      <footer className="mx-auto w-full max-w-[1260px] border-t border-ws-border px-5 py-6 sm:px-8">
        <div className="flex items-center justify-between text-[15px] text-ws-text/75">
          <span>© {new Date().getFullYear()} WatchSphere</span>
          <nav className="flex gap-5">
            <Link to="/contact" className="hover:text-ws-text">
              Imprint
            </Link>
            <Link to="/privacy-policy" className="hover:text-ws-text">
              Privacy
            </Link>
            <Link to="/terms-conditions" className="hover:text-ws-text">
              Terms
            </Link>
          </nav>
        </div>
      </footer>
    </div>
  );
}
