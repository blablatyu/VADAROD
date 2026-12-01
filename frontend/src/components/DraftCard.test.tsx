import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import type { Payment } from "../types";
import { DraftCard } from "./DraftCard";
import { sumBalances } from "./Home";

const draft: Payment = {
  id: "pay_0123456789abcdef",
  status: "AWAITING_CONFIRMATION",
  status_label: "Ожидает подтверждения",
  client_id: 20,
  account_iban: "BY02BPSB30121962750139330010",
  counterparty_id: "CP-001",
  recipient_name: "ООО Альфа",
  recipient_unp: "200000101",
  recipient_iban: "BY02BPSB30121962750139330000",
  amount: "450.00",
  currency: "BYN",
  purpose: "канцтовары",
  bank_reference: "",
  error_code: "",
  error_message: "",
  created_at: "2026-11-24T10:00:00+03:00",
  updated_at: "2026-11-24T10:00:00+03:00",
  simulated: true,
  checks: [],
};

afterEach(() => vi.restoreAllMocks());

describe("DraftCard", () => {
  it("does not call the confirm endpoint without an explicit click", () => {
    const confirm = vi.spyOn(api, "confirm");
    render(<DraftCard clientId={20} draft={draft} onUpdate={() => {}} />);
    expect(confirm).not.toHaveBeenCalled();
    expect(screen.getByText("Ожидает подтверждения")).toBeInTheDocument();
  });

  it("confirms once with an Idempotency-Key and shows the backend status", async () => {
    const confirm = vi
      .spyOn(api, "confirm")
      .mockResolvedValue({ ...draft, status: "SUCCEEDED", status_label: "Исполнен (имитация)", bank_reference: "SIM-1" });
    const onUpdate = vi.fn();
    render(<DraftCard clientId={20} draft={draft} onUpdate={onUpdate} />);
    fireEvent.click(screen.getByRole("button", { name: "Подтвердить" }));
    await waitFor(() => expect(onUpdate).toHaveBeenCalledTimes(1));
    expect(confirm).toHaveBeenCalledTimes(1);
    const [clientId, id, key] = confirm.mock.calls[0];
    expect(clientId).toBe(20);
    expect(id).toBe(draft.id);
    expect(key).toMatch(/^idem_[0-9a-f]+$/);
    expect(onUpdate.mock.calls[0][0].status).toBe("SUCCEEDED");
  });
});

describe("sumBalances", () => {
  it("adds decimal balances exactly", () => {
    const accounts = [
      { iban: "A", client_id: 1, balance: "0.10", currency: "BYN", note: "", simulated: true },
      { iban: "B", client_id: 1, balance: "0.20", currency: "BYN", note: "", simulated: true },
      { iban: "C", client_id: 1, balance: null, currency: "BYN", note: "", simulated: true },
    ];
    expect(sumBalances(accounts)).toBe("0.30");
  });
});
