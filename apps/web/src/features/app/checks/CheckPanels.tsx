/** Right-hand panels of the three checks plus the two report detail views. */
import { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { AlertTriangle, Check, ChevronRight, Info, Maximize2, X } from 'lucide-react';
import { useAuthStore } from '@watchsphere/shared/stores';

import { Skeleton } from '@/components/ws/ui';

import {
  type BraceletResult,
  type DealerNumberDetail,
  type PhoneCheckResult,
  type SerialCheckResult,
  type SerialReportDetail,
  braceletState,
  checkBracelets,
  checkPhone,
  checkSerial,
  defaultDialCountry,
  displayNumber,
  errorMessage,
  errorStatus,
  fetchDealerNumber,
  fetchSerialReport,
  formatDay,
  formatDayTime,
  matchTitle,
  primaryMatch,
  serialState,
  stolenMatches,
} from './checksModel';
import {
  CheckField,
  ContactTeamButton,
  DatabaseNote,
  DialSelect,
  GreyNote,
  Hint,
  InfoCard,
  InlineError,
  LabelRows,
  RedChip,
  ResultCard,
  SectionTitle,
  SubmitButton,
} from './parts';

const REPORTS_BASE = '/app/checks';

function useOpenReport() {
  const navigate = useNavigate();
  return (path: 'serial-report' | 'dealer-number', id: string) =>
    navigate(`${REPORTS_BASE}/${path}?id=${encodeURIComponent(id)}`);
}

// ---------------------------------------------------------------------------------------------
// Serial number
// ---------------------------------------------------------------------------------------------

export function SerialPanel() {
  const openReport = useOpenReport();
  const [serial, setSerial] = useState('');
  const [result, setResult] = useState<SerialCheckResult | null>(null);
  const [checkedFor, setCheckedFor] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async () => {
    const value = serial.trim();
    if (!value || loading) return;
    setLoading(true);
    setError(null);
    try {
      setResult(await checkSerial(value));
      setCheckedFor(value);
    } catch (e) {
      setResult(null);
      setError(errorMessage(e, 'The check did not work. Please try again.'));
    } finally {
      setLoading(false);
    }
  };

  const state = result ? serialState(result.matches) : null;
  const shown = result?.serial?.trim() || checkedFor;
  const first = result ? primaryMatch(result.matches) : undefined;
  const warn = <AlertTriangle className="h-5 w-5" />;

  return (
    <div>
      <CheckField
        value={serial}
        onChange={(t) => {
          setSerial(t);
          if (result) setResult(null);
        }}
        onClear={() => {
          setSerial('');
          setResult(null);
          setError(null);
        }}
        onSubmit={run}
        placeholder="Serial number"
        uppercase
      />
      <Hint>
        Shows if the serial number is reported as stolen, counterfeit or with fake papers in the
        WatchSphere database.
      </Hint>
      <div className="mt-4">
        <SubmitButton label="Check" onClick={run} loading={loading} disabled={!serial.trim()} />
      </div>

      <div className="mt-5">
        {error && <InlineError message={error} />}

        {result && state === 'clear' && (
          <ResultCard
            tone="green"
            icon={<Check className="h-5 w-5" />}
            title="No reports"
            text={`${shown} is not reported as stolen, counterfeit or with fake papers in the WatchSphere database.`}
            checkedAt={formatDayTime(result.checked_at)}
          />
        )}

        {state === 'stolen-single' && first && (
          <ResultCard
            tone="red"
            icon={warn}
            title="Reported as stolen"
            text="This watch has been reported as stolen in the WatchSphere database."
            link={{ label: 'View report', onClick: () => openReport('serial-report', first.id) }}
          />
        )}

        {state === 'stolen-multi' && result && (
          <ResultCard
            tone="red"
            icon={warn}
            title="Reported as stolen"
            text={`A watch with serial ${shown} is reported in the WatchSphere database. Compare the reference with the watch in front of you.`}
          >
            <div className="mt-3 divide-y divide-ws-red/20 border-t border-ws-red/20">
              {stolenMatches(result.matches).map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => openReport('serial-report', m.id)}
                  className="flex w-full items-center gap-2 py-3 text-left"
                >
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[15px] font-semibold text-ws-text">
                      {matchTitle(m)}
                    </span>
                    <span className="block text-[13px] text-ws-grey">
                      {[
                        m.reported_at ? `Reported ${formatDay(m.reported_at)}` : '',
                        m.location ?? '',
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </span>
                  </span>
                  <ChevronRight className="h-4 w-4 text-ws-grey" />
                </button>
              ))}
            </div>
          </ResultCard>
        )}

        {state === 'counterfeit' && first && (
          <ResultCard
            tone="red"
            icon={warn}
            title="Reported as counterfeit"
            text="This serial number has been seen on a counterfeit or Frankenstein watch and is reported in the WatchSphere database."
            secondary="A genuine watch with this serial also exists. This does not mean the watch in front of you is fake – but check it with extra care."
            link={{ label: 'View report', onClick: () => openReport('serial-report', first.id) }}
          />
        )}

        {state === 'fake-papers' && first && (
          <ResultCard
            tone="red"
            icon={warn}
            title="Reported with fake papers"
            text="This serial number has been seen with fake papers (warranty card or certificate) and is reported in the WatchSphere database."
            secondary="This does not mean the watch or its papers are fake – but check the warranty card and certificate with extra care."
            link={{ label: 'View report', onClick: () => openReport('serial-report', first.id) }}
          />
        )}
      </div>

      <DatabaseNote />
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// Dealer number
// ---------------------------------------------------------------------------------------------

export function PhonePanel() {
  const openReport = useOpenReport();
  const user = useAuthStore((s) => s.user);
  const [country, setCountry] = useState(() => defaultDialCountry(user?.whatsapp_phone));
  const [number, setNumber] = useState('');
  const [result, setResult] = useState<PhoneCheckResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async () => {
    if (!number.trim() || loading) return;
    setLoading(true);
    setError(null);
    try {
      setResult(await checkPhone(country.code, number.trim()));
    } catch (e) {
      setResult(null);
      setError(errorMessage(e, 'Enter a valid phone number and try again.'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div>
      <div className="flex items-center gap-2">
        <DialSelect value={country} onChange={setCountry} />
        <CheckField
          className="flex-1"
          value={number}
          onChange={(t) => {
            setNumber(t);
            if (result) setResult(null);
          }}
          onClear={() => {
            setNumber('');
            setResult(null);
            setError(null);
          }}
          onSubmit={run}
          placeholder="6123 4567"
          type="tel"
          inputMode="tel"
        />
      </div>
      <Hint>
        Select the country code, then enter the number. Shows if it is verified, has no reports or
        is reported as a scammer in the WatchSphere database.
      </Hint>
      <div className="mt-4">
        <SubmitButton label="Check" onClick={run} loading={loading} disabled={!number.trim()} />
      </div>

      <div className="mt-5">
        {error && <InlineError message={error} />}

        {result?.state === 'scammer' && (
          <ResultCard
            tone="red"
            icon={<AlertTriangle className="h-5 w-5" />}
            title="Reported as scammer"
            text="This number has been reported as a scammer in the WatchSphere database."
            link={
              result.report_id
                ? {
                    label: 'View reason',
                    onClick: () => openReport('dealer-number', String(result.report_id)),
                  }
                : undefined
            }
          />
        )}

        {result?.state === 'verified' && (
          <div className="flex flex-col items-center rounded-2xl border border-ws-border bg-white px-6 py-8 text-center">
            <span className="flex h-16 w-16 items-center justify-center rounded-full bg-ws-blue text-white">
              <Check className="h-9 w-9" strokeWidth={3} />
            </span>
            <p className="mt-4 text-[20px] font-bold text-ws-text">Verified dealer</p>
            <p className="mt-1 text-[15px] text-ws-grey">
              This number belongs to a dealer verified in the WatchSphere database.
            </p>
          </div>
        )}

        {result?.state === 'none' && (
          <ResultCard
            tone="grey"
            icon={<Info className="h-5 w-5" />}
            title="No reports"
            text="This number has no scammer reports in the WatchSphere database, but it is not verified either. Trade with the usual care."
            checkedAt={formatDayTime(result.checked_at)}
          />
        )}
      </div>

      <DatabaseNote />
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// Links (bracelets)
// ---------------------------------------------------------------------------------------------

function BraceletCard({
  bracelet,
  reference,
  onOpen,
}: {
  bracelet: BraceletResult['bracelets'][number];
  reference: string;
  onOpen: (photo: string, title: string, links: number | null) => void;
}) {
  const photo = bracelet.photo_url || bracelet.photo_thumb_url;
  return (
    <div className="mt-4 rounded-2xl border border-ws-border bg-white p-5">
      <p className="text-[17px] font-bold text-ws-text">{bracelet.name}</p>
      {photo && (
        <button
          type="button"
          aria-label={`${bracelet.name} photo, full screen`}
          onClick={() => onOpen(photo, `${bracelet.name} · ${reference}`, bracelet.full_links)}
          className="relative mt-3 block h-52 w-full overflow-hidden rounded-xl bg-ws-fill"
        >
          <img
            src={bracelet.photo_thumb_url || photo}
            alt={bracelet.name}
            className="h-full w-full object-contain"
          />
          <span className="absolute bottom-2 right-2 flex h-7 w-7 items-center justify-center rounded-full bg-black/55 text-white">
            <Maximize2 className="h-3.5 w-3.5" />
          </span>
        </button>
      )}
      <div className="mt-3 flex items-center justify-between border-t border-ws-line pt-3">
        <span className="text-[15px] text-ws-grey">Full links</span>
        <span className="text-[18px] font-bold text-ws-text">{bracelet.full_links ?? '–'}</span>
      </div>
      {bracelet.notes && (
        <div className="mt-3 border-t border-ws-line pt-3">
          <p className="text-[13px] text-ws-grey">Notes</p>
          <p className="mt-1 text-[14px] leading-relaxed text-ws-text">{bracelet.notes}</p>
        </div>
      )}
    </div>
  );
}

/** Full-screen bracelet photo viewer (full resolution after the thumbnail). */
function PhotoViewer({
  photo,
  title,
  links,
  onClose,
}: {
  photo: string;
  title: string;
  links: number | null;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={title}
      className="fixed inset-0 z-50 flex flex-col bg-black"
      onClick={onClose}
    >
      <div className="flex items-center justify-between gap-3 p-4 text-white">
        <button
          type="button"
          aria-label="Close"
          onClick={onClose}
          className="flex h-9 w-9 items-center justify-center rounded-full bg-white/20"
        >
          <X className="h-5 w-5" />
        </button>
        <p className="min-w-0 flex-1 truncate text-center text-[15px] font-semibold">{title}</p>
        <span className="w-9" />
      </div>
      <div className="flex min-h-0 flex-1 items-center justify-center p-4">
        <img src={photo} alt={title} className="max-h-full max-w-full object-contain" />
      </div>
      {links != null && (
        <div className="flex justify-center pb-6">
          <span className="rounded-full bg-white/20 px-4 py-1.5 text-[13px] font-medium text-white">
            Full links: {links}
          </span>
        </div>
      )}
    </div>
  );
}

export function LinksPanel() {
  const [reference, setReference] = useState('');
  const [result, setResult] = useState<BraceletResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [viewer, setViewer] = useState<{ photo: string; title: string; links: number | null }>();

  const run = async () => {
    const q = reference.trim();
    if (!q || loading) return;
    setLoading(true);
    setError(null);
    try {
      setResult(await checkBracelets(q));
    } catch (e) {
      setResult(null);
      setError(
        errorStatus(e) === 404
          ? 'We could not find this reference. Check the number and try again.'
          : errorMessage(e, 'The check did not work. Please try again.')
      );
    } finally {
      setLoading(false);
    }
  };

  const state = braceletState(result);

  return (
    <div>
      <CheckField
        value={reference}
        onChange={(t) => {
          setReference(t);
          if (result) setResult(null);
        }}
        onClear={() => {
          setReference('');
          setResult(null);
          setError(null);
        }}
        onSubmit={run}
        placeholder="Reference, e.g. 126334"
        uppercase
      />
      <Hint>
        Shows the bracelets available for this reference and how many links a full bracelet has.
      </Hint>
      <div className="mt-4">
        <SubmitButton label="Check" onClick={run} loading={loading} disabled={!reference.trim()} />
      </div>

      <div className="mt-5">
        {error && <InlineError message={error} />}

        {result && state === 'cards' && (
          <>
            <InfoCard>
              <p className="text-[17px] font-bold text-ws-text">
                {[result.brand, result.model].filter(Boolean).join(' ') || result.reference}
              </p>
              <p className="text-[14px] text-ws-grey">Reference: {result.reference}</p>
              <p className="text-[14px] text-ws-grey">
                Bracelets: {result.bracelets.map((b) => b.name).join(' · ')}
              </p>
            </InfoCard>
            {result.bracelets.map((b) => (
              <BraceletCard
                key={b.id}
                bracelet={b}
                reference={result.reference}
                onOpen={(photo, title, links) => setViewer({ photo, title, links })}
              />
            ))}
          </>
        )}

        {result && state === 'no-data' && (
          <ResultCard
            tone="grey"
            icon={<Info className="h-5 w-5" />}
            title="No bracelet data yet"
            text="We will add the bracelet data for this reference soon."
          />
        )}
      </div>

      <DatabaseNote />
      {viewer && <PhotoViewer {...viewer} onClose={() => setViewer(undefined)} />}
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// Report detail views (/app/checks/serial-report?id=…, /app/checks/dealer-number?id=…)
// ---------------------------------------------------------------------------------------------

const CHIP: Record<string, string> = {
  stolen: 'Reported as stolen',
  counterfeit: 'Reported as counterfeit',
  frankenstein: 'Reported as Frankenstein',
  fake_papers: 'Reported with fake papers',
};

function useReport<T>(load: (id: string) => Promise<T>) {
  const [params] = useSearchParams();
  const id = params.get('id') ?? '';
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let alive = true;
    setLoading(true);
    setFailed(false);
    setData(null);
    if (!id) {
      setLoading(false);
      setFailed(true);
      return;
    }
    load(id)
      .then((d) => alive && setData(d))
      .catch(() => alive && setFailed(true))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);
  return { data, loading, failed };
}

function DetailsCard({ text }: { text: string }) {
  return (
    <>
      <SectionTitle>Details</SectionTitle>
      <div className="rounded-2xl border border-ws-border bg-white p-5 text-[15px] leading-relaxed text-ws-text">
        {text}
      </div>
    </>
  );
}

export function SerialReportView() {
  const { data: r, loading, failed } = useReport<SerialReportDetail>(fetchSerialReport);
  return (
    <div>
      {loading && (
        <div className="space-y-3">
          <Skeleton className="h-24 w-full rounded-2xl" />
          <Skeleton className="h-40 w-full rounded-2xl" />
        </div>
      )}
      {!r && failed && <InlineError message="This report is not available." />}
      {r && (
        <>
          <InfoCard>
            <p className="text-[17px] font-bold text-ws-text">
              {[r.brand, r.model].filter(Boolean).join(' ') || 'Reported watch'}
            </p>
            {r.reference && <p className="text-[14px] text-ws-grey">Reference: {r.reference}</p>}
            <p className="text-[14px] text-ws-grey">Serial: {r.serial}</p>
            <RedChip label={CHIP[r.type] ?? 'Reported'} />
          </InfoCard>
          <LabelRows
            rows={[
              ['How', r.how_stolen_label],
              ['Date of theft', formatDay(r.date_of_incident)],
              ['Location', r.location],
              ['Reported on', formatDay(r.reported_at)],
            ]}
          />
          {r.details && <DetailsCard text={r.details} />}
          <GreyNote>
            The reporter's identity is not shown. The WatchSphere team can put you in contact if you
            have information about this watch.
          </GreyNote>
          <ContactTeamButton />
          <DatabaseNote />
        </>
      )}
    </div>
  );
}

export function DealerNumberView() {
  const { data: r, loading, failed } = useReport<DealerNumberDetail>(fetchDealerNumber);
  return (
    <div>
      {loading && <Skeleton className="h-28 w-full rounded-2xl" />}
      {!r && failed && <InlineError message="This report is not available." />}
      {r && (
        <>
          <InfoCard>
            <p className="text-[18px] font-bold text-ws-text">
              {displayNumber(r.country_code, r.phone)}
            </p>
            {r.country && <p className="text-[14px] text-ws-grey">Country: {r.country}</p>}
            <RedChip label="Reported as scammer" />
          </InfoCard>
          {r.details && <DetailsCard text={r.details} />}
          <GreyNote>
            The reporter's identity is not shown. The WatchSphere team can put you in contact if you
            have information about this number.
          </GreyNote>
          <ContactTeamButton />
          <DatabaseNote />
        </>
      )}
    </div>
  );
}
