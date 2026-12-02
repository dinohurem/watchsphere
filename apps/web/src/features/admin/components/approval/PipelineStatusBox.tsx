import { useCallback, useEffect, useState } from 'react';
import { api } from '@/services/api';
import { cn } from '@/lib/utils';

interface PipelineStatus {
  paused: string | null;
  stalled: boolean;
  waiting_live: number;
  waiting_backfill: number;
  processing_uploads: number;
  processed_last_hour: number;
  received_last_hour: number;
  last_upload_at: string | null;
  last_processed_at: string | null;
  newest_processed_message_at: string | null;
  last_order_at: string | null;
  workers: number;
  database_mib: number | null;
  pause_limit_mib: number | null;
}

const REFRESH_MS = 60_000;

// Backend datetimes are naive UTC.
function ago(value: string | null): string {
  if (!value) return 'never';
  const date = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`);
  const minutes = Math.max(0, Math.round((Date.now() - date.getTime()) / 60_000));
  const when = date.toLocaleString(undefined, {
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  });
  if (minutes < 60) return `${when} (${minutes} min ago)`;
  const hours = Math.round(minutes / 6) / 10;
  return `${when} (${hours < 48 ? `${hours} h` : `${Math.round(hours / 24)} days`} ago)`;
}

/** What the automatic pipeline is doing right now: is it running, how far behind, what waits. */
export function PipelineStatusBox() {
  const [status, setStatus] = useState<PipelineStatus | null>(null);
  const [error, setError] = useState(false);

  const load = useCallback(async () => {
    try {
      setStatus((await api.get('/pipeline/admin/status')).data);
      setError(false);
    } catch {
      setError(true);
    }
  }, []);

  useEffect(() => {
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  if (!status) {
    return error ? (
      <div className="mb-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">
        Pipeline status could not be loaded.
      </div>
    ) : null;
  }

  const state = status.paused
    ? 'Paused'
    : status.stalled
      ? 'Stuck'
      : status.processing_uploads
        ? 'Running'
        : 'Idle';
  const bad = state === 'Paused' || state === 'Stuck';
  const rows: [string, string][] = [
    ['Last export received', ago(status.last_upload_at)],
    ['Last export processed', ago(status.last_processed_at)],
    ['Newest message processed', ago(status.newest_processed_message_at)],
    ['Newest order created', ago(status.last_order_at)],
    [
      'Waiting',
      `${status.waiting_live} new export(s)` +
        (status.waiting_backfill ? ` + ${status.waiting_backfill} older` : '') +
        `, ${status.processing_uploads} in progress (${status.workers} at a time)`,
    ],
    ['Last hour', `${status.received_last_hour} received, ${status.processed_last_hour} processed`],
  ];
  if (status.database_mib != null) {
    rows.push([
      'Database',
      `${status.database_mib} MiB` +
        (status.pause_limit_mib ? ` of ${status.pause_limit_mib} MiB pause limit` : ''),
    ]);
  }

  return (
    <div
      className={cn(
        'mb-4 rounded-lg border p-4',
        bad ? 'border-red-200 bg-red-50' : 'border-gray-200 bg-white'
      )}
    >
      <div className="mb-2 flex items-center gap-2">
        <span
          className={cn(
            'inline-block h-2.5 w-2.5 rounded-full',
            bad ? 'bg-red-500' : state === 'Running' ? 'bg-green-500' : 'bg-gray-400'
          )}
        />
        <span className="font-semibold text-gray-900">Pipeline: {state}</span>
        {status.paused && <span className="text-sm text-red-700">{status.paused}</span>}
      </div>
      <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
        {rows.map(([label, value]) => (
          <div key={label} className="flex gap-2">
            <dt className="text-gray-500">{label}:</dt>
            <dd className="text-gray-900">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
