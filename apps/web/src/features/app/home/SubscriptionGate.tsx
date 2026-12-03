import { type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { Crown } from 'lucide-react';

import { PrimaryButton } from '@/components/ws/ui';
import { useSubscription } from '@/hooks/useSubscription';

type Feature = 'market' | 'orders' | 'home' | 'ai_chat' | 'chat' | 'conversations';

/**
 * Port of mobile's SubscriptionOverlay: without access the content is dimmed and a paywall card
 * sits on top. The upgrade button opens the billing page (Monri checkout).
 */
export function SubscriptionGate({
  feature = 'home',
  children,
}: {
  feature?: Feature;
  children: ReactNode;
}) {
  const navigate = useNavigate();
  const { canAccessFeature, loading, isTrial, daysRemaining } = useSubscription();

  if (loading || canAccessFeature(feature)) return <>{children}</>;

  const trialEnding = isTrial && daysRemaining > 0;
  return (
    <div className="relative min-h-[420px]">
      <div aria-hidden className="pointer-events-none select-none opacity-30">
        {children}
      </div>
      <div className="absolute inset-0 z-10 flex items-start justify-center bg-ws-bg/80 px-4 pt-10 sm:pt-20">
        <div className="w-full max-w-md rounded-3xl border border-ws-border bg-white p-6 text-center shadow-xl sm:p-8">
          <div className="mx-auto mb-5 flex h-[72px] w-[72px] items-center justify-center rounded-full bg-ws-amber/15 text-ws-amber">
            <Crown className="h-9 w-9" />
          </div>
          <h2 className="mb-3 text-[22px] font-bold text-ws-text">
            {trialEnding ? 'Your Trial is Ending Soon' : 'Subscription Required'}
          </h2>
          <p className="mb-6 text-[15px] leading-relaxed text-ws-grey">
            {trialEnding
              ? `You have ${daysRemaining} days left in your trial. Upgrade now to continue accessing all features.`
              : 'Your subscription has expired. Upgrade to Premium to unlock access to the market, orders, and AI assistant.'}
          </p>
          <PrimaryButton className="w-full" onClick={() => navigate('/app/account/billing')}>
            <Crown className="h-5 w-5" />
            Upgrade to Premium
          </PrimaryButton>
          <p className="mt-3 text-[13px] text-ws-grey">Cancel anytime</p>
        </div>
      </div>
    </div>
  );
}
