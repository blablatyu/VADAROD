import { useState } from "react";
import type { Account, BankTransaction } from "../types";
import { Icon } from "./Icon";

type Props = {
  accounts: Account[] | null;
  transactions: BankTransaction[] | null;
  error: string | null;
  onOpenAssistant: (prompt?: string) => void;
  onOpenHistory: () => void;
  assistantEnabled: boolean;
  onOpenAssistantSettings: () => void;
};

const groupDigits = new Intl.NumberFormat("ru-BY");
const formatDate = new Intl.DateTimeFormat("ru-BY", { day: "numeric", month: "short", timeZone: "UTC" });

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
  accounts, transactions, error, onOpenAssistant, onOpenHistory, assistantEnabled, onOpenAssistantSettings,
}: Props) {
  const [hidden, setHidden] = useState(false);
  const known = accounts?.filter((account) => account.balance !== null) ?? [];
  const total = known.length ? formatMoney(sumBalances(known)) : "—";
  const currency = accounts?.[0]?.currency ?? "BYN";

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
        <button type="button" onClick={onOpenAssistantSettings}>
          <span className="quick-action-icon"><Icon name="settings" /></span>
          <span className="quick-action-text">
            <strong>Настройка ИИ</strong>
            <small>{assistantEnabled ? "ИИ включён" : "ИИ выключен"}</small>
          </span>
        </button>
      </div>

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
                <Icon name="building" />
                <span title={account.iban}>Счёт • {account.iban.slice(-4)}</span>
                <strong>{hidden ? "••••" : account.balance === null ? "Нет данных" : `${formatMoney(account.balance)} ${account.currency}`}</strong>
                {account.note && <small className="check-warn">{account.note}</small>}
              </div>
            ))}
          </div>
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
