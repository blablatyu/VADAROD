import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { Account, BankTransaction, RatesResponse } from "../types";
import { Icon } from "./Icon";

type Props = {
  clientId: number;
  accounts: Account[] | null;
  transactions: BankTransaction[] | null;
  error: string | null;
  onOpenAssistant: (prompt?: string) => void;
  onOpenHistory: () => void;
  onAccountsChanged: () => Promise<void> | void;
  assistantEnabled: boolean;
};

const groupDigits = new Intl.NumberFormat("ru-BY");
const formatDate = new Intl.DateTimeFormat("ru-BY", { day: "numeric", month: "short", timeZone: "UTC" });
const formatRate = new Intl.NumberFormat("ru-BY", { minimumFractionDigits: 4, maximumFractionDigits: 4 });

export function formatMoney(value: string) {
  const [whole, fraction = ""] = value.split(".");
  const sign = whole.startsWith("-") ? "−" : "";
  return `${sign}${groupDigits.format(BigInt(whole.replace("-", "")))},${fraction.padEnd(2, "0")}`;
}

export function sumBalances(accounts: Account[]) {
  const cents = accounts.reduce((total, account) => {
    if (account.balance === null) return total;
    const [whole, fraction = ""] = account.balance.split(".");
    const amount = BigInt(whole.replace("-", "")) * 100n + BigInt(fraction.padEnd(2, "0"));
    return whole.startsWith("-") ? total - amount : total + amount;
  }, 0n);
  const positive = cents < 0n ? -cents : cents;
  return `${cents < 0n ? "-" : ""}${positive / 100n}.${String(positive % 100n).padStart(2, "0")}`;
}

export function TransactionList({ transactions }: { transactions: BankTransaction[] | null }) {
  if (!transactions) return <div className="skeleton" role="status" aria-label="Загружаем операции" />;
  if (!transactions.length) return <p className="empty-state">В истории пока нет операций.</p>;
  return (
    <ul className="ledger">
      {transactions.map((entry) => (
        <li className="ledger-entry" key={entry.id}>
          <span className={`ledger-icon ${entry.direction === "IN" ? "incoming" : ""}`}>
            <Icon name={entry.direction === "IN" ? "downLeft" : "upRight"} />
          </span>
          <div className="ledger-detail">
            <strong>{entry.counterparty}</strong>
            <span>{formatDate.format(new Date(entry.date))} · {entry.purpose || entry.status}</span>
          </div>
          <strong className={`amount ${entry.direction === "IN" ? "incoming" : ""}`}>
            {entry.direction === "IN" ? "+" : "−"}{formatMoney(entry.amount)} <small>{entry.currency}</small>
          </strong>
        </li>
      ))}
    </ul>
  );
}

