/**
 * Checks hub (/app/checks and /app/checks/:tool). Left: the six tools; right: the selected tool.
 * On phones only one of the two is visible (list at /app/checks, panel at /app/checks/:tool).
 */
import type { ReactElement } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { AlertTriangle, ChevronRight, Hash, Link2, Phone, UserX, XCircle } from 'lucide-react';

import { PageHeader } from '@/components/ws/ui';
import { cn } from '@/lib/utils';

import {
  DealerNumberView,
  LinksPanel,
  PhonePanel,
  SerialPanel,
  SerialReportView,
} from './CheckPanels';
import { ReportCounterfeitPanel, ReportScammerPanel, ReportStolenPanel } from './ReportPanels';

interface Tool {
  key: string;
  title: string;
  text: string;
  tone: 'blue' | 'red';
  icon: ReactElement;
  panel: ReactElement;
}

const ICON = 'h-5 w-5';

const CHECK_TOOLS: Tool[] = [
  {
    key: 'serial',
    title: 'Check serial number',
    text: 'See if a watch is reported as stolen, counterfeit or with fake papers.',
    tone: 'blue',
    icon: <Hash className={ICON} />,
    panel: <SerialPanel />,
  },
  {
    key: 'dealer',
    title: 'Check dealer number',
    text: 'See if a dealer is verified, has no reports or is a known scammer.',
    tone: 'blue',
    icon: <Phone className={ICON} />,
    panel: <PhonePanel />,
  },
  {
    key: 'links',
    title: 'Check links',
    text: 'Enter a reference and see the full link count for each bracelet.',
    tone: 'blue',
    icon: <Link2 className={ICON} />,
    panel: <LinksPanel />,
  },
];

const REPORT_TOOLS: Tool[] = [
  {
    key: 'stolen',
    title: 'Report stolen serial',
    text: 'Add a stolen watch to the database and warn every dealer on WatchSphere.',
    tone: 'red',
    icon: <AlertTriangle className={ICON} />,
    panel: <ReportStolenPanel />,
  },
  {
    key: 'scammer',
    title: 'Report scammer',
    text: 'Add a phone number that scammed you or a dealer you know.',
    tone: 'red',
    icon: <UserX className={ICON} />,
    panel: <ReportScammerPanel />,
  },
  {
    key: 'counterfeit',
    title: 'Report counterfeit',
    text: 'Report a serial seen on a fake, a Frankenstein watch or with fake papers.',
    tone: 'red',
    icon: <XCircle className={ICON} />,
    panel: <ReportCounterfeitPanel />,
  },
];

const ALL_TOOLS = [...CHECK_TOOLS, ...REPORT_TOOLS];

/** Detail routes opened from a result ("View report"); they live in the panel column. */
const DETAIL_VIEWS: Record<string, { title: string; panel: ReactElement }> = {
  'serial-report': { title: 'Report', panel: <SerialReportView /> },
  'dealer-number': { title: 'Report', panel: <DealerNumberView /> },
};

// Old mobile-style slugs map onto the tool keys.
const ALIASES: Record<string, string> = { phone: 'dealer' };

function ToolCard({
  tool,
  selected,
  onSelect,
}: {
  tool: Tool;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-current={selected ? 'page' : undefined}
      className={cn(
        'flex w-full items-center gap-4 rounded-2xl bg-ws-card p-4 text-left transition hover:bg-ws-fill/60',
        selected ? 'border-2 border-ws-blue' : 'border border-ws-border'
      )}
    >
      <span
        className={cn(
          'flex h-11 w-11 shrink-0 items-center justify-center rounded-full',
          tool.tone === 'blue'
            ? 'bg-ws-blue-light text-ws-blue'
            : 'bg-ws-red-light text-ws-red-text'
        )}
      >
        {tool.icon}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[16px] font-bold text-ws-text">{tool.title}</span>
        <span className="mt-0.5 block text-[14px] leading-snug text-ws-grey">{tool.text}</span>
      </span>
      <ChevronRight className="h-5 w-5 shrink-0 text-ws-grey lg:hidden" />
    </button>
  );
}

export function ChecksPage() {
  const { tool: param } = useParams<{ tool?: string }>();
  const navigate = useNavigate();

  const key = param ? (ALIASES[param] ?? param) : undefined;
  const detail = key ? DETAIL_VIEWS[key] : undefined;
  const selected = ALL_TOOLS.find((t) => t.key === key);
  // Desktop defaults to the serial check; on phones /app/checks shows the list only.
  const active = selected ?? (detail ? undefined : CHECK_TOOLS[0]);
  const showPanel = !!param && (!!selected || !!detail);
  const title = detail?.title ?? active?.title ?? '';
  const open = (k: string) => navigate(`/app/checks/${k}`);

  return (
    <div>
      <PageHeader
        title="Checks"
        subtitle="Check serials, dealers and links – and report what you find."
        back={showPanel ? '/app/checks' : undefined}
        className={cn(showPanel && '[&>div>button]:lg:hidden')}
      />
      <div className="grid gap-6 lg:grid-cols-[minmax(320px,400px)_1fr]">
        <aside className={cn('space-y-3', showPanel && 'hidden lg:block')}>
          {CHECK_TOOLS.map((t) => (
            <ToolCard
              key={t.key}
              tool={t}
              selected={active?.key === t.key}
              onSelect={() => open(t.key)}
            />
          ))}
          <h2 className="px-1 pb-1 pt-4 text-[13px] font-bold uppercase tracking-wide text-ws-grey">
            Report
          </h2>
          {REPORT_TOOLS.map((t) => (
            <ToolCard
              key={t.key}
              tool={t}
              selected={active?.key === t.key}
              onSelect={() => open(t.key)}
            />
          ))}
        </aside>

        <section
          aria-label={title}
          className={cn(
            'min-w-0 rounded-2xl border border-ws-border bg-ws-card p-5 sm:p-7',
            !showPanel && 'hidden lg:block'
          )}
        >
          <h2 className="mb-5 text-[22px] font-bold text-ws-text">{title}</h2>
          {/* key: reset each tool's state when switching tools */}
          <div key={detail ? `${key}-${window.location.search}` : active?.key}>
            {detail ? detail.panel : active?.panel}
          </div>
        </section>
      </div>
    </div>
  );
}
