import { useEffect, useState, type FormEvent } from 'react';
import { Link, Navigate, useNavigate, useParams } from 'react-router-dom';
import { useAuthStore } from '@watchsphere/shared/stores';

import { PageHeader, PrimaryButton, inputClass } from '@/components/ws/ui';
import { api } from '@/services/api';

import { Field, FormBox, FormRow, Narrow, Notice, ToggleRow } from './parts';
import { apiError } from './apiError';
import { signOut } from './signOut';

/** Mobile account-details.tsx: Email, WhatsApp, Password, Delete account. */
export function AccountDetailsPage() {
  const navigate = useNavigate();
  const user = useAuthStore((s) => s.user);
  const [email, setEmail] = useState(user?.email ?? '');
  const [whatsapp, setWhatsapp] = useState(user?.whatsapp_phone ?? '');
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    api
      .get('/profile/me')
      .then((res) => {
        if (cancelled) return;
        if (res.data?.email) setEmail(res.data.email);
        setWhatsapp(res.data?.whatsapp_phone ?? '');
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  const deleteAccount = async () => {
    if (
      !window.confirm(
        'Delete account?\n\nThis will deactivate your account. You will no longer be able to log in.'
      )
    )
      return;
    setDeleting(true);
    setError('');
    try {
      await api.post('/profile/deactivate');
      signOut(navigate);
    } catch (e) {
      setError(apiError(e, 'Could not delete your account.'));
      setDeleting(false);
    }
  };

  return (
    <Narrow>
      <PageHeader title="Account details" back="/app/account" />
      <FormBox>
        <FormRow label="Email" value={email || '–'} />
        <FormRow
          label="WhatsApp"
          value={whatsapp || 'Add number'}
          to="/app/account/edit/whatsapp_phone"
        />
        <FormRow label="Password" value="••••••••" to="/app/account/change-password" />
      </FormBox>

      {error && (
        <div className="mt-6">
          <Notice tone="error">{error}</Notice>
        </div>
      )}
      <button
        type="button"
        onClick={deleteAccount}
        disabled={deleting}
        className="mt-6 h-[52px] w-full rounded-full bg-ws-red-light text-[16px] font-semibold text-ws-red-text transition hover:opacity-80 disabled:opacity-50"
      >
        Delete account
      </button>
      <p className="mt-2.5 px-4 text-center text-[12px] text-ws-grey">
        This will deactivate your account. You will no longer be able to log in.
      </p>
    </Narrow>
  );
}

const FIELDS: Record<string, { title: string; hint: string; placeholder: string; type: string }> = {
  name: {
    title: 'Name',
    hint: 'Please enter your full name here.',
    placeholder: 'Full Name',
    type: 'text',
  },
  phone: {
    title: 'Contact Information',
    hint: 'Please enter your phone number.',
    placeholder: '+1 234 567 8900',
    type: 'tel',
  },
  email: {
    title: 'Email Address',
    hint: 'Please enter your email address.',
    placeholder: 'email@example.com',
    type: 'email',
  },
  whatsapp_phone: {
    title: 'WhatsApp',
    hint: 'Please enter your WhatsApp phone number.',
    placeholder: '+852 9123 4567',
    type: 'tel',
  },
  telegram_username: {
    title: 'Telegram Info',
    hint: 'Please enter your Telegram username (with @).',
    placeholder: '@username',
    type: 'text',
  },
};

/** Mobile field-edit.tsx: edits a single profile field via PATCH /profile/me. */
export function FieldEditPage() {
  const { field = '' } = useParams<{ field: string }>();
  const navigate = useNavigate();
  const user = useAuthStore((s) => s.user);
  const updateUser = useAuthStore((s) => s.updateUser);
  const config = FIELDS[field];
  const current = (user as unknown as Record<string, string | null | undefined> | null)?.[field];
  const [value, setValue] = useState(current ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    api
      .get('/profile/me')
      .then((res) => {
        if (!cancelled && typeof res.data?.[field] === 'string') setValue(res.data[field]);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [field]);

  if (!config) return <Navigate to="/app/account/details" replace />;

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!value.trim()) {
      setError('Please enter a value');
      return;
    }
    setSaving(true);
    setError('');
    try {
      await api.patch('/profile/me', { [field]: value.trim() });
      if (['name', 'phone', 'whatsapp_phone', 'telegram_username'].includes(field)) {
        updateUser({ [field]: value.trim() });
      }
      navigate(-1);
    } catch (err) {
      setError(apiError(err, 'Failed to save changes. Please try again.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Narrow>
      <PageHeader title={config.title} back />
      <form onSubmit={save}>
        <Field label={config.hint}>
          <input
            className={inputClass}
            type={config.type}
            value={value}
            placeholder={config.placeholder}
            onChange={(e) => setValue(e.target.value)}
            autoFocus
          />
        </Field>
        {error && <Notice tone="error">{error}</Notice>}
        <PrimaryButton type="submit" className="w-full" disabled={saving}>
          {saving ? 'Saving…' : 'Save'}
        </PrimaryButton>
      </form>
    </Narrow>
  );
}

/** Mobile settings/change-password.tsx. */
export function ChangePasswordPage() {
  const navigate = useNavigate();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState(false);

  const canSubmit = current.length > 0 && next.length >= 8 && confirm.length > 0 && !saving;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError('');
    if (next !== confirm) {
      setError('The new passwords do not match.');
      return;
    }
    if (next.length < 8) {
      setError('At least 8 characters.');
      return;
    }
    setSaving(true);
    try {
      await api.post('/profile/change-password', {
        current_password: current,
        new_password: next,
      });
      setDone(true);
      setTimeout(() => navigate(-1), 1200);
    } catch (err) {
      setError(apiError(err, 'Could not update your password. Please try again.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Narrow>
      <PageHeader title="Change password" back />
      <form onSubmit={submit}>
        <Field label="Current password">
          <input
            className={inputClass}
            type="password"
            autoComplete="current-password"
            value={current}
            onChange={(e) => setCurrent(e.target.value)}
          />
        </Field>
        <Field label="New password" hint="At least 8 characters.">
          <input
            className={inputClass}
            type="password"
            autoComplete="new-password"
            value={next}
            onChange={(e) => setNext(e.target.value)}
          />
        </Field>
        <Field label="Confirm new password">
          <input
            className={inputClass}
            type="password"
            autoComplete="new-password"
            placeholder="Repeat new password"
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
          />
        </Field>
        {error && <Notice tone="error">{error}</Notice>}
        {done && <Notice tone="success">Your password has been updated.</Notice>}
        <PrimaryButton type="submit" className="w-full" disabled={!canSubmit}>
          Update password
        </PrimaryButton>
        <div className="mt-3 text-center">
          <Link to="/forgot-password" className="text-[14px] font-medium text-ws-blue-text">
            Forgot password?
          </Link>
        </div>
      </form>
    </Narrow>
  );
}

type PrefKey = 'notifications_enabled' | 'email_notifications_enabled' | 'notify_alert_matches';
type Prefs = Record<PrefKey, boolean>;
const DEFAULT_PREFS: Prefs = {
  notifications_enabled: true,
  email_notifications_enabled: true,
  notify_alert_matches: true,
};

/** Mobile settings/general.tsx (Notifications). */
export function NotificationSettingsPage() {
  const [prefs, setPrefs] = useState<Prefs>(DEFAULT_PREFS);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api
      .get('/profile/me')
      .then((res) => {
        const d = res.data ?? {};
        if (cancelled) return;
        setPrefs({
          notifications_enabled: d.notifications_enabled ?? true,
          email_notifications_enabled: d.email_notifications_enabled ?? true,
          notify_alert_matches: d.notify_alert_matches ?? true,
        });
      })
      .catch(() => {})
      .finally(() => !cancelled && setLoaded(true));
    return () => {
      cancelled = true;
    };
  }, []);

  const update = async (key: PrefKey, value: boolean) => {
    setPrefs((p) => ({ ...p, [key]: value }));
    try {
      await api.patch('/profile/notification-preferences', { [key]: value });
    } catch {
      setPrefs((p) => ({ ...p, [key]: !value }));
    }
  };

  return (
    <Narrow>
      <PageHeader title="Notifications" back="/app/account" />
      <FormBox>
        <ToggleRow
          title="Push notifications"
          subtitle="Receive notifications on your device"
          value={prefs.notifications_enabled}
          onChange={(v) => update('notifications_enabled', v)}
          disabled={!loaded}
        />
        <ToggleRow
          title="Email notifications"
          subtitle="Receive updates via email"
          value={prefs.email_notifications_enabled}
          onChange={(v) => update('email_notifications_enabled', v)}
          disabled={!loaded}
        />
        <ToggleRow
          title="WTS & WTB alerts"
          subtitle="Get notified when one of your alerts matches"
          value={prefs.notify_alert_matches}
          onChange={(v) => update('notify_alert_matches', v)}
          disabled={!loaded}
        />
      </FormBox>
    </Narrow>
  );
}
