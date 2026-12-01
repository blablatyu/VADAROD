import type { Account, Payment } from "../types";

type Props = {
  clientName: string;
  accounts: Account[] | null;
  payments: Payment[] | null;
  error: string | null;
  onOpenAssistant: () => void;
};

// Sum money as integer cents so display totals never use binary floats.
export function sumBalances(accounts: Account[]): string {
  const cents = accounts.reduce((acc, a) => {
    if (a.balance === null) return acc;
    const [whole, frac = ""] = a.balance.split(".");
    return acc + BigInt(whole) * 100n + BigInt((frac + "00").slice(0, 2));
  }, 0n);
  const sign = cents < 0n ? "-" : "";
  const abs = cents < 0n ? -cents : cents;
  return `${sign}${abs / 100n}.${String(abs % 100n).padStart(2, "0")}`;
}

export function Home({ clientName, accounts, payments, error, onOpenAssistant }: Props) {
  const total = accounts ? sumBalances(accounts) : null;
  return (
    <div className="home">
      <div className="card hero">
        <div className="muted">{clientName}</div>
        <div className="total">{total ?? "—"} <span>BYN</span></div>
        <div className="muted small">Сумма остатков по счетам. Это текущий остаток, не история операций.</div>
        <button type="button" className="btn btn-primary wide" onClick={onOpenAssistant}>
          Открыть AI-помощника
        </button>
      </div>

      {error && <p className="check check-error">✕ {error}</p>}

      <h2 className="section-title">Счета</h2>
      {accounts === null && !error && <div className="skeleton" />}
      {accounts?.length === 0 && <p className="muted">У клиента нет счетов.</p>}
      {accounts?.map((a) => (
        <div key={a.iban} className="card row">
          <div>
            <div className="mono small">{a.iban}</div>
            {a.note && <div className="check check-warn small">! {a.note}</div>}
          </div>
          <div className="amount">
            {a.balance === null ? "Нет данных" : `${a.balance} BYN`}
          </div>
        </div>
      ))}

      <h2 className="section-title">Последние платежи</h2>
      {payments?.length === 0 && <p className="muted">Платежей пока нет.</p>}
      {payments?.slice(0, 5).map((p) => (
        <div key={p.id} className="card row">
          <div>
            <div>{p.recipient_name}</div>
            <div className="muted small">{p.status_label}</div>
          </div>
          <div className="amount">−{p.amount} {p.currency}</div>
        </div>
      ))}
    </div>
  );
}
