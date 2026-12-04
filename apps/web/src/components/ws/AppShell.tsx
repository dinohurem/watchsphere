import { Suspense } from 'react';
import { NavLink, Outlet, Link } from 'react-router-dom';
import { BarChart, Home, Inbox, ShieldCheck, UserCircle, type LucideIcon } from 'lucide-react';

import { cn } from '@/lib/utils';
import { useActivityUnread } from '@/hooks/useActivityUnread';

/**
 * Signed-in layout of the redesign: fixed left sidebar on desktop
 * (Home, Market, Checks, Activity, Account at the bottom), a top bar plus
 * bottom tab bar on narrow screens. Same sections as the mobile app.
 */
const NAV: Array<{ to: string; label: string; icon: LucideIcon; end?: boolean }> = [
  { to: '/app', label: 'Home', icon: Home, end: true },
  { to: '/app/market', label: 'Market', icon: BarChart },
  { to: '/app/checks', label: 'Checks', icon: ShieldCheck },
  { to: '/app/activity', label: 'Activity', icon: Inbox },
];
const ACCOUNT = { to: '/app/account', label: 'Account', icon: UserCircle };

export function Logo({ className }: { className?: string }) {
  return <img src="/logo.svg" alt="WatchSphere" className={cn('h-8 w-auto', className)} />;
}

function ContentLoader() {
  return (
    <div className="flex h-64 items-center justify-center" aria-label="Loading">
      <div className="h-6 w-6 animate-spin rounded-full border-2 border-ws-border border-t-ws-blue" />
    </div>
  );
}

function Badge({ count }: { count: number }) {
  if (count <= 0) return null;
  return (
    <span className="ml-auto flex h-5 min-w-5 items-center justify-center rounded-full bg-ws-red px-1.5 text-[11px] font-semibold text-white">
      {count > 99 ? '99+' : count}
    </span>
  );
}

function SideLink({
  to,
  label,
  icon: Icon,
  end,
  badge = 0,
}: {
  to: string;
  label: string;
  icon: LucideIcon;
  end?: boolean;
  badge?: number;
}) {
  return (
    <NavLink
      to={to}
      end={end}
      className={({ isActive }) =>
        cn(
          'flex h-11 items-center gap-3 rounded-xl px-3 text-[16px] font-medium transition',
          isActive ? 'bg-ws-blue-light text-ws-blue-text' : 'text-ws-text hover:bg-ws-fill'
        )
      }
    >
      <Icon className="h-5 w-5" strokeWidth={1.8} />
      <span>{label}</span>
      <Badge count={badge} />
    </NavLink>
  );
}

function TabLink({
  to,
  label,
  icon: Icon,
  end,
  badge = 0,
}: {
  to: string;
  label: string;
  icon: LucideIcon;
  end?: boolean;
  badge?: number;
}) {
  return (
    <NavLink
      to={to}
      end={end}
      className={({ isActive }) =>
        cn(
          'relative flex flex-1 flex-col items-center gap-0.5 py-2 text-[11px] font-medium',
          isActive ? 'text-ws-blue-text' : 'text-ws-grey'
        )
      }
    >
      <Icon className="h-6 w-6" strokeWidth={1.8} />
      <span>{label}</span>
      {badge > 0 && (
        <span className="absolute right-[calc(50%-20px)] top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-ws-red px-1 text-[10px] font-semibold text-white">
          {badge > 99 ? '99+' : badge}
        </span>
      )}
    </NavLink>
  );
}

export function AppShell() {
  const unread = useActivityUnread();

  return (
    <div className="min-h-screen bg-ws-bg font-sans text-ws-text">
      {/* Desktop sidebar */}
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-[240px] flex-col border-r border-ws-border bg-white px-4 py-6 lg:flex">
        <Link to="/app" className="mb-8 px-2">
          <Logo className="h-[30px]" />
        </Link>
        <nav className="flex flex-col gap-1">
          {NAV.map((item) => (
            <SideLink key={item.to} {...item} badge={item.to === '/app/activity' ? unread : 0} />
          ))}
        </nav>
        <div className="mt-auto border-t border-ws-border pt-4">
          <SideLink {...ACCOUNT} />
        </div>
      </aside>

      {/* Mobile top bar */}
      <header className="sticky top-0 z-30 flex h-14 items-center border-b border-ws-border bg-white/95 px-4 backdrop-blur lg:hidden">
        <Link to="/app">
          <Logo className="h-6" />
        </Link>
      </header>

      <main className="pb-24 lg:pb-0 lg:pl-[240px]">
        <div className="mx-auto w-full max-w-[1280px] px-4 py-6 sm:px-6 lg:px-9 lg:py-7">
          {/* Its own loading boundary: a page whose code is still downloading shows a small
              loader here instead of the whole app (sidebar included) blinking away. */}
          <Suspense fallback={<ContentLoader />}>
            <Outlet />
          </Suspense>
        </div>
      </main>

      {/* Mobile tab bar */}
      <nav className="fixed inset-x-0 bottom-0 z-30 flex border-t border-ws-border bg-white pb-[env(safe-area-inset-bottom)] lg:hidden">
        {NAV.map((item) => (
          <TabLink key={item.to} {...item} badge={item.to === '/app/activity' ? unread : 0} />
        ))}
        <TabLink {...ACCOUNT} />
      </nav>
    </div>
  );
}
