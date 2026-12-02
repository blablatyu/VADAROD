import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { BalanceInsight, SummaryInsight } from "../types";
import { ChatInsights } from "./ChatInsights";

const balances: BalanceInsight = {
  kind: "balances",
  accounts: [
    { iban: "BY02BPSB30121962750139330010", display_name: "Основной счёт", balance: "24950.00", currency: "BYN", is_primary: true },
    { iban: "BY03BPSB30121692710539330020", display_name: "Резервный", balance: "19830.00", currency: "BYN", is_primary: false },
    { iban: "BY03BPSB30121692710539330030", display_name: "Счёт • 0030", balance: null, currency: "BYN", is_primary: false },
  ],
  total: "44780.00",
  currency: "BYN",
  known_count: 2,
  unknown_count: 1,
};

const summary: SummaryInsight = {
  kind: "summary",
  date_from: "2026-11-19",
  date_to: "2026-12-02",
  count: 2,
  incoming: "5620.00",
  outgoing: "18391.30",
  net: "-12771.30",
  currency: "BYN",
  largest: { counterparty: "ООО Омега", amount: "7800.00", date: "2026-11-27" },
};

describe("ChatInsights", () => {
  it("renders balances as named accounts with a total", () => {
    render(<ChatInsights insights={[balances]} />);

    expect(screen.getByText("Основной счёт")).toBeInTheDocument();
    expect(screen.getByText("Резервный")).toBeInTheDocument();
    expect(screen.getByText(/44\s780,00/)).toBeInTheDocument();
    expect(screen.getByText(/24\s950,00/)).toBeInTheDocument();
    expect(screen.getByText("Нет данных")).toBeInTheDocument();
    expect(screen.getByText(/не включён в итог/)).toBeInTheDocument();
  });

  it("renders expenses, income, net and the largest expense", () => {
    render(<ChatInsights insights={[summary]} />);

    expect(screen.getByText("Расходы")).toBeInTheDocument();
    expect(screen.getByText(/−18\s391,30/)).toBeInTheDocument();
    expect(screen.getByText(/\+5\s620,00/)).toBeInTheDocument();
    expect(screen.getByText(/−12\s771,30/)).toBeInTheDocument();
    expect(screen.getByText("2 операции за период")).toBeInTheDocument();
    expect(screen.getByText("ООО Омега")).toBeInTheDocument();
    expect(screen.getByText(/7\s800,00/)).toBeInTheDocument();
  });

  it("renders balances and summary cards together", () => {
    const { container } = render(<ChatInsights insights={[balances, summary]} />);
    expect(container.querySelectorAll(".insight-card")).toHaveLength(2);
    expect(container.querySelectorAll(".bubble")).toHaveLength(0);
  });
});
