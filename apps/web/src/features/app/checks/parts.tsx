/** Small building blocks shared by the Checks panels (result cards, fields, pickers, photos). */
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { ChevronDown, ImagePlus, Info, Loader2, Search, X } from 'lucide-react';

import { api } from '@/services/api';
import { cn } from '@/lib/utils';
import { PrimaryButton, inputClass } from '@/components/ws/ui';
import {
  DIAL_COUNTRIES,
  dialLabel,
  flagEmoji,
  type DialCountry,
} from '@/features/admin/components/checks/countries';

import { DB_NOTE, fetchChecksConfig } from './checksModel';

export type Tone = 'green' | 'red' | 'grey';

const TONES: Record<Tone, { box: string; icon: string }> = {
  green: { box: 'bg-ws-green-light', icon: 'bg-ws-green/15 text-ws-green-text' },
  red: { box: 'bg-ws-red-light', icon: 'bg-ws-red/15 text-ws-red-text' },
  grey: { box: 'bg-ws-fill', icon: 'bg-white text-ws-grey' },
};

/** Coloured result box: icon, title, text, optional secondary note and "View report" link. */
export function ResultCard({
  tone,
  icon,
  title,
  text,
  secondary,
  checkedAt,
  link,
  children,
}: {
  tone: Tone;
  icon: ReactNode;
  title: string;
  text: string;
  secondary?: string;
  checkedAt?: string;
  link?: { label: string; onClick: () => void };
  children?: ReactNode;
}) {
  const t = TONES[tone];
  return (
    <div className={cn('rounded-2xl p-5', t.box)} role="status">
      <div className="flex items-start gap-3">
        <span
          className={cn('flex h-10 w-10 shrink-0 items-center justify-center rounded-full', t.icon)}
        >
          {icon}
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-[18px] font-bold text-ws-text">{title}</p>
          <p className="mt-1 text-[15px] leading-relaxed text-ws-text">{text}</p>
          {secondary && (
            <p className="mt-2 text-[14px] leading-relaxed text-ws-grey">{secondary}</p>
          )}
          {checkedAt && <p className="mt-2 text-[13px] text-ws-grey">Checked {checkedAt}</p>}
          {link && (
            <button
              type="button"
              onClick={link.onClick}
              className="mt-3 text-[15px] font-semibold text-ws-blue hover:underline"
            >
              {link.label}
            </button>
          )}
        </div>
      </div>
      {children}
    </div>
  );
}

/** White summary card at the top of a detail view. */
export function InfoCard({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-2xl border border-ws-border bg-white p-5">
      <div className="flex flex-col items-start gap-1">{children}</div>
    </div>
  );
}

export function RedChip({ label }: { label: string }) {
  return (
    <span className="mt-2 inline-flex rounded-full bg-ws-red-light px-3 py-1 text-[13px] font-semibold text-ws-red-text">
      {label}
    </span>
  );
}

export function SectionTitle({ children }: { children: ReactNode }) {
  return <h3 className="mb-2 mt-6 text-[15px] font-bold text-ws-text">{children}</h3>;
}

