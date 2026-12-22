import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError } from "@support/brand/http";
import { AlertIcon } from "@support/brand/icons";

export function Panel({
  title,
  description,
  children,
  tableToggle,
  actions,
  className = "",
}: {
  title: string;
  description?: string;
  children: ReactNode | ((showTable: boolean) => ReactNode);
  tableToggle?: boolean;
  actions?: ReactNode;
  className?: string;
}) {
  const [showTable, setShowTable] = useState(false);
  return (
    <section className={`panel ${className}`}>
      <header className="panel-head">
        <div>
          <h2>{title}</h2>
          {description && <p className="panel-description">{description}</p>}
        </div>
        <div className="panel-actions">
          {actions}
          {tableToggle && (
            <button type="button" className="btn-link" aria-pressed={showTable} onClick={() => setShowTable((v) => !v)}>
              {showTable ? "Show chart" : "Show table"}
            </button>
          )}
        </div>
      </header>
      {typeof children === "function" ? children(showTable) : children}
    </section>
  );
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return "The admin token was refused. Sign out and sign in again.";
    if (error.status === 503) return "The admin API isn't configured on this server.";
    return error.message;
  }
  if (error instanceof TypeError) return "Couldn't reach the API. Check your connection.";
  return "Something went wrong.";
}

export function ErrorNote({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return (
    <div className="error-note" role="alert">
      <AlertIcon size={18} />
      <p>{errorMessage(error)}</p>
      {onRetry && (
        <button type="button" className="btn-link" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <p className="loading" role="status">
      <span className="loading-bar" aria-hidden="true" />
      {label}
    </p>
  );
}

export function Segmented<T extends string | number>({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: { value: T; label: string; count?: number }[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <div className="segmented" role="radiogroup" aria-label={label}>
      {options.map((option) => (
        <button
          key={String(option.value)}
          type="button"
          role="radio"
          aria-checked={option.value === value}
          className="segmented-option"
          onClick={() => onChange(option.value)}
        >
          {option.label}
          {option.count !== undefined && <span className="segmented-count">{option.count}</span>}
        </button>
      ))}
    </div>
  );
}

/** A confirm step for changes that are hard to undo, on the native <dialog> (focus trap, Esc). */
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  danger = false,
  busy = false,
  confirmDisabled = false,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  children: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  busy?: boolean;
  confirmDisabled?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (open && !element.open) element.showModal();
    if (!open && element.open) element.close();
  }, [open]);
  return (
    <dialog ref={dialog} className="dialog" aria-labelledby="dialog-title" onCancel={(e) => (e.preventDefault(), !busy && onCancel())}>
      <h2 id="dialog-title">{title}</h2>
      <div className="dialog-body">{children}</div>
      <div className="dialog-actions">
        <button
          type="button"
          className={danger ? "btn-danger" : "btn-primary"}
          disabled={busy || confirmDisabled}
          onClick={onConfirm}
        >
          {busy ? "Working" : confirmLabel}
        </button>
        <button type="button" className="btn-link" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </div>
    </dialog>
  );
}

export function Tag({ children, tone = "neutral" }: { children: ReactNode; tone?: "neutral" | "error" | "warning" | "success" }) {
  return <span className={`tag tag-${tone}`}>{children}</span>;
}
