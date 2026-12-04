import { useEffect, useState } from 'react';
import { Link, Navigate, Route, Routes, useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useAuthStore } from '@watchsphere/shared/stores';
import { Star, User as UserIcon } from 'lucide-react';

import { Card, PageHeader, SelectChip } from '@/components/ws/ui';
import { useCurrency } from '@/contexts/CurrencyContext';
import { CURRENCY_NAMES, SUPPORTED_CURRENCIES, type AppCurrency } from '@/lib/market/format';
import { api } from '@/services/api';

import {
  AccountDetailsPage,
  ChangePasswordPage,
  FieldEditPage,
  NotificationSettingsPage,
} from './AccountDetailsPages';
import { BillingPage } from './BillingPage';
import { FavoritesPage } from './FavoritesPage';
import { FormBox, FormRow, Narrow, SectionLabel } from './parts';
import { signOut } from './signOut';
import {
  DisputesPage,
  FaqPage,
  HelpCenterPage,
  NewDisputePage,
  ReportIssuePage,
  SupportPage,
} from './SupportPages';

const CURRENCY_CHOICES = SUPPORTED_CURRENCIES.map((c) => ({
  value: c,
  label: `${c} · ${CURRENCY_NAMES[c]}`,
}));

/** Mobile settings/index.tsx (profile menu): Account, Preferences, Info, Log out. */
function AccountHome() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const user = useAuthStore((s) => s.user);
  const { currency, setCurrency } = useCurrency();
  const [alertCount, setAlertCount] = useState<number | null>(null);

  const subscription = useQuery({
    queryKey: ['billing', 'status'],
    queryFn: async () =>
      (await api.get('/billing/subscription/status')).data as {
        has_subscription: boolean;
        is_trial: boolean;
        status: string | null;
      },
    retry: false,
  });

  useEffect(() => {
    let cancelled = false;
    api
      .get('/watch-alerts')
      .then((res) => {
        const list = Array.isArray(res.data) ? res.data : res.data?.items;
        if (!cancelled && Array.isArray(list)) setAlertCount(list.length);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  const sub = subscription.data;
  const subValue = !sub
    ? null
    : sub.is_trial
      ? 'Trial'
      : sub.status === 'active'
        ? 'Premium'
        : 'Inactive';
  const rating = user?.average_rating ?? 0;
  const reviews = user?.review_count ?? 0;

  const logout = () => {
    if (!window.confirm('Do you want to log out?')) return;
    signOut(navigate, () => queryClient.clear());
  };

  return (
    <Narrow>
      <PageHeader title="Profile" />

      <Card className="mb-7 flex items-center gap-4 p-4">
        <div className="flex h-16 w-16 shrink-0 items-center justify-center overflow-hidden rounded-full bg-ws-fill text-ws-grey">
          {user?.profile_image_url ? (
            <img src={user.profile_image_url} alt="" className="h-full w-full object-cover" />
          ) : (
            <UserIcon className="h-8 w-8" />
          )}
        </div>
        <div className="min-w-0">
          <p className="truncate text-[18px] font-bold text-ws-text">
            {user?.name || 'Your account'}
          </p>
          <p className="truncate text-[14px] text-ws-grey">{user?.email}</p>
          {reviews > 0 && (
            <p className="mt-0.5 flex items-center gap-1 text-[13px] text-ws-grey">
              <Star className="h-3.5 w-3.5 fill-ws-amber text-ws-amber" />
              {rating.toFixed(1)} ({reviews} reviews)
            </p>
          )}
        </div>
      </Card>

      <SectionLabel>Account</SectionLabel>
      <FormBox>
        <FormRow label="Account details" to="/app/account/details" />
        <FormRow label="Subscription" value={subValue} to="/app/account/billing" />
      </FormBox>

      <SectionLabel>Preferences</SectionLabel>
      <FormBox>
        <FormRow
          label="My alerts"
          value={alertCount === null ? null : String(alertCount)}
          to="/app/alerts"
        />
        <FormRow
          label="Currency"
          right={
            <SelectChip<AppCurrency>
              value={currency}
              options={CURRENCY_CHOICES}
              onChange={(c) => void setCurrency(c)}
              ariaLabel="Currency"
              className="h-9"
            />
          }
        />
        <FormRow label="Notifications" to="/app/account/notifications" />
      </FormBox>

      <SectionLabel>Info</SectionLabel>
      <FormBox>
        <FormRow label="Terms and privacy" to="/app/account/terms" />
        <FormRow label="Support" to="/app/account/support" />
      </FormBox>

      <button
        type="button"
        onClick={logout}
        className="mt-6 h-[52px] w-full rounded-full border border-ws-border bg-white text-[16px] font-semibold text-ws-text transition hover:bg-ws-fill"
      >
        Log out
      </button>
    </Narrow>
  );
}

/** Mobile terms-privacy.tsx: links to the public legal pages. */
function TermsPrivacyPage() {
  return (
    <Narrow>
      <PageHeader
        title="Terms and Privacy"
        subtitle="Review our legal documents and get in touch with us"
        back="/app/account"
      />
      <FormBox>
        <FormRow label="Privacy Policy" to="/privacy-policy" />
        <FormRow label="Terms and Conditions" to="/terms-conditions" />
        <FormRow label="Contact Us" to="/contact" />
      </FormBox>
      <p className="mt-4 px-1 text-[13px] text-ws-grey">
        By using WatchSphere, you agree to our{' '}
        <Link to="/terms-conditions" className="text-ws-blue-text">
          Terms and Conditions
        </Link>{' '}
        and{' '}
        <Link to="/privacy-policy" className="text-ws-blue-text">
          Privacy Policy
        </Link>
        .
      </p>
    </Narrow>
  );
}

/** Everything under /app/account/*. */
export function AccountPage() {
  return (
    <Routes>
      <Route index element={<AccountHome />} />
      <Route path="details" element={<AccountDetailsPage />} />
      <Route path="edit/:field" element={<FieldEditPage />} />
      <Route path="change-password" element={<ChangePasswordPage />} />
      <Route path="notifications" element={<NotificationSettingsPage />} />
      <Route path="billing" element={<BillingPage />} />
      <Route path="favorites" element={<FavoritesPage />} />
      <Route path="terms" element={<TermsPrivacyPage />} />
      <Route path="support" element={<SupportPage />} />
      <Route path="support/help" element={<HelpCenterPage />} />
      <Route path="support/faq" element={<FaqPage />} />
      <Route path="support/disputes" element={<DisputesPage />} />
      <Route path="support/new-dispute" element={<NewDisputePage />} />
      <Route path="support/report-issue" element={<ReportIssuePage />} />
      <Route path="*" element={<Navigate to="/app/account" replace />} />
    </Routes>
  );
}
