import { useEffect, useState } from "react";
import { api, ApiError, newIdempotencyKey } from "../api";
import {
  createEdsKey, EDS_PASSPHRASE_MIN, hasWebCrypto, localEdsMeta, storeEdsKey,
} from "../eds";
import type { Account, EdsKey, Payment } from "../types";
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
  const [edsState, setEdsState] = useState<
    "loading" | "none" | "ready" | "missing" | "error" | "unsupported"
  >("loading");
  const [edsKey, setEdsKey] = useState<EdsKey | null>(null);
  const [edsPassphrase, setEdsPassphrase] = useState("");
  const [edsBusy, setEdsBusy] = useState(false);
  const [edsError, setEdsError] = useState<string | null>(null);
  const [edsReload, setEdsReload] = useState(0);
  const [edsSupported] = useState(hasWebCrypto);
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
  const lock = busy || editBusy || edsBusy;
  const needsEds = edsState === "none" || edsState === "missing";
  const canSubmit = !lock && (
    edsState === "ready"
      ? Boolean(edsKey && edsPassphrase)
      : needsEds && Boolean(edsPassphrase)
  );
  const primaryLabel = edsState === "ready"
    ? "Подписать и подтвердить"
    : edsState === "none"
      ? "Выпустить демо-ЭЦП"
      : edsState === "missing"
        ? "Выпустить новую ЭЦП"
        : edsState === "loading"
          ? "Проверяю ЭЦП…"
          : "ЭЦП недоступна";
  const amountValue = draft.source_currency ? draft.source_amount ?? draft.amount : draft.amount;
  const edited = form.account_iban !== draft.account_iban
    || form.amount !== amountValue
    || form.purpose !== draft.purpose
    || form.recipient_iban !== draft.recipient_iban;

  useEffect(() => {
    if (!awaiting) return;
    let active = true;
    if (!edsSupported) {
      setEdsState("unsupported");
      return () => { active = false; };
    }
    setEdsState("loading");
    setEdsError(null);
    api.edsKeys(clientId)
      .then(({ keys }) => {
        if (!active) return;
        const current = keys.find((key) => key.active) ?? null;
        const local = localEdsMeta(clientId);
        setEdsKey(current);
        if (!current) {
          setEdsState("none");
        } else if (local?.key_id === current.id) {
          setEdsState("ready");
        } else {
          setEdsState("missing");
        }
      })
      .catch(() => { if (active) setEdsState("error"); });
    return () => { active = false; };
  }, [awaiting, clientId, draft.id, edsReload, edsSupported]);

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
    setEdsPassphrase("");
  }, [draft.id, draft.status, draft.account_iban, draft.amount, draft.purpose, draft.recipient_iban]);

  async function confirm() {
    if (lock || edsState !== "ready" || !edsKey || !edsPassphrase) return;
    setBusy(true);
    setLocalError(null);
    try {
      const updated = await api.confirm(clientId, draft.id, idempotencyKey, draft.updated_at, {
        keyId: edsKey.id,
        passphrase: edsPassphrase,
      });
      setEdsPassphrase("");
      onUpdate(updated);
    } catch (err) {
      setLocalError(err instanceof ApiError ? err.message : "Неизвестная ошибка");
      if (err instanceof ApiError && (err.code.startsWith("EDS_") || err.code === "PAYMENT_CHANGED")) {
        // Ключ могли отозвать в другой вкладке, а черновик — изменить. Перечитываем состояние.
        setEdsReload((value) => value + 1);
      }
      try {
        onUpdate(await api.payment(clientId, draft.id));
      } catch {
        /* state stays as last known from backend */
      }
    } finally {
      setBusy(false);
    }
  }

  async function issueEdsKey() {
    if (lock) return;
    if (!edsSupported) {
      setEdsError("Браузер не поддерживает Web Crypto. ЭЦП доступна по HTTPS или на localhost.");
      return;
    }
    if (edsPassphrase.length < EDS_PASSPHRASE_MIN) {
      setEdsError(`Пароль ЭЦП должен быть не короче ${EDS_PASSPHRASE_MIN} символов.`);
      return;
    }
    setEdsBusy(true);
    setEdsError(null);
    try {
      const material = await createEdsKey(edsPassphrase);
      const { key } = await api.registerEdsKey(clientId, material.publicJwk);
      storeEdsKey(clientId, key, material.publicJwk, material.encrypted);
      setEdsKey(key);
      setEdsState("ready");
    } catch (err) {
      setEdsError(
        err instanceof ApiError ? err.message : err instanceof Error ? err.message : "Не удалось выпустить демо-ЭЦП.",
      );
    } finally {
      setEdsBusy(false);
    }
  }

  async function cancel() {
    setEdsPassphrase("");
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
    setEdsPassphrase("");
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
      setEdsPassphrase("");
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
          {awaiting && (
            <div className="eds-panel" aria-label="Демо-ЭЦП">
              <div className="eds-head">
                <span className="eds-title">Демо-ЭЦП</span>
                <span className="badge-kind">{edsKey?.algorithm.replace(/_/g, " ") ?? "ECDSA P-256"}</span>
              </div>
              {edsState === "loading" && <p className="hint">Проверяю ключ ЭЦП…</p>}
              {edsState === "unsupported" && (
                <p className="check check-error">
                  Браузер не поддерживает Web Crypto. ЭЦП доступна по HTTPS или на localhost.
                </p>
              )}
              {edsState === "error" && (
                <>
                  <p className="check check-error">Не удалось получить состояние ключа ЭЦП.</p>
                  <button type="button" className="chip" disabled={lock}
                    onClick={() => setEdsReload((value) => value + 1)}>
                    Повторить
                  </button>
                </>
              )}
              {(edsState === "none" || edsState === "missing") && (
                <>
                  <p className={`check ${edsState === "missing" ? "check-warn" : "hint"}`}>
                    {edsState === "missing"
                      ? "На этом устройстве нет ключа для действующей ЭЦП. Подтвердить платёж из другого браузера нельзя."
                      : "Ключ ещё не выпущен. Он создаётся в этом браузере, а подтверждение защищается паролем."}
                  </p>
                  <label className="eds-passphrase">
                    {edsState === "missing" ? "Пароль для новой ЭЦП" : "Пароль для ключа ЭЦП"}
                    <input type="password" autoComplete="new-password" maxLength={128} value={edsPassphrase}
                      disabled={lock} onChange={(event) => setEdsPassphrase(event.target.value)} />
                  </label>
                  <p className="hint">Не менее {EDS_PASSPHRASE_MIN} символов. Пароль не отправляется на сервер.</p>
                  {edsState === "missing" && (
                    <p className="hint">Новый ключ отзовёт действующий. В реальном банке для этого нужна идентификация.</p>
                  )}
                </>
              )}
              {edsState === "ready" && edsKey && (
                <>
                  <p className="eds-issued">
                    Ключ …{edsKey.id.slice(-8)} · отпечаток {edsKey.fingerprint.slice(0, 16)}…
                  </p>
                  <label className="eds-passphrase">
                    Пароль ЭЦП
                    <input type="password" autoComplete="off" maxLength={128} value={edsPassphrase}
                      disabled={lock} onChange={(event) => setEdsPassphrase(event.target.value)} />
                  </label>
                  <p className="hint">Сервер проверит подпись до списания. Пароль не отправляется на сервер.</p>
                </>
              )}
              {edsError && <p className="check check-error" role="alert">✕ {edsError}</p>}
              <p className="hint">Демонстрационная подпись. Не является квалифицированной ЭЦП.</p>
            </div>
          )}
          {awaiting && (
            <div className="draft-actions">
              <button type="button" className="btn btn-ghost" disabled={lock} onClick={cancel}>
                Отмена
              </button>
              <button type="button" className="btn btn-primary" disabled={!canSubmit}
                onClick={needsEds ? issueEdsKey : confirm}>
                {edsBusy ? "Выпускаю ЭЦП…" : busy && edsState === "ready" ? "Подписываю…" : primaryLabel}
              </button>
            </div>
          )}
          {awaiting && (
            <p className="hint">
              Платёж исполняется только после подписи ЭЦП и проверки на сервере. Это имитация.
            </p>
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
