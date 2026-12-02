import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError, newIdempotencyKey } from "../api";
import type { Account, Payment } from "../types";
import { formatMoney } from "./Home";

type Props = {
  clientId: number;
  draft: Payment;
  onUpdate: (payment: Payment) => void;
};

type DraftForm = {
  account_iban: string;
  amount: string;
  purpose: string;
  recipient_iban: string;
};

const TERMINAL = ["SUCCEEDED", "FAILED", "CANCELLED"];

function formFromDraft(draft: Payment): DraftForm {
  return {
    account_iban: draft.account_iban,
    // Валютный черновик редактируем в исходной валюте: сервер пересчитает сумму списания по курсу.
    amount: draft.source_currency ? draft.source_amount ?? draft.amount : draft.amount,
    purpose: draft.purpose,
    recipient_iban: draft.recipient_iban,
  };
}

export function DraftCard({ clientId, draft, onUpdate }: Props) {
  const [busy, setBusy] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  const [password, setPassword] = useState("");
  const [enrolling, setEnrolling] = useState(false);
  const [passkeyEnrolled, setPasskeyEnrolled] = useState<boolean | null>(null);
  const [idempotencyKey] = useState(newIdempotencyKey);
  const [editing, setEditing] = useState(false);
  const [editBusy, setEditBusy] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);
  const [form, setForm] = useState<DraftForm>(() => formFromDraft(draft));
  const [accounts, setAccounts] = useState<Account[] | null>(null);
  const [accountsError, setAccountsError] = useState(false);

  const warnings = (draft.checks ?? []).filter((c) => c.level === "warn");
  const awaiting = draft.status === "AWAITING_CONFIRMATION";
  const internal = draft.kind === "INTERNAL";
  const lock = busy || editBusy;
  const amountValue = draft.source_currency ? draft.source_amount ?? draft.amount : draft.amount;
  const edited = form.account_iban !== draft.account_iban
    || form.amount !== amountValue
    || form.purpose !== draft.purpose
    || form.recipient_iban !== draft.recipient_iban;

  useEffect(() => {
    if (!awaiting) return;
    let active = true;
    api.paymentPasskey()
      .then(({ enrolled }) => { if (active) setPasskeyEnrolled(enrolled); })
      .catch(() => { if (active) setPasskeyEnrolled(null); });
    return () => { active = false; };
  }, [awaiting]);

  useEffect(() => {
    if (!editing || accounts !== null) return;
    let active = true;
    api.accounts(clientId)
      .then(({ accounts: loaded }) => { if (active) setAccounts(loaded); })
      .catch(() => { if (active) { setAccounts([]); setAccountsError(true); } });
    return () => { active = false; };
  }, [accounts, editing, clientId]);

  useEffect(() => {
    setForm(formFromDraft(draft));
    setPassword("");
  }, [draft.id, draft.status, draft.account_iban, draft.amount, draft.purpose, draft.recipient_iban]);

  async function confirm() {
    if (lock) return;
    setBusy(true);
    setLocalError(null);
    setPassword("");
    try {
      const updated = await api.confirm(clientId, draft.id, idempotencyKey, draft.updated_at);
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

  async function enrollPasskey() {
    if (lock || !password) return;
    setBusy(true);
    setLocalError(null);
    setPassword("");
    try {
      await api.enrollPaymentPasskey(password);
      setPasskeyEnrolled(true);
      setEnrolling(false);
    } catch (err) {
      setLocalError(err instanceof ApiError ? err.message : "Не удалось подключить ключ доступа.");
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    setPassword("");
    setBusy(true);
    try {
      onUpdate(await api.cancel(clientId, draft.id));
    } catch (err) {
      setLocalError(err instanceof ApiError ? err.message : "Не удалось отменить");
    } finally {
      setBusy(false);
    }
  }

  function startEditing() {
    setPassword("");
    setForm(formFromDraft(draft));
    setEditError(null);
    setEditing(true);
  }

  function stopEditing() {
    setEditing(false);
    setEditError(null);
    setForm(formFromDraft(draft));
  }

  async function saveChanges(event: React.FormEvent) {
    event.preventDefault();
    if (editBusy || !edited) return;
    setEditBusy(true);
    setEditError(null);
    try {
      const updated = await api.updatePayment(clientId, draft.id, {
        account_iban: form.account_iban.trim().toUpperCase(),
        amount: form.amount.trim(),
        purpose: form.purpose.trim(),
        recipient_iban: form.recipient_iban.trim().toUpperCase(),
      });
      onUpdate(updated);
      setEditing(false);
    } catch (err) {
      setEditError(err instanceof ApiError ? err.message : "Не удалось изменить черновик");
    } finally {
      setEditBusy(false);
    }
  }

  const statusClass = `status status-${draft.status.toLowerCase()}`;

  return (
    <section className="card draft" aria-label="Карточка платежа">
      <header className="draft-head">
        <span className="draft-badges">
          {internal && <span className="badge-kind">Между счетами</span>}
          <span className="badge-sim">Имитация</span>
        </span>
        <span className={statusClass}>{draft.status_label}</span>
      </header>

      {editing && awaiting ? (
        <form className="draft-form" onSubmit={saveChanges} aria-label="Редактирование черновика">
          <label>
            Счёт списания
            {accounts && accounts.length > 0 ? (
              <select value={form.account_iban} disabled={lock}
                onChange={event => setForm({ ...form, account_iban: event.target.value })}>
                {!accounts.some(account => account.iban === form.account_iban) && (
                  <option value={form.account_iban}>{form.account_iban}</option>
                )}
                {accounts.map(account => (
                  <option key={account.iban} value={account.iban}
                    disabled={internal && account.iban === form.recipient_iban}>
                    {account.display_name} · …{account.iban.slice(-4)} · {account.balance ? `${formatMoney(account.balance)} ${account.currency}` : "баланс не задан"}
                  </option>
                ))}
              </select>
            ) : (
              <input value={form.account_iban} required maxLength={34} disabled={lock || accounts === null}
                autoComplete="off" spellCheck={false} onChange={event => setForm({ ...form, account_iban: event.target.value })} />
            )}
          </label>
          {accountsError && (
            <p className="hint">Не удалось загрузить список счетов — укажите IBAN вручную.</p>
          )}
          <label>
            Сумма, {draft.source_currency || draft.currency}
            <input value={form.amount} required inputMode="decimal" maxLength={24} disabled={lock}
              autoComplete="off" onChange={event => setForm({ ...form, amount: event.target.value })} />
          </label>
          {draft.source_currency && (
            <p className="hint">
              Сумма списания пересчитывается в BYN по официальному курсу НБРБ при сохранении.
            </p>
          )}
          <label>
            {internal ? "Счёт зачисления" : "Счёт получателя"}
            {internal && accounts && accounts.length > 0 ? (
              <select value={form.recipient_iban} disabled={lock}
                onChange={event => setForm({ ...form, recipient_iban: event.target.value })}>
                {!accounts.some(account => account.iban === form.recipient_iban) && (
                  <option value={form.recipient_iban}>{form.recipient_iban}</option>
                )}
                {accounts.map(account => (
                  <option key={account.iban} value={account.iban}
                    disabled={account.iban === form.account_iban}>
                    {account.display_name} · …{account.iban.slice(-4)}
                  </option>
                ))}
              </select>
            ) : (
              <input value={form.recipient_iban} required maxLength={34} disabled={lock}
                autoComplete="off" spellCheck={false}
                onChange={event => setForm({ ...form, recipient_iban: event.target.value })} />
            )}
          </label>
          <label>
            Назначение
            <input value={form.purpose} maxLength={200} disabled={lock} autoComplete="off"
              onChange={event => setForm({ ...form, purpose: event.target.value })} />
          </label>
          {internal && (
            <p className="hint">Счёт списания и зачисления должны различаться. Зачисление идёт на ваш собственный счёт.</p>
          )}
          <p className="hint">Изменения проверяются на сервере и не списывают деньги.</p>
          {editError && <p className="check check-error" role="alert">✕ {editError}</p>}
          <div className="draft-actions">
            <button type="button" className="btn btn-ghost" disabled={lock} onClick={stopEditing}>
              Отменить правки
            </button>
            <button type="submit" className="btn btn-primary" disabled={lock || !edited}>
              Сохранить
            </button>
          </div>
        </form>
      ) : (
        <>
          <dl className="kv">
            {internal ? (
              <>
                <dt>Сумма</dt>
                <dd className="amount">{formatMoney(draft.amount)} {draft.currency}</dd>
                <dt>Счёт списания</dt>
                <dd className="mono">{draft.account_iban}</dd>
                <dt>Счёт зачисления</dt>
                <dd>
                  {draft.recipient_name}
                  <br />
                  <span className="mono">{draft.recipient_iban}</span>
                </dd>
                <dt>Назначение</dt>
                <dd>{draft.purpose || "Не указано"}</dd>
              </>
            ) : (
              <>
                <dt>Получатель</dt>
                <dd>{draft.recipient_name}</dd>
                <dt>УНП</dt>
                <dd>{draft.recipient_unp}</dd>
                <dt>Сумма</dt>
                <dd className="amount">{formatMoney(draft.amount)} {draft.currency}</dd>
                {draft.source_currency && draft.source_amount && (
                  <>
                    <dt>Конвертация</dt>
                    <dd className="draft-conversion">
                      {formatMoney(draft.source_amount)} {draft.source_currency} → {formatMoney(draft.amount)} {draft.currency}
                      <small>
                        Курс {draft.rate_source || "НБРБ"} {draft.exchange_rate}
                        {draft.rate_date ? ` на ${draft.rate_date}` : ""}
                      </small>
                    </dd>
                  </>
                )}
                <dt>Счёт списания</dt>
                <dd className="mono">{draft.account_iban}</dd>
                <dt>Счёт получателя</dt>
                <dd className="mono">{draft.recipient_iban}</dd>
                <dt>Назначение</dt>
                <dd>{draft.purpose || "Не указано"}</dd>
              </>
            )}
          </dl>

          {warnings.map((w) => (
            <p key={w.code} className="check check-warn">! {w.message}</p>
          ))}

          {awaiting && (
            <button type="button" className="chip draft-edit-button" disabled={lock} onClick={startEditing}>
              Изменить реквизиты черновика
            </button>
          )}
          {awaiting && enrolling && passkeyEnrolled === false && (
            <label className="payment-password">
              Пароль для подключения ключа
              <input type="password" autoComplete="off" maxLength={128} value={password}
                disabled={lock} onChange={(event) => setPassword(event.target.value)} />
            </label>
          )}
          {awaiting && (
            <div className="draft-actions">
              <button type="button" className="btn btn-ghost" disabled={lock} onClick={cancel}>
                Отмена
              </button>
              <button type="button" className="btn btn-primary" disabled={lock} onClick={confirm}>
                Подтвердить
              </button>
            </div>
          )}
          {awaiting && (
            <p className="hint">
              {passkeyEnrolled ? "Подтвердите подпись платежа на устройстве." : "Нажмите «Подтвердить»."} Это имитация.
            </p>
          )}
          {awaiting && passkeyEnrolled === false && typeof PublicKeyCredential !== "undefined" && (
            <button type="button" className="chip draft-edit-button" disabled={lock || (enrolling && !password)}
              onClick={() => enrolling ? void enrollPasskey() : setEnrolling(true)}>
              Подключить ключ доступа
            </button>
          )}
        </>
      )}

      {draft.status === "SUCCEEDED" && (
        <p className="check check-ok">✓ Банк (имитация) вернул успешный результат. Референс: {draft.bank_reference}</p>
      )}
      {draft.status === "FAILED" && (
        <p className="check check-error">✕ Платёж не выполнен: {draft.error_message || draft.error_code}</p>
      )}
      {draft.status === "CANCELLED" && <p className="check check-info">i Платёж отменён.</p>}
      {localError && <p className="check check-error" role="alert">✕ {localError}</p>}
      {!awaiting && !TERMINAL.includes(draft.status) && (
        <p className="hint">Статус: {draft.status_label}</p>
      )}
    </section>
  );
}