export function Home({
  clientId, accounts, transactions, error, onOpenAssistant, onOpenHistory, onAccountsChanged, assistantEnabled,
}: Props) {
  const [hidden, setHidden] = useState(false);
  const [editingIban, setEditingIban] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [makePrimary, setMakePrimary] = useState(false);
  const [editBusy, setEditBusy] = useState(false);
  const [editError, setEditError] = useState("");
  const [rates, setRates] = useState<RatesResponse | null>(null);
  const [ratesError, setRatesError] = useState(false);

  useEffect(() => {
    let active = true;
    api.rates()
      .then(data => { if (active) { setRates(data); setRatesError(false); } })
      .catch(() => { if (active) setRatesError(true); });
    return () => { active = false; };
  }, []);

  const known = accounts?.filter((account) => account.balance !== null) ?? [];
  const total = known.length ? formatMoney(sumBalances(known)) : "—";
  const currency = accounts?.[0]?.currency ?? "BYN";
  const editingAccount = accounts?.find((account) => account.iban === editingIban) ?? null;

  function editAccount(account: Account) {
    setEditingIban(account.iban);
    setEditName(account.name);
    setMakePrimary(false);
    setEditError("");
  }

  async function saveAccountSettings(event: React.FormEvent) {
    event.preventDefault();
    if (!editingAccount || editBusy) return;
    const changes: { name?: string; is_primary?: boolean } = {};
    if (editName.trim() !== editingAccount.name.trim()) changes.name = editName.trim();
    if (makePrimary && !editingAccount.is_primary) changes.is_primary = true;
    if (!Object.keys(changes).length) {
      setEditingIban(null);
      return;
    }
    setEditBusy(true);
    setEditError("");
    try {
      await api.updateAccount(clientId, editingAccount.iban, changes);
      await onAccountsChanged();
      setEditingIban(null);
    } catch (err) {
      setEditError(err instanceof ApiError ? err.message : "Не удалось сохранить настройки счёта.");
    } finally {
      setEditBusy(false);
    }
  }

  return (
    <div className="home">
      <h1 className="page-title">Главная</h1>
      {error && <p className="check check-error" role="alert">{error}</p>}
      <section className="balance-panel" aria-label="Остатки по счетам">
        <div className="balance-heading">
          <span><Icon name="wallet" /> Доступно на счетах</span>
          <button type="button" className="balance-toggle" onClick={() => setHidden(!hidden)}
            aria-label={hidden ? "Показать остатки" : "Скрыть остатки"}>
            <Icon name={hidden ? "eyeOff" : "eye"} />
          </button>
        </div>
        <div className="balance-value">{hidden ? "••••••" : total} <span>{currency}</span></div>
        {accounts && (
          <div className="balance-meta">
            {known.length < accounts.length ? "Показаны только известные остатки" : `Счетов в профиле · ${accounts.length}`}
          </div>
        )}
      </section>

      <div className="quick-actions">
        <button type="button" disabled={!assistantEnabled} onClick={() => onOpenAssistant("Подготовь платёж")}>
          <span className="quick-action-icon"><Icon name="transfer" /></span>
          <span className="quick-action-text">
            <strong>Новый платёж</strong>
            <small>{assistantEnabled ? "Через помощника" : "Включите помощника"}</small>
          </span>
        </button>
        <button type="button" onClick={() => onOpenAssistant()}>
          <span className="quick-action-icon"><Icon name="sparkle" /></span>
          <span className="quick-action-text">
            <strong>ИИ-помощник</strong>
            <small>{assistantEnabled ? "Открыть чат" : "Выключен · обычный банк"}</small>
          </span>
        </button>
      </div>

      <section className="rates-panel" aria-label="Официальные курсы НБРБ">
        <div className="section-head">
          <h2 className="section-title">Курсы НБРБ</h2>
          <span className="rates-date">
            {rates?.rates.length
              ? `на ${formatDate.format(new Date(`${rates.rates[0].rate_date}T00:00:00Z`))}`
              : "официальные"}
          </span>
        </div>
        {ratesError ? (
          <p className="empty-state">Курсы временно недоступны. Платежи в BYN работают как обычно.</p>
        ) : !rates ? (
          <div className="rates-skeleton" role="status" aria-label="Загружаем курсы" />
        ) : (
          <ul className="rates-list">
            {rates.rates.map(rate => (
              <li key={rate.code}>
                <span className="rate-code">{rate.code}</span>
                <strong>{formatRate.format(Number(rate.unit_rate))}</strong>
                <small>BYN</small>
              </li>
            ))}
          </ul>
        )}
        {rates?.stale && (
          <p className="hint">Показан последний сохранённый курс: источник временно недоступен.</p>
        )}
      </section>

      {!assistantEnabled && (
        <section className="mode-banner" aria-label="Режим работы">
          <span className="mode-banner-icon"><Icon name="building" /></span>
          <div>
            <strong>Обычный функционал банка</strong>
            <small>ИИ-помощник выключен. Счета, операции и история доступны как обычно.</small>
          </div>
        </section>
      )}

      {!!accounts?.length && (
        <section className="account-section">
          <h2 className="section-title">Счета</h2>
          <div className="account-grid">
            {accounts.map((account) => (
              <div className="account-tile" key={account.iban}>
                <div className="account-tile-head">
                  <Icon name="building" />
                  <span className="account-tile-name" title={`${account.display_name} · ${account.iban}`}>
                    {account.display_name}
                  </span>
                  <button type="button" className="account-tile-edit"
                    aria-label={`Настроить счёт ${account.display_name}`}
                    aria-expanded={editingIban === account.iban}
                    onClick={() => editingIban === account.iban ? setEditingIban(null) : editAccount(account)}>
                    <Icon name="settings" />
                  </button>
                </div>
                <div className="account-tile-meta">
                  {account.is_primary && <span className="account-primary">Основной</span>}
                  <span>…{account.iban.slice(-4)}</span>
                </div>
                <strong>{hidden ? "••••" : account.balance === null ? "Нет данных" : `${formatMoney(account.balance)} ${account.currency}`}</strong>
                {account.note && <small className="check-warn">{account.note}</small>}
              </div>
            ))}
          </div>
          {editingAccount && (
            <form className="card account-editor" aria-label={`Настройка счёта ${editingAccount.display_name}`}
              onSubmit={saveAccountSettings}>
              <div className="account-editor-head">
                <div>
                  <strong>Настройка счёта</strong>
                  <small className="mono">…{editingAccount.iban.slice(-4)} · {editingAccount.iban}</small>
                </div>
                <button type="button" className="icon-btn" aria-label="Закрыть настройку счёта"
                  disabled={editBusy} onClick={() => setEditingIban(null)}>
                  <Icon name="close" />
                </button>
              </div>
              <label>
                Название счёта
                <input value={editName} maxLength={80} autoComplete="off" disabled={editBusy}
                  placeholder="Например, Основной счёт" onChange={event => setEditName(event.target.value)} />
              </label>
              <label className="account-primary-choice">
                <input type="checkbox" checked={editingAccount.is_primary || makePrimary}
                  disabled={editBusy || editingAccount.is_primary}
                  onChange={event => setMakePrimary(event.target.checked)} />
                <span>Использовать для новых черновиков</span>
              </label>
              <p className="hint">Основной счёт подставляется в черновик, пока вы не назовёте другой счёт явно.</p>
              {editError && <p className="check check-error" role="alert">✕ {editError}</p>}
              <div className="draft-actions">
                <button type="button" className="btn btn-ghost" disabled={editBusy}
                  onClick={() => setEditingIban(null)}>Отмена</button>
                <button type="submit" className="btn btn-primary" disabled={editBusy}>
                  {editBusy ? "Сохраняю…" : "Сохранить"}
                </button>
              </div>
            </form>
          )}
        </section>
      )}

      <section className="ledger-panel" aria-label="Последние операции">
        <div className="section-head">
          <h2 className="section-title">Последние операции</h2>
          <button type="button" className="section-link" onClick={onOpenHistory}>Все <Icon name="chevron" /></button>
        </div>
        <TransactionList transactions={transactions?.slice(0, 4) ?? null} />
      </section>
    </div>
  );
}
