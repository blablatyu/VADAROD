import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../api";
import type { Account } from "../types";
import { Home } from "./Home";

function makeAccount(iban: string, extras: Partial<Account> = {}): Account {
  return {
    iban, client_id: 20, name: "", display_name: `Счёт • ${iban.slice(-4)}`,
    is_primary: false, balance: "1000.00", currency: "BYN", note: "", simulated: true, ...extras,
  };
}

const accounts = [
  makeAccount("BY02BPSB30121962750139330010", { display_name: "Основной счёт", is_primary: true, balance: "5000.00" }),
  makeAccount("BY03BPSB30121692710539330020", { name: "Резервный", display_name: "Резервный", balance: "19830.00" }),
];

const props = {
  clientId: 20,
  accounts,
  transactions: null,
  error: null,
  onOpenAssistant: () => {},
  onOpenHistory: () => {},
  assistantEnabled: true,
};

beforeEach(() => {
  vi.spyOn(api, "rates").mockResolvedValue({
    rates: [
      { code: "USD", name: "Доллар США", scale: 1, official_rate: "3.2789", unit_rate: "3.278900", rate_date: "2026-12-03", source: "НБРБ" },
      { code: "EUR", name: "Евро", scale: 1, official_rate: "3.2909", unit_rate: "3.290900", rate_date: "2026-12-03", source: "НБРБ" },
    ],
    source: "НБРБ",
    fetched_at: "2026-12-03T08:00:00+00:00",
    stale: false,
  });
});
afterEach(() => vi.restoreAllMocks());

describe("Home account settings", () => {
  it("shows official NBRB rates", async () => {
    render(<Home {...props} onAccountsChanged={() => {}} />);
    expect(await screen.findByText("Курсы НБРБ")).toBeInTheDocument();
    expect(await screen.findByText("3,2789")).toBeInTheDocument();
    expect(screen.getByText("3,2909")).toBeInTheDocument();
    expect(screen.getAllByText("BYN")).not.toHaveLength(0);
  });

  it("renames a non-primary account and makes it the default for drafts", async () => {
    const update = vi.spyOn(api, "updateAccount").mockResolvedValue({
      ...accounts[1], name: "Зарплатный", display_name: "Зарплатный", is_primary: true,
    });
    const onAccountsChanged = vi.fn().mockResolvedValue(undefined);
    render(<Home {...props} onAccountsChanged={onAccountsChanged} />);

    fireEvent.click(screen.getByRole("button", { name: "Настроить счёт Резервный" }));
    fireEvent.change(await screen.findByLabelText("Название счёта"), { target: { value: "Зарплатный" } });
    fireEvent.click(screen.getByLabelText("Использовать для новых черновиков"));
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));

    await waitFor(() => expect(update).toHaveBeenCalledWith(20, accounts[1].iban, {
      name: "Зарплатный", is_primary: true,
    }));
    expect(onAccountsChanged).toHaveBeenCalledTimes(1);
    expect(screen.queryByLabelText("Название счёта")).not.toBeInTheDocument();
  });

  it("keeps the form open and shows a server error", async () => {
    vi.spyOn(api, "updateAccount").mockRejectedValue(
      new ApiError("INVALID_ACCOUNT_NAME", "Название счёта должно быть текстом до 80 символов."),
    );
    const onAccountsChanged = vi.fn();
    render(<Home {...props} onAccountsChanged={onAccountsChanged} />);

    fireEvent.click(screen.getByRole("button", { name: "Настроить счёт Резервный" }));
    fireEvent.change(await screen.findByLabelText("Название счёта"), { target: { value: "Новое имя" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Название счёта должно быть текстом");
    expect(screen.getByLabelText("Название счёта")).toHaveValue("Новое имя");
    expect(onAccountsChanged).not.toHaveBeenCalled();
  });

  it("submits the primary flag only when it actually changes", async () => {
    const update = vi.spyOn(api, "updateAccount").mockResolvedValue(accounts[0]);
    render(<Home {...props} onAccountsChanged={() => {}} />);

    fireEvent.click(screen.getByRole("button", { name: "Настроить счёт Основной счёт" }));
    fireEvent.change(await screen.findByLabelText("Название счёта"), { target: { value: "Рабочий" } });
    expect(screen.getByLabelText("Использовать для новых черновиков")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));

    await waitFor(() => expect(update).toHaveBeenCalledWith(20, accounts[0].iban, { name: "Рабочий" }));
  });
});
