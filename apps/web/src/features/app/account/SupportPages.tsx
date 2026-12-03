import { useEffect, useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { AlertCircle, ChevronDown, Plus } from 'lucide-react';

import {
  Card,
  EmptyState,
  IconButton,
  PageHeader,
  PrimaryButton,
  Skeleton,
  inputClass,
} from '@/components/ws/ui';
import { cn } from '@/lib/utils';
import { api } from '@/services/api';

import { Field, FormBox, FormRow, Narrow, Notice } from './parts';
import { apiError } from './apiError';

export function SupportPage() {
  return (
    <Narrow>
      <PageHeader
        title="Support"
        subtitle="Get help, report issues, or file disputes"
        back="/app/account"
      />
      <FormBox>
        <FormRow label="Help Center" to="/app/account/support/help" />
        <FormRow label="Disputes" to="/app/account/support/disputes" />
        <FormRow label="Report an Issue" to="/app/account/support/report-issue" />
        <FormRow label="Contact Us" to="/contact" />
      </FormBox>
    </Narrow>
  );
}

export function HelpCenterPage() {
  return (
    <Narrow>
      <PageHeader
        title="Help Center"
        subtitle="Find answers to common questions"
        back="/app/account/support"
      />
      <FormBox>
        <FormRow
          label="FAQ"
          value="Frequently asked questions and answers"
          to="/app/account/support/faq"
        />
      </FormBox>
    </Narrow>
  );
}

const FAQ: Array<{ q: string; a: string }> = [
  {
    q: 'What is WatchSphere?',
    a: 'WatchSphere is a comprehensive platform for watch collectors and dealers. It provides market data, price tracking, social features, and a marketplace for buying and selling luxury watches.',
  },
  {
    q: 'How do I add watches to my watchlist?',
    a: "You can add watches to your watchlist by navigating to the Market section, finding a watch you're interested in, and tapping the star icon. You can also set price alerts to be notified when a watch reaches your target price.",
  },
  {
    q: 'How do buy and sell orders work?',
    a: "Buy orders let you post what watches you're looking to purchase along with your target price. Sell orders let you list watches you want to sell. Other users can browse these orders and reach out to you through the app's messaging feature.",
  },
  {
    q: 'How do I contact a seller or buyer?',
    a: "When viewing a buy or sell order, you'll see options to contact the user via the in-app chat, WhatsApp, or Telegram (depending on what contact methods they've provided in their profile).",
  },
  {
    q: 'How is watch pricing data collected?',
    a: 'Our pricing data is aggregated from multiple sources including authorized dealers, secondary market platforms, and auction results. We update prices regularly to provide the most accurate market information.',
  },
  {
    q: 'What should I do if I have a dispute with another user?',
    a: 'If you have a dispute regarding a transaction, you can file a dispute through the Support section. Go to Account > Support > Disputes to create a new dispute. Our team will review and assist in resolving the issue.',
  },
  {
    q: 'How do I update my profile information?',
    a: 'Go to Account > Account details to update your contact information. You can add your WhatsApp number so other users can contact you easily.',
  },
  {
    q: 'Is my data secure?',
    a: 'Yes, we take data security seriously. All communications are encrypted, and we never share your personal information with third parties without your consent. You can review our Privacy Policy for more details.',
  },
  {
    q: 'How do I report a bug or issue?',
    a: 'You can report issues through Account > Support > Report an Issue. Please provide as much detail as possible about the problem you encountered, and our team will investigate and work on a fix.',
  },
  {
    q: 'Can I delete my account?',
    a: 'Yes, you can deactivate your account through Account > Account details > Delete account. This will deactivate your account and you will no longer be able to log in. Your data will be retained for a period as required by law.',
  },
];

export function FaqPage() {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <Narrow>
      <PageHeader
        title="Frequently Asked Questions"
        subtitle="Find answers to common questions about WatchSphere"
        back="/app/account/support/help"
      />
      <div className="space-y-3">
        {FAQ.map((item, i) => {
          const isOpen = open === i;
          return (
            <Card key={item.q}>
              <button
                type="button"
                aria-expanded={isOpen}
                onClick={() => setOpen(isOpen ? null : i)}
                className="flex w-full items-center justify-between gap-3 px-4 py-4 text-left"
              >
                <span className="text-[16px] font-semibold text-ws-text">{item.q}</span>
                <ChevronDown
                  className={cn('h-5 w-5 shrink-0 transition-transform', isOpen && 'rotate-180')}
                />
              </button>
              {isOpen && (
                <p className="px-4 pb-4 text-[15px] leading-relaxed text-ws-grey">{item.a}</p>
              )}
            </Card>
          );
        })}
      </div>
    </Narrow>
  );
}

export function ReportIssuePage() {
  const navigate = useNavigate();
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return setError('Please enter a title');
    if (!description.trim()) return setError('Please enter a description');
    setSubmitting(true);
    setError('');
    try {
      await api.post('/support/issues', { title: title.trim(), description: description.trim() });
      setDone(true);
      setTimeout(() => navigate('/app/account/support'), 1800);
    } catch (err) {
      setError(apiError(err, 'Failed to report issue. Please try again.'));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Narrow>
      <PageHeader
        title="Report an Issue"
        subtitle="Found a bug or experiencing a problem? Let us know and we'll work on fixing it."
        back="/app/account/support"
      />
      <form onSubmit={submit}>
        <Field label="Title *">
          <input
            className={inputClass}
            placeholder="Brief summary of the issue"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            disabled={submitting}
          />
        </Field>
        <Field label="Description *">
          <textarea
            className={cn(inputClass, 'h-48 resize-y py-3')}
            placeholder="Please describe the issue in detail. Include steps to reproduce if possible..."
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            disabled={submitting}
          />
        </Field>
        {error && <Notice tone="error">{error}</Notice>}
        {done && (
          <Notice tone="success">
            Thank you for reporting this issue. Our team will investigate and work on a fix.
          </Notice>
        )}
        <PrimaryButton
          type="submit"
          className="w-full"
          disabled={submitting || !title.trim() || !description.trim()}
        >
          {submitting ? 'Submitting…' : 'Submit'}
        </PrimaryButton>
      </form>
    </Narrow>
  );
}

