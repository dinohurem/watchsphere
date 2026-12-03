import { type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { ChevronRight } from 'lucide-react';

import { Card } from '@/components/ws/ui';
import { cn } from '@/lib/utils';

/** Narrow column used by every settings-style page. */
export function Narrow({ children }: { children: ReactNode }) {
  return <div className="max-w-2xl">{children}</div>;
}

export function SectionLabel({ children }: { children: ReactNode }) {
  return (
    <h2 className="mb-2 mt-7 px-1 text-[13px] font-semibold uppercase tracking-wide text-ws-grey first:mt-0">
      {children}
    </h2>
  );
}

/** Rounded white box that stacks FormRow / ToggleRow children with hairline dividers. */
export function FormBox({ children }: { children: ReactNode }) {
  return <Card className="divide-y divide-ws-border overflow-hidden">{children}</Card>;
}

const ROW = 'flex min-h-[56px] w-full items-center justify-between gap-3 px-4 py-3 text-left';

/** Settings row: label, optional value and chevron. `to` makes it a link, `onClick` a button. */
export function FormRow({
  label,
  value,
  to,
  href,
  onClick,
  right,
  className,
}: {
  label: ReactNode;
  value?: ReactNode;
  to?: string;
  href?: string;
  onClick?: () => void;
  right?: ReactNode;
  className?: string;
}) {
  const inner = (
    <>
      <span className="text-[16px] font-medium text-ws-text">{label}</span>
      <span className="flex min-w-0 items-center gap-2">
        {value != null && <span className="truncate text-[15px] text-ws-grey">{value}</span>}
        {right}
        {(to || onClick || href) && !right && (
          <ChevronRight className="h-4 w-4 shrink-0 text-ws-grey/60" />
        )}
      </span>
    </>
  );
  const cls = cn(ROW, (to || onClick || href) && 'transition hover:bg-ws-fill/50', className);
  if (to) {
    return (
      <Link to={to} className={cls}>
        {inner}
      </Link>
    );
  }
  if (href) {
    return (
      <a href={href} className={cls}>
        {inner}
      </a>
    );
  }
  if (onClick) {
    return (
      <button type="button" onClick={onClick} className={cls}>
        {inner}
      </button>
    );
  }
  return <div className={cls}>{inner}</div>;
}

export function ToggleRow({
  title,
  subtitle,
  value,
  onChange,
  disabled,
}: {
  title: string;
  subtitle?: string;
  value: boolean;
  onChange: (value: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <div className={cn(ROW, 'py-3.5')}>
      <div className="min-w-0">
        <p className="text-[16px] font-medium text-ws-text">{title}</p>
        {subtitle && <p className="text-[14px] text-ws-grey">{subtitle}</p>}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={value}
        aria-label={title}
        disabled={disabled}
        onClick={() => onChange(!value)}
        className={cn(
          'relative h-7 w-12 shrink-0 rounded-full transition disabled:opacity-50',
          value ? 'bg-ws-green' : 'bg-ws-line'
        )}
      >
        <span
          className={cn(
            'absolute top-0.5 h-6 w-6 rounded-full bg-white shadow transition-all',
            value ? 'left-[22px]' : 'left-0.5'
          )}
        />
      </button>
    </div>
  );
}

export function Field({
  label,
  children,
  hint,
}: {
  label: string;
  children: ReactNode;
  hint?: string;
}) {
  return (
    <label className="mb-4 block">
      <span className="mb-1.5 block text-[13px] text-ws-grey">{label}</span>
      {children}
      {hint && <span className="mt-1.5 block text-[13px] text-ws-grey">{hint}</span>}
    </label>
  );
}

/** Inline success / error line under a form. */
export function Notice({ tone, children }: { tone: 'error' | 'success'; children: ReactNode }) {
  return (
    <p
      className={cn(
        'mb-4 rounded-xl px-4 py-3 text-[14px]',
        tone === 'error'
          ? 'bg-ws-red-light text-ws-red-text'
          : 'bg-ws-green-light text-ws-green-text'
      )}
    >
      {children}
    </p>
  );
}
