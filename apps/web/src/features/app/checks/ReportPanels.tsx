/** Report forms (stolen serial, scammer, counterfeit) and the "Report submitted" confirmation. */
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Check } from 'lucide-react';
import { useAuthStore } from '@watchsphere/shared/stores';

import { PrimaryButton, inputClass } from '@/components/ws/ui';
import { cn } from '@/lib/utils';

import {
  type ReportKind,
  type SubmittedReport,
  defaultDialCountry,
  errorMessage,
  submitReport,
  uploadReportPhoto,
} from './checksModel';
import {
  CheckField,
  CountrySelect,
  DetailsBox,
  DialSelect,
  FieldLabel,
  GreyNote,
  InlineError,
  IntroText,
  PhotoPicker,
  type PickedReference,
  ReferencePicker,
  SubmitButton,
} from './parts';

const REVIEW_NOTE =
  'Reports are checked by the WatchSphere team before they appear in Checks. False reports lead to account suspension.';

/** Uploads the photos, posts the report and hands back the confirmation. */
function useSubmitReport(kind: ReportKind, onDone: (r: SubmittedReport) => void) {
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (payload: Record<string, unknown>, photos: File[] = []) => {
    setSubmitting(true);
    setError(null);
    try {
      const urls: string[] = [];
      for (const file of photos) {
        const url = await uploadReportPhoto(file);
        if (url) urls.push(url);
      }
      const body = kind === 'scammer' ? payload : { ...payload, photo_urls: urls };
      onDone(await submitReport(kind, body));
    } catch (e) {
      setError(errorMessage(e, 'The report could not be sent. Please try again.'));
    } finally {
      setSubmitting(false);
    }
  };
  return { submit, submitting, error };
}

/** Same confirmation for all three report types. Done goes back to the Checks list. */
export function ReportSubmitted({ report }: { report: SubmittedReport }) {
  const navigate = useNavigate();
  return (
    <div className="flex flex-col items-center px-2 py-6 text-center">
      <span className="flex h-20 w-20 items-center justify-center rounded-full bg-ws-blue text-white">
        <Check className="h-11 w-11" strokeWidth={3} />
      </span>
      <h2 className="mt-5 text-[24px] font-bold text-ws-text">Report submitted</h2>
      <p className="mt-2 max-w-md text-[15px] leading-relaxed text-ws-grey">
        Thank you. Our team reviews every report before it appears in Checks – usually within 24
        hours. You will get a notification in Activity once it is published.
      </p>
      <div className="mt-6 w-full max-w-md rounded-2xl border border-ws-border bg-white p-5 text-left">
        <p className="text-[13px] font-medium text-ws-grey">Your report</p>
        <p className="mt-1 text-[17px] font-bold text-ws-text">{report.summary}</p>
        <p className="text-[14px] text-ws-grey">{report.subtitle}</p>
      </div>
      <PrimaryButton className="mt-6 w-full max-w-md" onClick={() => navigate('/app/checks')}>
        Done
      </PrimaryButton>
    </div>
  );
}

/** Wraps a form: shows the confirmation once the report is sent. */
function ReportShell({
  kind,
  children,
}: {
  kind: ReportKind;
  children: (ctx: ReturnType<typeof useSubmitReport>) => React.ReactNode;
}) {
  const [done, setDone] = useState<SubmittedReport | null>(null);
  const ctx = useSubmitReport(kind, setDone);
  if (done) return <ReportSubmitted report={done} />;
  return <>{children(ctx)}</>;
}

function Footer({ error }: { error: string | null }) {
  return (
    <>
      <GreyNote>{REVIEW_NOTE}</GreyNote>
      {error && <InlineError message={error} />}
    </>
  );
}

export function ReportStolenPanel() {
  const [serial, setSerial] = useState('');
  const [reference, setReference] = useState<PickedReference | null>(null);
  const [date, setDate] = useState('');
  const [location, setLocation] = useState('');
  const [details, setDetails] = useState('');
  const [photos, setPhotos] = useState<File[]>([]);
  const ready = serial.trim().length > 0 && !!reference;

  return (
    <ReportShell kind="stolen">
      {({ submit, submitting, error }) => (
        <div>
          <IntroText>Reference is required so short serials can be matched correctly.</IntroText>
          <FieldLabel required>Serial number</FieldLabel>
          <CheckField value={serial} onChange={setSerial} placeholder="e.g. 3Y0R9842" uppercase />
          <FieldLabel required>Reference</FieldLabel>
          <ReferencePicker value={reference} onChange={setReference} />
          <FieldLabel>Date of theft</FieldLabel>
          <input
            type="date"
            aria-label="Date of theft"
            value={date}
            max={new Date().toISOString().slice(0, 10)}
            onChange={(e) => setDate(e.target.value)}
            className={cn(inputClass, !date && 'text-ws-grey')}
          />
          <FieldLabel>Location</FieldLabel>
          <CountrySelect value={location} onChange={setLocation} />
          <FieldLabel>Details</FieldLabel>
          <DetailsBox
            value={details}
            onChange={setDetails}
            placeholder="What happened? Police report number, if available."
          />
          <PhotoPicker photos={photos} onChange={setPhotos} />
          <Footer error={error} />
          <div className="mt-5">
            <SubmitButton
              label="Submit report"
              disabled={!ready}
              loading={submitting}
              onClick={() =>
                submit(
                  {
                    serial: serial.trim(),
                    reference: reference?.reference,
                    brand: reference?.brand ?? undefined,
                    model: reference?.model ?? undefined,
                    date_of_incident: date || undefined,
                    location: location || undefined,
                    details: details.trim() || undefined,
                  },
                  photos
                )
              }
            />
          </div>
        </div>
      )}
    </ReportShell>
  );
}

