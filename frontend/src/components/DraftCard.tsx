import { useState } from "react";
import { api, ApiError, newIdempotencyKey } from "../api";
import type { Payment } from "../types";
import { formatMoney } from "./Home";

type Props = {
  clientId: number;
  draft: Payment;
  onUpdate: (payment: Payment) => void;
};

const TERMINAL = ["SUCCEEDED", "FAILED", "CANCELLED"];

export function DraftCard({ clientId, draft, onUpdate }: Props) {
  const [busy, setBusy] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  const [idempotencyKey] = useState(newIdempotencyKey);

  const warnings = (draft.checks ?? []).filter((c) => c.level === "warn");
  const awaiting = draft.status === "AWAITING_CONFIRMATION";

  async function confirm() {
    setBusy(true);
    setLocalError(null);
    try {
      const updated = await api.confirm(clientId, draft.id, idempotencyKey);
      onUpdate(updated);
    } catch (err) {
      setLocalError(err instanceof ApiError ? err.message : "Неизвестная ошибка");
      try {
        onUpdate(await api.payment(clientId, draft.id));
      } catch {
        /* state stays as last known from backend */
      }
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    setBusy(true);
    try {
      onUpdate(await api.cancel(clientId, draft.id));
    } catch (err) {
      setLocalError(err instanceof ApiError ? err.message : "Не удалось отменить");
    } finally {
      setBusy(false);
    }
  }

  const statusClass = `status status-${draft.status.toLowerCase()}`;

  return (
    <section className="card draft" aria-label="Карточка платежа">
      <header className="draft-head">
        <span className="badge-sim">Имитация</span>
        <span className={statusClass}>{draft.status_label}</span>
      </header>
      <dl className="kv">
        <dt>Получатель</dt>
        <dd>{draft.recipient_name}</dd>
        <dt>УНП</dt>
        <dd>{draft.recipient_unp}</dd>
        <dt>Сумма</dt>
        <dd className="amount">{formatMoney(draft.amount)} {draft.currency}</dd>
        <dt>Счёт списания</dt>
        <dd className="mono">{draft.account_iban}</dd>
        <dt>Счёт получателя</dt>
        <dd className="mono">{draft.recipient_iban}</dd>
        <dt>Назначение</dt>
        <dd>{draft.purpose || "Не указано"}</dd>
      </dl>

      {warnings.map((w) => (
        <p key={w.code} className="check check-warn">! {w.message}</p>
      ))}

      {awaiting && (
        <div className="draft-actions">
          <button type="button" className="btn btn-ghost" disabled={busy} onClick={cancel}>
            Отмена
          </button>
          <button type="button" className="btn btn-primary" disabled={busy} onClick={confirm}>
            Подтвердить
          </button>
        </div>
      )}
      {awaiting && (
        <p className="hint">Платёж не будет выполнен, пока вы не нажмёте «Подтвердить». Это имитация.</p>
      )}

      {draft.status === "SUCCEEDED" && (
        <p className="check check-ok">✓ Банк (имитация) вернул успешный результат. Референс: {draft.bank_reference}</p>
      )}
      {draft.status === "FAILED" && (
        <p className="check check-error">✕ Платёж не выполнен: {draft.error_message || draft.error_code}</p>
      )}
      {draft.status === "CANCELLED" && <p className="check check-info">i Платёж отменён.</p>}
      {localError && <p className="check check-error">✕ {localError}</p>}
      {!awaiting && !TERMINAL.includes(draft.status) && (
        <p className="hint">Статус: {draft.status_label}</p>
      )}
    </section>
  );
}
