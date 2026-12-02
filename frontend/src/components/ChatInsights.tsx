import type { BalanceInsight, ChatInsight, SummaryInsight } from "../types";
import { formatMoney } from "./Home";
import { Icon } from "./Icon";

const shortDate = new Intl.DateTimeFormat("ru-BY", { day: "numeric", month: "short", timeZone: "UTC" });

function isoDay(value: string) {
  return shortDate.format(new Date(`${value}T00:00:00Z`));
}

function operationsLabel(count: number) {
  const mod10 = count % 10;
  const mod100 = count % 100;
  if (mod10 === 1 && mod100 !== 11) return `${count} операция`;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${count} операции`;
  return `${count} операций`;
}

function BalancesCard({ insight }: { insight: BalanceInsight }) {
  return (
    <section className="card insight-card" aria-label="Остатки по счетам">
      <header className="insight-head">
        <span className="insight-kicker"><Icon name="wallet" /> Остатки</span>
        <span className="badge-sim">Имитация</span>
      </header>
      <div className="insight-total">
        <span>Всего на счетах</span>
        <strong>{insight.total === null ? "Нет данных" : formatMoney(insight.total)} <small>{insight.currency}</small></strong>
      </div>
      <ul className="insight-accounts">
        {insight.accounts.map(account => (
          <li key={account.iban}>
            <span className={`insight-account-mark ${account.is_primary ? "is-primary" : ""}`}>
              <Icon name="building" />
            </span>
            <span className="insight-account-name">
              <strong>{account.display_name}</strong>
              <small>…{account.iban.slice(-4)}{account.is_primary ? " · основной" : ""}</small>
            </span>
            <strong className={`amount ${account.balance === null ? "is-muted" : ""}`}>
              {account.balance === null ? "Нет данных" : formatMoney(account.balance)}
              {account.balance !== null && <small> {account.currency}</small>}
            </strong>
          </li>
        ))}
      </ul>
      {insight.unknown_count > 0 && (
        <p className="hint">По {insight.unknown_count} счёту нет данных об остатке — он не включён в итог.</p>
      )}
    </section>
  );
}

function SummaryCard({ insight }: { insight: SummaryInsight }) {
  const netNegative = insight.net.startsWith("-");
  return (
    <section className="card insight-card summary-card" aria-label="Сводка по операциям">
      <header className="insight-head">
        <span className="insight-kicker"><Icon name="history" /> Сводка</span>
        <span className="insight-period">{isoDay(insight.date_from)} — {isoDay(insight.date_to)}</span>
      </header>
      <div className="summary-metrics">
        <div className="summary-metric is-expense">
          <span>Расходы</span>
          <strong>−{formatMoney(insight.outgoing)} <small>{insight.currency}</small></strong>
        </div>
        <div className="summary-metric is-income">
          <span>Поступления</span>
          <strong>+{formatMoney(insight.incoming)} <small>{insight.currency}</small></strong>
        </div>
        <div className={`summary-metric is-net ${netNegative ? "is-negative" : ""}`}>
          <span>Разница</span>
          <strong>{formatMoney(insight.net)} <small>{insight.currency}</small></strong>
        </div>
      </div>
      <p className="summary-count">{operationsLabel(insight.count)} за период</p>
      {insight.largest && (
        <div className="summary-largest">
          <span>Крупнейшее списание</span>
          <strong>{insight.largest.counterparty}</strong>
          <span>{formatMoney(insight.largest.amount)} {insight.currency} · {isoDay(insight.largest.date)}</span>
        </div>
      )}
      <p className="hint">По истории исполненных операций демо-банка.</p>
    </section>
  );
}

export function ChatInsights({ insights }: { insights: ChatInsight[] }) {
  return (
    <>
      {insights.map((insight, index) => (
        insight.kind === "balances"
          ? <BalancesCard key={`balances-${index}`} insight={insight} />
          : <SummaryCard key={`summary-${index}`} insight={insight} />
      ))}
    </>
  );
}
