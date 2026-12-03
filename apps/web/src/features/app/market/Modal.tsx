import { useEffect, type ReactNode } from 'react';
import { X } from 'lucide-react';

/** Centered dialog (bottom sheet on phones) used for the filter pickers and the alerts form. */
export function Modal({
  open,
  title,
  onClose,
  children,
  footer,
}: {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 p-0 sm:items-center sm:p-4"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="flex max-h-[90vh] w-full flex-col rounded-t-3xl bg-white shadow-xl sm:max-w-[460px] sm:rounded-3xl"
      >
        <div className="flex items-center justify-between px-6 pb-2 pt-5">
          <h2 className="text-[20px] font-bold text-ws-text">{title}</h2>
          <button
            type="button"
            aria-label="Close"
            onClick={onClose}
            className="flex h-9 w-9 items-center justify-center rounded-full bg-ws-fill text-ws-text hover:bg-ws-line"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-3">{children}</div>
        {footer && <div className="px-6 pb-6 pt-3">{footer}</div>}
      </div>
    </div>
  );
}