/** Label / value rows; rows without a value are skipped. */
export function LabelRows({ rows }: { rows: Array<[string, string | null | undefined]> }) {
  const shown = rows.filter(([, v]) => v);
  if (shown.length === 0) return null;
  return (
    <dl className="mt-4 divide-y divide-ws-line rounded-2xl border border-ws-border bg-white px-5">
      {shown.map(([k, v]) => (
        <div key={k} className="flex items-center justify-between gap-4 py-3 text-[15px]">
          <dt className="text-ws-grey">{k}</dt>
          <dd className="text-right font-medium text-ws-text">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function GreyNote({ children }: { children: ReactNode }) {
  return (
    <p className="mt-4 rounded-xl bg-ws-fill px-4 py-3 text-[13px] leading-relaxed text-ws-grey">
      {children}
    </p>
  );
}

/** Footnote under every check: "All checks are based on the WatchSphere database only…". */
export function DatabaseNote({ text = DB_NOTE }: { text?: string }) {
  return (
    <p className="mt-6 flex items-start gap-2 text-[13px] leading-relaxed text-ws-grey">
      <Info className="mt-0.5 h-4 w-4 shrink-0" />
      <span>{text}</span>
    </p>
  );
}

export function InlineError({ message }: { message: string }) {
  return (
    <p
      role="alert"
      className="mt-3 rounded-xl bg-ws-red-light px-4 py-3 text-[14px] font-medium text-ws-red-text"
    >
      {message}
    </p>
  );
}

export function Hint({ children }: { children: ReactNode }) {
  return <p className="mt-3 text-[14px] leading-relaxed text-ws-grey">{children}</p>;
}

export function IntroText({ children }: { children: ReactNode }) {
  return <p className="mb-5 text-[15px] leading-relaxed text-ws-grey">{children}</p>;
}

export function FieldLabel({ children, required }: { children: ReactNode; required?: boolean }) {
  return (
    <label className="mb-2 mt-5 block text-[14px] font-semibold text-ws-text">
      {children}
      {required && <span className="text-ws-red-text"> *</span>}
    </label>
  );
}

/** Text input with a clear (x) button. */
export function CheckField({
  value,
  onChange,
  onClear,
  onSubmit,
  placeholder,
  type = 'text',
  inputMode,
  uppercase,
  className,
  ariaLabel,
}: {
  value: string;
  onChange: (v: string) => void;
  onClear?: () => void;
  onSubmit?: () => void;
  placeholder?: string;
  type?: string;
  inputMode?: 'text' | 'tel' | 'numeric';
  uppercase?: boolean;
  className?: string;
  ariaLabel?: string;
}) {
  return (
    <div className={cn('relative', className)}>
      <input
        type={type}
        inputMode={inputMode}
        value={value}
        aria-label={ariaLabel ?? placeholder}
        placeholder={placeholder}
        autoCapitalize={uppercase ? 'characters' : 'off'}
        autoCorrect="off"
        onChange={(e) => onChange(uppercase ? e.target.value.toUpperCase() : e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && onSubmit) onSubmit();
        }}
        className={cn(inputClass, onClear && value && 'pr-11')}
      />
      {onClear && value && (
        <button
          type="button"
          aria-label="Clear"
          onClick={onClear}
          className="absolute right-3 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-full bg-ws-line text-ws-grey hover:text-ws-text"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      )}
    </div>
  );
}

export function DetailsBox({
  value,
  onChange,
  placeholder,
  rows = 5,
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder: string;
  rows?: number;
}) {
  return (
    <textarea
      value={value}
      rows={rows}
      aria-label="Details"
      placeholder={placeholder}
      onChange={(e) => onChange(e.target.value)}
      className="w-full resize-y rounded-xl border border-ws-border bg-ws-fill/60 px-4 py-3 text-[16px] text-ws-text placeholder:text-ws-grey focus:border-ws-blue focus:bg-white focus:outline-none"
    />
  );
}

export function SubmitButton({
  label,
  loading,
  disabled,
  onClick,
}: {
  label: string;
  loading?: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <PrimaryButton className="w-full" onClick={onClick} disabled={disabled || loading}>
      {loading && <Loader2 className="h-4 w-4 animate-spin" />}
      {label}
    </PrimaryButton>
  );
}

/** Country-code box: native select, shows "flag +852". */
export function DialSelect({
  value,
  onChange,
}: {
  value: DialCountry;
  onChange: (c: DialCountry) => void;
}) {
  return (
    <label className="relative inline-flex h-[52px] shrink-0 cursor-pointer items-center gap-1.5 rounded-xl border border-ws-border bg-ws-fill/60 px-3 text-[16px] font-semibold text-ws-text hover:bg-ws-fill">
      <span aria-hidden>{flagEmoji(value.iso)}</span>
      <span>{value.code}</span>
      <ChevronDown className="h-3.5 w-3.5 text-ws-grey" />
      <select
        aria-label="Country code"
        className="absolute inset-0 cursor-pointer opacity-0"
        value={value.iso}
        onChange={(e) => {
          const c = DIAL_COUNTRIES.find((x) => x.iso === e.target.value);
          if (c) onChange(c);
        }}
      >
        {DIAL_COUNTRIES.map((c) => (
          <option key={c.iso} value={c.iso}>
            {dialLabel(c)}
          </option>
        ))}
      </select>
    </label>
  );
}

/** Country select for "Location" (name only, optional). */
export function CountrySelect({
  value,
  onChange,
}: {
  value: string;
  onChange: (name: string) => void;
}) {
  return (
    <div className="relative">
      <select
        aria-label="Location"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={cn(inputClass, 'appearance-none pr-10', !value && 'text-ws-grey')}
      >
        <option value="">Not specified</option>
        {DIAL_COUNTRIES.map((c) => (
          <option key={c.iso} value={c.name}>
            {flagEmoji(c.iso)} {c.name}
          </option>
        ))}
      </select>
      <ChevronDown className="pointer-events-none absolute right-4 top-1/2 h-4 w-4 -translate-y-1/2 text-ws-grey" />
    </div>
  );
}

export interface PickedReference {
  reference: string;
  brand: string | null;
  model: string | null;
}

/** Reference picker backed by the Market alias search, with manual entry as a fallback. */
export function ReferencePicker({
  value,
  onChange,
}: {
  value: PickedReference | null;
  onChange: (v: PickedReference | null) => void;
}) {
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const [hits, setHits] = useState<PickedReference[]>([]);
  const [loading, setLoading] = useState(false);
  const requestId = useRef(0);

  useEffect(() => {
    const q = query.trim();
    if (!open || !q) {
      setHits([]);
      setLoading(false);
      return;
    }
    const id = ++requestId.current;
    setLoading(true);
    const timer = setTimeout(async () => {
      try {
        const res = await api.get('/market/search', { params: { q } });
        if (id !== requestId.current) return;
        const list: unknown[] = Array.isArray(res.data) ? res.data : (res.data?.items ?? []);
        const seen = new Set<string>();
        const next: PickedReference[] = [];
        for (const raw of list as Array<Record<string, unknown>>) {
          const reference = typeof raw.reference === 'string' ? raw.reference : '';
          if (!reference || seen.has(reference)) continue;
          seen.add(reference);
          next.push({
            reference,
            brand: typeof raw.brand === 'string' ? raw.brand : null,
            model: typeof raw.model === 'string' ? raw.model : null,
          });
        }
        setHits(next);
      } catch {
        if (id === requestId.current) setHits([]);
      } finally {
        if (id === requestId.current) setLoading(false);
      }
    }, 250);
    return () => clearTimeout(timer);
  }, [query, open]);

  const pick = (v: PickedReference) => {
    onChange(v);
    setOpen(false);
    setQuery('');
  };

  if (value && !open) {
    return (
      <div className="flex min-h-[52px] items-center justify-between gap-3 rounded-xl border border-ws-border bg-ws-fill/60 px-4 py-2">
        <div className="min-w-0">
          <p className="truncate text-[16px] font-semibold text-ws-text">{value.reference}</p>
          {(value.brand || value.model) && (
            <p className="truncate text-[13px] text-ws-grey">
              {[value.brand, value.model].filter(Boolean).join(' ')}
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="shrink-0 text-[14px] font-semibold text-ws-blue hover:underline"
        >
          Change
        </button>
      </div>
    );
  }

  return (
    <div className="relative">
      <Search className="pointer-events-none absolute left-4 top-1/2 h-4 w-4 -translate-y-1/2 text-ws-grey" />
      <input
        value={query}
        aria-label="Reference"
        placeholder="Search reference, model or brand"
        autoCapitalize="characters"
        autoCorrect="off"
        onFocus={() => setOpen(true)}
        onChange={(e) => {
          setOpen(true);
          setQuery(e.target.value);
        }}
        className={cn(inputClass, 'pl-11')}
      />
      {open && query.trim() && (
        <div className="absolute z-20 mt-1 max-h-72 w-full overflow-auto rounded-xl border border-ws-border bg-white shadow-lg">
          {loading && (
            <p className="flex items-center gap-2 px-4 py-3 text-[14px] text-ws-grey">
              <Loader2 className="h-4 w-4 animate-spin" /> Searching
            </p>
          )}
          {!loading && hits.length === 0 && (
            <p className="px-4 py-3 text-[14px] text-ws-grey">No reference found.</p>
          )}
          {hits.map((h) => (
            <button
              key={h.reference}
              type="button"
              onClick={() => pick(h)}
              className="block w-full px-4 py-2.5 text-left hover:bg-ws-fill"
            >
              <span className="block text-[15px] font-semibold text-ws-text">{h.reference}</span>
              <span className="block text-[13px] text-ws-grey">
                {[h.brand, h.model].filter(Boolean).join(' ')}
              </span>
            </button>
          ))}
          <button
            type="button"
            onClick={() => pick({ reference: query.trim(), brand: null, model: null })}
            className="block w-full border-t border-ws-line px-4 py-2.5 text-left text-[15px] font-semibold text-ws-blue hover:bg-ws-fill"
          >
            Use "{query.trim()}" as typed
          </button>
        </div>
      )}
    </div>
  );
}

const MAX_PHOTOS = 6;

/** Dashed "Add photos or documents (optional)" button with thumbnails (max 6). */
export function PhotoPicker({
  photos,
  onChange,
}: {
  photos: File[];
  onChange: (files: File[]) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [previews, setPreviews] = useState<string[]>([]);

  useEffect(() => {
    const urls = photos.map((f) => URL.createObjectURL(f));
    setPreviews(urls);
    return () => urls.forEach((u) => URL.revokeObjectURL(u));
  }, [photos]);

  return (
    <div className="mt-5">
      <input
        ref={input}
        type="file"
        accept="image/*"
        multiple
        hidden
        onChange={(e) => {
          const picked = Array.from(e.target.files ?? []);
          onChange([...photos, ...picked].slice(0, MAX_PHOTOS));
          e.target.value = '';
        }}
      />
      <button
        type="button"
        disabled={photos.length >= MAX_PHOTOS}
        onClick={() => input.current?.click()}
        className="flex h-12 w-full items-center justify-center gap-2 rounded-xl border-[1.5px] border-dashed border-ws-blue text-[15px] font-semibold text-ws-blue hover:bg-ws-blue-light disabled:opacity-50"
      >
        <ImagePlus className="h-4 w-4" />
        Add photos or documents (optional)
      </button>
      {photos.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-3">
          {photos.map((f, i) => (
            <div key={`${f.name}-${i}`} className="relative">
              <img src={previews[i]} alt={f.name} className="h-20 w-20 rounded-xl object-cover" />
              <button
                type="button"
                aria-label="Remove photo"
                onClick={() => onChange(photos.filter((_, j) => j !== i))}
                className="absolute -right-1.5 -top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-ws-black text-white"
              >
                <X className="h-3 w-3" />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** Opens WhatsApp with the WatchSphere team (number from /checks/config). */
export function ContactTeamButton() {
  const [number, setNumber] = useState<string>(
    (import.meta.env.VITE_SUPPORT_WHATSAPP as string | undefined) ?? ''
  );
  const [missing, setMissing] = useState(false);
  useEffect(() => {
    let alive = true;
    fetchChecksConfig()
      .then((c) => {
        if (alive && c.support_whatsapp) setNumber(c.support_whatsapp);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);
  const open = () => {
    const digits = number.replace(/[^0-9]/g, '');
    if (!digits) {
      setMissing(true);
      return;
    }
    window.open(`https://wa.me/${digits}`, '_blank', 'noopener');
  };
  return (
    <div className="mt-6">
      <PrimaryButton className="w-full" onClick={open}>
        Contact WatchSphere team
      </PrimaryButton>
      {missing && <InlineError message="The team number is not available right now." />}
    </div>
  );
}
