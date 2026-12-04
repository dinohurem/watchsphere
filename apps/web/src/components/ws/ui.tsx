/**
 * Building blocks of the redesigned web app (WatchSphere Website 2 design).
 * Every page under /app uses these so spacing, radii and colours stay identical.
 */
import { type ButtonHTMLAttributes, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { ChevronDown, ChevronLeft } from 'lucide-react';

import { cn } from '@/lib/utils';
import { SUPPORTED_CURRENCIES, type AppCurrency } from '@/lib/market/format';

/** White rounded panel with a hairline border. */
export function Card({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <div className={cn('rounded-2xl border border-ws-border bg-ws-card', className)}>{children}</div>
  );
}

/** Page title row: optional back button, title + subtitle, actions on the right. */
export function PageHeader({
  title,
  subtitle,
  back,
  actions,
  className,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  back?: boolean | string;
  actions?: ReactNode;
  className?: string;
}) {
  const navigate = useNavigate();
  return (
    <div className={cn('mb-6 flex items-start justify-between gap-4', className)}>
      <div className="flex min-w-0 items-center gap-4">
        {back && (
          <IconButton
            aria-label="Back"
            onClick={() => (typeof back === 'string' ? navigate(back) : navigate(-1))}
          >
            <ChevronLeft className="h-5 w-5" />
          </IconButton>
        )}
        <div className="min-w-0">
          <h1 className="truncate text-[28px] font-bold leading-tight tracking-tight text-ws-text sm:text-[32px]">
            {title}
          </h1>
          {subtitle && <p className="mt-0.5 truncate text-[15px] text-ws-grey">{subtitle}</p>}
        </div>
      </div>
      {actions && <div className="flex shrink-0 items-center gap-3">{actions}</div>}
    </div>
  );
}

/** 44px square white button with border (back, bell, star). */
export function IconButton({
  className,
  active,
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { active?: boolean }) {
  return (
    <button
      type="button"
      className={cn(
        'flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-ws-border bg-white text-ws-text transition hover:bg-ws-fill disabled:opacity-50',
        active && 'text-ws-blue',
        className
      )}
      {...props}
    >
      {children}
    </button>
  );
}

/** Black primary button. */
export function PrimaryButton({
  className,
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      className={cn(
        'inline-flex h-12 items-center justify-center gap-2 rounded-xl bg-ws-black px-6 text-[16px] font-semibold text-white transition hover:bg-black disabled:opacity-50',
        className
      )}
      {...props}
    >
      {children}
    </button>
  );
}

type PillTone = 'wts' | 'wtb' | 'up' | 'down' | 'neutral';
const PILL_TONES: Record<PillTone, string> = {
  wts: 'bg-ws-green-light text-ws-green-text',
  wtb: 'bg-ws-blue-light text-ws-blue-text',
  up: 'bg-ws-green-light text-ws-green-text',
  down: 'bg-ws-red-light text-ws-red-text',
  neutral: 'bg-ws-fill text-ws-grey',
};

/** Small coloured label: "WTS 1,3k", "+4,2%", "Full set". */
export function Pill({
  tone = 'neutral',
  size = 'sm',
  className,
  children,
}: {
  tone?: PillTone;
  size?: 'xs' | 'sm' | 'md';
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      className={cn(
        'inline-flex items-center whitespace-nowrap rounded-md font-semibold',
        size === 'xs' && 'px-1.5 py-0.5 text-[11px]',
        size === 'sm' && 'px-2 py-1 text-[13px]',
        size === 'md' && 'rounded-full px-3.5 py-1.5 text-[16px]',
        PILL_TONES[tone],
        className
      )}
    >
      {children}
    </span>
  );
}

/** Grey two-letter country code box ("HK", "DE"). */
export function CountryCode({ code, className }: { code: string; className?: string }) {
  return (
    <span
      className={cn(
        'inline-flex h-[18px] min-w-[26px] items-center justify-center rounded bg-ws-fill px-1 text-[11px] font-semibold uppercase text-ws-text',
        className
      )}
    >
      {code}
    </span>
  );
}

/** Grey track with a white sliding selection (WTS/WTB, 1W/1M/…). */
export function Segmented<T extends string>({
  options,
  value,
  onChange,
  className,
  size = 'md',
}: {
  options: ReadonlyArray<{ value: T; label: ReactNode }>;
  value: T;
  onChange: (value: T) => void;
  className?: string;
  size?: 'sm' | 'md';
}) {
  return (
    <div className={cn('inline-flex rounded-xl bg-ws-fill p-1', className)} role="tablist">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="tab"
          aria-selected={o.value === value}
          onClick={() => onChange(o.value)}
          className={cn(
            'flex-1 rounded-lg font-semibold transition',
            size === 'md' ? 'px-7 py-2 text-[15px]' : 'px-3 py-1.5 text-[14px]',
            o.value === value
              ? 'bg-white text-ws-text shadow-sm'
              : 'text-ws-grey hover:text-ws-text'
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** Rounded filter chip. `filled` = grey background (active sort), otherwise outlined. */
export function Chip({
  filled,
  className,
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { filled?: boolean }) {
  return (
    <button
      type="button"
      className={cn(
        'inline-flex h-10 items-center gap-1.5 whitespace-nowrap rounded-full px-4 text-[15px] font-semibold text-ws-text transition',
        filled ? 'bg-ws-fill hover:bg-ws-line' : 'border border-ws-border bg-white hover:bg-ws-fill',
        className
      )}
      {...props}
    >
      {children}
    </button>
  );
}

/** Native select styled as a chip ("EUR ⌄", "Show Top movers ⌄"). */
export function SelectChip<T extends string>({
  value,
  options,
  onChange,
  prefix,
  className,
  variant = 'filled',
  ariaLabel,
}: {
  value: T;
  options: ReadonlyArray<{ value: T; label: string }>;
  onChange: (value: T) => void;
  prefix?: string;
  className?: string;
  variant?: 'filled' | 'outlined';
  ariaLabel?: string;
}) {
  const current = options.find((o) => o.value === value)?.label ?? value;
  return (
    <label
      className={cn(
        'relative inline-flex h-10 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-xl px-4 text-[15px] font-semibold text-ws-text',
        variant === 'filled' ? 'bg-ws-fill hover:bg-ws-line' : 'border border-ws-border bg-white hover:bg-ws-fill',
        className
      )}
    >
      {prefix && <span className="font-normal text-ws-grey">{prefix}</span>}
      <span>{current}</span>
      <ChevronDown className="h-3.5 w-3.5" />
      <select
        aria-label={ariaLabel ?? prefix ?? 'Select'}
        className="absolute inset-0 cursor-pointer opacity-0"
        value={value}
        onChange={(e) => onChange(e.target.value as T)}
      >
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  );
}

export const CURRENCY_OPTIONS = SUPPORTED_CURRENCIES.map((c) => ({ value: c, label: c })) as ReadonlyArray<{
  value: AppCurrency;
  label: string;
}>;

/** Grey shimmer block for loading states. */
export function Skeleton({ className }: { className?: string }) {
  return <div className={cn('animate-pulse rounded-lg bg-ws-fill', className)} />;
}

/** Centered message for empty lists and errors. */
export function EmptyState({
  icon,
  title,
  text,
  action,
}: {
  icon?: ReactNode;
  title: string;
  text?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-16 text-center">
      {icon && (
        <div className="mb-4 flex h-14 w-14 items-center justify-center rounded-full bg-ws-blue-light text-ws-blue">
          {icon}
        </div>
      )}
      <p className="text-[17px] font-semibold text-ws-text">{title}</p>
      {text && <p className="mt-1 max-w-sm text-[15px] text-ws-grey">{text}</p>}
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}

/** Text input matching the login card (grey fill, 52px). */
export const inputClass =
  'h-[52px] w-full rounded-xl border border-ws-border bg-ws-fill/60 px-4 text-[16px] text-ws-text placeholder:text-ws-grey focus:border-ws-blue focus:bg-white focus:outline-none';