interface Dispute {
  id: string;
  watch_reference: string;
  watch_brand?: string | null;
  watch_model?: string | null;
  description: string;
  status: 'open' | 'in_progress' | 'closed';
  created_at: string;
}

const STATUS: Record<Dispute['status'], { label: string; cls: string }> = {
  open: { label: 'Open', cls: 'bg-ws-amber/15 text-ws-amber' },
  in_progress: { label: 'In Progress', cls: 'bg-ws-blue-light text-ws-blue-text' },
  closed: { label: 'Closed', cls: 'bg-ws-fill text-ws-grey' },
};

function formatDate(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? ''
    : d.toLocaleDateString('en-GB', { day: '2-digit', month: '2-digit', year: 'numeric' });
}

export function DisputesPage() {
  const navigate = useNavigate();
  const [disputes, setDisputes] = useState<Dispute[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .get('/support/disputes')
      .then((res) => !cancelled && setDisputes(Array.isArray(res.data) ? res.data : []))
      .catch(() => !cancelled && setDisputes([]));
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <Narrow>
      <PageHeader
        title="Disputes"
        back="/app/account/support"
        actions={
          <IconButton
            aria-label="New dispute"
            onClick={() => navigate('/app/account/support/new-dispute')}
          >
            <Plus className="h-5 w-5" />
          </IconButton>
        }
      />
      {disputes === null ? (
        <div className="space-y-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-28 rounded-2xl" />
          ))}
        </div>
      ) : disputes.length === 0 ? (
        <Card>
          <EmptyState
            icon={<AlertCircle className="h-6 w-6" />}
            title="No disputes"
            text="You haven't filed any disputes yet. If you have an issue with a transaction, use the + button to create a new dispute."
          />
        </Card>
      ) : (
        <div className="space-y-3">
          {disputes.map((d) => {
            const status = STATUS[d.status] ?? STATUS.open;
            const name =
              d.watch_brand && d.watch_model
                ? `${d.watch_brand} ${d.watch_model}`
                : d.watch_reference;
            return (
              <Card key={d.id} className="p-4">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="truncate text-[16px] font-semibold text-ws-text">{name}</p>
                    <p className="truncate text-[13px] text-ws-grey">Ref: {d.watch_reference}</p>
                  </div>
                  <span
                    className={cn('rounded-md px-2 py-1 text-[12px] font-semibold', status.cls)}
                  >
                    {status.label}
                  </span>
                </div>
                <p className="mt-2 line-clamp-2 text-[14px] text-ws-text">{d.description}</p>
                <p className="mt-2 text-[12px] text-ws-grey">{formatDate(d.created_at)}</p>
              </Card>
            );
          })}
        </div>
      )}
    </Narrow>
  );
}

export function NewDisputePage() {
  const navigate = useNavigate();
  const [reference, setReference] = useState('');
  const [brand, setBrand] = useState('');
  const [model, setModel] = useState('');
  const [description, setDescription] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!reference.trim()) return setError('Please enter a watch reference');
    if (!description.trim()) return setError('Please enter a description of the dispute');
    setSubmitting(true);
    setError('');
    try {
      await api.post('/support/disputes', {
        watch_reference: reference.trim(),
        watch_brand: brand.trim() || null,
        watch_model: model.trim() || null,
        description: description.trim(),
      });
      setDone(true);
      setTimeout(() => navigate('/app/account/support/disputes'), 1800);
    } catch (err) {
      setError(apiError(err, 'Failed to submit dispute. Please try again.'));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Narrow>
      <PageHeader
        title="File a Dispute"
        subtitle="Please provide details about the watch and the issue you're experiencing"
        back="/app/account/support/disputes"
      />
      <form onSubmit={submit}>
        <Field label="Watch Reference *">
          <input
            className={cn(inputClass, 'uppercase')}
            placeholder="e.g., 126610LN"
            value={reference}
            onChange={(e) => setReference(e.target.value)}
            disabled={submitting}
          />
        </Field>
        <Field label="Brand (Optional)">
          <input
            className={inputClass}
            placeholder="e.g., Rolex"
            value={brand}
            onChange={(e) => setBrand(e.target.value)}
            disabled={submitting}
          />
        </Field>
        <Field label="Model (Optional)">
          <input
            className={inputClass}
            placeholder="e.g., Submariner"
            value={model}
            onChange={(e) => setModel(e.target.value)}
            disabled={submitting}
          />
        </Field>
        <Field label="Description *">
          <textarea
            className={cn(inputClass, 'h-40 resize-y py-3')}
            placeholder="Please describe the issue in detail..."
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            disabled={submitting}
          />
        </Field>
        {error && <Notice tone="error">{error}</Notice>}
        {done && (
          <Notice tone="success">
            Your dispute has been submitted successfully. Our team will review it and get back to
            you.
          </Notice>
        )}
        <PrimaryButton
          type="submit"
          className="w-full"
          disabled={submitting || !reference.trim() || !description.trim()}
        >
          {submitting ? 'Submitting…' : 'Submit Dispute'}
        </PrimaryButton>
      </form>
    </Narrow>
  );
}
