/** Single entry point to the watch detail page, same arguments as mobile's openWatchDetail. */
export interface WatchLinkArgs {
  /** Watch document id; falls back to the WS code, then the reference. */
  id?: string | null;
  wsCode?: string | null;
  reference?: string | null;
  brand?: string | null;
  model?: string | null;
  /** Order ids to highlight in the offers table (opened from Activity). */
  highlight?: string[];
  side?: 'wts' | 'wtb';
}

export function watchPath(args: WatchLinkArgs): string | null {
  const id = args.id || args.wsCode || args.reference;
  if (!id) return null;
  const q = new URLSearchParams();
  if (args.wsCode) q.set('ws_code', args.wsCode);
  if (args.reference) q.set('reference', args.reference);
  if (args.brand) q.set('brand', args.brand);
  if (args.model) q.set('model', args.model);
  if (args.highlight?.length) q.set('highlight', args.highlight.join(','));
  if (args.side) q.set('side', args.side);
  const qs = q.toString();
  return `/app/market/${encodeURIComponent(id)}${qs ? `?${qs}` : ''}`;
}
