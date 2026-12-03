import { useEffect, useState } from 'react';
import { Crown } from 'lucide-react';

import { Card, PageHeader, PrimaryButton, Skeleton } from '@/components/ws/ui';
import { api } from '@/services/api';

import { FormBox, FormRow, Narrow, Notice } from './parts';
import { apiError } from './apiError';

interface SubscriptionStatus {
  has_subscription: boolean;
  status: string | null;
  plan: string | null;
  is_trial: boolean;
  trial_days_remaining: number;
  subscription_days_remaining: number;
  expires_at: string | null;
  price_monthly: number | null;
  currency: string | null;
  auto_renew: boolean | null;
  paywall_enabled?: boolean;
}

function formatDate(iso: string | null): string {
  if (!iso) return '–';
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? '–'
    : d.toLocaleDateString('en-GB', { day: '2-digit', month: '2-digit', year: 'numeric' });
}

/** Subscription status plus the Monri checkout (same API calls the previous web profile used). */
export function BillingPage() {
  const [sub, setSub] = useState<SubscriptionStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  const load = async () => {
    try {
      setSub((await api.get('/billing/subscription/status')).data);
    } catch (e) {
      setError(apiError(e, 'Failed to load subscription'));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const subscribe = async () => {
    setBusy(true);
    setError('');
    try {
      const res = await api.post('/billing/subscription/subscribe', {
        return_url: `${window.location.origin}/payment-callback?status=approved`,
        cancel_url: `${window.location.origin}/payment-callback?status=cancelled`,
      });
      if (res.data?.form_url && res.data?.form_data) {
        const form = document.createElement('form');
        form.method = 'POST';
        form.action = res.data.form_url;
        Object.entries(res.data.form_data).forEach(([key, value]) => {
          const input = document.createElement('input');
          input.type = 'hidden';
          input.name = key;
          input.value = String(value);
          form.appendChild(input);
        });
        document.body.appendChild(form);
        form.submit();
        return;
      }
      setError('Could not start the payment. Please try again.');
    } catch (e) {
      setError(apiError(e, 'Failed to initiate subscription'));
    } finally {
      setBusy(false);
    }
  };

  const cancelRenewal = async () => {
    if (!window.confirm('Stop automatic renewal? Your plan stays active until it expires.')) return;
    setBusy(true);
    setError('');
    try {
      const res = await api.post('/billing/subscription/cancel');
      setMessage(res.data?.message || 'Subscription will not renew automatically');
      await load();
    } catch (e) {
      setError(apiError(e, 'Could not cancel the subscription'));
    } finally {
      setBusy(false);
    }
  };

  const paid = !!sub && sub.has_subscription && !sub.is_trial && sub.status === 'active';
  const canUpgrade = !!sub && (!paid || sub.subscription_days_remaining <= 7);
  const statusLabel = !sub
    ? '–'
    : sub.is_trial
      ? `Trial (${sub.trial_days_remaining} days left)`
      : paid
        ? 'Premium'
        : 'No active plan';

  return (
    <Narrow>
      <PageHeader title="Subscription" back="/app/account" />
      {loading ? (
        <Skeleton className="h-48 rounded-2xl" />
      ) : (
        <>
          <Card className="mb-6 flex items-center gap-4 p-5">
            <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-full bg-ws-amber/15 text-ws-amber">
              <Crown className="h-7 w-7" />
            </div>
            <div className="min-w-0">
              <p className="text-[20px] font-bold text-ws-text">{statusLabel}</p>
              {sub?.price_monthly != null && (
                <p className="text-[14px] text-ws-grey">
                  {sub.price_monthly} {sub.currency ?? ''} / month
                </p>
              )}
            </div>
          </Card>

          {sub && (
            <FormBox>
              <FormRow label="Plan" value={sub.plan ?? '–'} />
              <FormRow label="Status" value={sub.status ?? '–'} />
              <FormRow
                label={paid ? 'Renews / expires' : 'Expires'}
                value={formatDate(sub.expires_at)}
              />
              {paid && <FormRow label="Auto-renew" value={sub.auto_renew ? 'On' : 'Off'} />}
            </FormBox>
          )}

          <div className="mt-6 space-y-3">
            {error && <Notice tone="error">{error}</Notice>}
            {message && <Notice tone="success">{message}</Notice>}
            {canUpgrade && (
              <PrimaryButton className="w-full" onClick={subscribe} disabled={busy}>
                <Crown className="h-5 w-5" />
                {paid ? 'Renew Premium' : 'Upgrade to Premium'}
              </PrimaryButton>
            )}
            {paid && sub?.auto_renew && (
              <button
                type="button"
                onClick={cancelRenewal}
                disabled={busy}
                className="h-12 w-full rounded-xl border border-ws-border bg-white text-[16px] font-semibold text-ws-text transition hover:bg-ws-fill disabled:opacity-50"
              >
                Cancel auto-renewal
              </button>
            )}
            <p className="text-center text-[13px] text-ws-grey">Cancel anytime</p>
          </div>
        </>
      )}
    </Narrow>
  );
}