export function ReportScammerPanel() {
  const user = useAuthStore((s) => s.user);
  const [country, setCountry] = useState(() => defaultDialCountry(user?.whatsapp_phone));
  const [phone, setPhone] = useState('');
  const [details, setDetails] = useState('');
  const ready = phone.replace(/\D/g, '').length >= 4 && details.trim().length > 0;

  return (
    <ReportShell kind="scammer">
      {({ submit, submitting, error }) => (
        <div>
          <IntroText>
            Add a phone number that scammed you or a dealer you know. Select the country code first
            so the number is stored correctly. Describe what happened – our team checks every
            report.
          </IntroText>
          <FieldLabel>Phone number</FieldLabel>
          <div className="flex items-center gap-2">
            <DialSelect value={country} onChange={setCountry} />
            <CheckField
              className="flex-1"
              value={phone}
              onChange={setPhone}
              onClear={() => setPhone('')}
              placeholder="6123 4567"
              type="tel"
              inputMode="tel"
            />
          </div>
          <FieldLabel>Details</FieldLabel>
          <DetailsBox
            value={details}
            onChange={setDetails}
            rows={8}
            placeholder="Describe what happened: what was agreed, how you paid, when the contact stopped."
          />
          <Footer error={error} />
          <div className="mt-5">
            <SubmitButton
              label="Submit report"
              disabled={!ready}
              loading={submitting}
              onClick={() =>
                submit({
                  country_code: country.code,
                  phone: phone.trim(),
                  details: details.trim(),
                })
              }
            />
          </div>
        </div>
      )}
    </ReportShell>
  );
}

type CounterfeitType = 'counterfeit' | 'frankenstein' | 'fake_papers';
const TYPES: Array<{ value: CounterfeitType; label: string }> = [
  { value: 'counterfeit', label: 'Counterfeit' },
  { value: 'frankenstein', label: 'Frankenstein' },
  { value: 'fake_papers', label: 'Fake papers' },
];

export function ReportCounterfeitPanel() {
  const [serial, setSerial] = useState('');
  const [reference, setReference] = useState<PickedReference | null>(null);
  const [type, setType] = useState<CounterfeitType>('counterfeit');
  const [offered, setOffered] = useState('');
  const [details, setDetails] = useState('');
  const [photos, setPhotos] = useState<File[]>([]);
  const ready = serial.trim().length > 0 && !!reference;

  return (
    <ReportShell kind="counterfeit">
      {({ submit, submitting, error }) => (
        <div>
          <IntroText>
            Report a serial you have seen on a counterfeit, a Frankenstein watch (genuine and
            non-genuine parts) or a watch with fake papers. Reference is required.
          </IntroText>
          <FieldLabel required>Serial number</FieldLabel>
          <CheckField value={serial} onChange={setSerial} placeholder="e.g. 3Y0R9842" uppercase />
          <FieldLabel required>Reference</FieldLabel>
          <ReferencePicker value={reference} onChange={setReference} />
          <FieldLabel>Type</FieldLabel>
          <div className="inline-flex w-full rounded-xl bg-ws-fill p-1" role="radiogroup">
            {TYPES.map((t) => (
              <button
                key={t.value}
                type="button"
                role="radio"
                aria-checked={type === t.value}
                onClick={() => setType(t.value)}
                className={cn(
                  'flex-1 rounded-lg px-3 py-2.5 text-[14px] font-semibold transition',
                  type === t.value ? 'bg-white text-ws-text shadow-sm' : 'text-ws-grey'
                )}
              >
                {t.label}
              </button>
            ))}
          </div>
          <FieldLabel>Who offered it</FieldLabel>
          <CheckField value={offered} onChange={setOffered} placeholder="Optional" />
          <FieldLabel>Details</FieldLabel>
          <DetailsBox
            value={details}
            onChange={setDetails}
            placeholder="What is wrong? Dial, movement, case, warranty card, certificate …"
          />
          <PhotoPicker photos={photos} onChange={setPhotos} />
          <Footer error={error} />
          <div className="mt-5">
            <SubmitButton
              label="Submit report"
              disabled={!ready}
              loading={submitting}
              onClick={() =>
                submit(
                  {
                    serial: serial.trim(),
                    reference: reference?.reference,
                    brand: reference?.brand ?? undefined,
                    model: reference?.model ?? undefined,
                    type,
                    who_offered: offered.trim() || undefined,
                    details: details.trim() || undefined,
                  },
                  photos
                )
              }
            />
          </div>
        </div>
      )}
    </ReportShell>
  );
}
