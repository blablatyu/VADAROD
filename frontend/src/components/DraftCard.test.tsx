import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../api";
import { createEdsKey, hasWebCrypto, storeEdsKey } from "../eds";
import type { Account, EdsKey, Payment } from "../types";
import { DraftCard } from "./DraftCard";
import { sumBalances } from "./Home";

vi.mock("../eds", async () => {
  const actual = await vi.importActual<typeof import("../eds")>("../eds");
  return {
    ...actual,
    hasWebCrypto: vi.fn(() => true),
    createEdsKey: vi.fn(),
    storeEdsKey: vi.fn(),
  };
});

const secondAccount = "BY03BPSB30121692710539330020";
const STORAGE_KEY = "vadarod.eds.v1.20";

function makeAccount(iban: string, balance: string | null, extras: Partial<Account> = {}): Account {
  return {
    iban, client_id: 20, name: "", display_name: `Счёт • ${iban.slice(-4)}`,
    is_primary: false, balance, currency: "BYN", note: "", simulated: true, ...extras,
  };
}

const draft: Payment = {
  id: "pay_0123456789abcdef",
  status: "AWAITING_CONFIRMATION",
  status_label: "Ожидает подтверждения",
  client_id: 20,
  kind: "EXTERNAL",
  account_iban: "BY02BPSB30121962750139330010",
  counterparty_id: "CP-001",
  recipient_name: "ООО Альфа",
  recipient_unp: "200000101",
  recipient_iban: "BY02BPSB30121962750139330000",
  amount: "450.00",
  currency: "BYN",
  source_amount: null,
  source_currency: "",
  exchange_rate: null,
  rate_date: null,
  rate_source: "",
  purpose: "канцтовары",
  bank_reference: "",
  error_code: "",
  error_message: "",
  created_at: "2026-11-24T10:00:00+03:00",
  updated_at: "2026-11-24T10:00:00+03:00",
  simulated: true,
  checks: [],
};

const activeKey: EdsKey = {
  id: "eds_1234567890abcdef",
  label: "Демо-ЭЦП",
  algorithm: "ECDSA_P256_SHA256",
  fingerprint: "a".repeat(64),
  created_at: "2026-12-03T10:00:00+00:00",
  active: true,
};

function storeActiveLocalKey() {
  localStorage.setItem(STORAGE_KEY, JSON.stringify({
    v: 1,
    key_id: activeKey.id,
    fingerprint: activeKey.fingerprint,
    public_jwk: { kty: "EC", crv: "P-256", x: "x", y: "y" },
    salt: "salt",
    iv: "iv",
    data: "data",
    iterations: 150000,
  }));
}

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
  vi.mocked(hasWebCrypto).mockReturnValue(true);
  vi.mocked(createEdsKey).mockResolvedValue({
    publicJwk: { kty: "EC", crv: "P-256", x: "x", y: "y" },
    encrypted: { salt: "salt", iv: "iv", data: "data", iterations: 150000 },
  });
  vi.mocked(storeEdsKey).mockImplementation(() => {});
  vi.spyOn(api, "edsKeys").mockResolvedValue({ keys: [] });
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
});

const internalDraft: Payment = {
  ...draft,
  kind: "INTERNAL",
  counterparty_id: null,
  recipient_name: "Mir",
  recipient_unp: "",
  recipient_iban: secondAccount,
  purpose: "Перевод между своими счетами",
};

describe("DraftCard", () => {
  it("issues a password-protected demo EDS key without confirming the draft", async () => {
    const register = vi.spyOn(api, "registerEdsKey").mockResolvedValue({ key: activeKey });
    const confirm = vi.spyOn(api, "confirm");
    render(<DraftCard clientId={20} draft={draft} onUpdate={() => {}} />);

    const button = await screen.findByRole("button", { name: "Выпустить демо-ЭЦП" });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Пароль для ключа ЭЦП"), {
      target: { value: "secret123" },
    });
    expect(button).not.toBeDisabled();
    fireEvent.click(button);

    await waitFor(() => expect(register).toHaveBeenCalledTimes(1));
    expect(register).toHaveBeenCalledWith(20, { kty: "EC", crv: "P-256", x: "x", y: "y" });
    expect(createEdsKey).toHaveBeenCalledWith("secret123");
    expect(storeEdsKey).toHaveBeenCalledTimes(1);
    expect(await screen.findByRole("button", { name: "Подписать и подтвердить" })).toBeInTheDocument();
    expect(confirm).not.toHaveBeenCalled();
  });

  it("renders an internal transfer as own accounts without a UNP", async () => {
    render(<DraftCard clientId={20} draft={internalDraft} onUpdate={() => {}} />);

    expect(screen.getByText("Между счетами")).toBeInTheDocument();
    expect(screen.getByText("Счёт зачисления")).toBeInTheDocument();
    expect(screen.getByText("Mir")).toBeInTheDocument();
    expect(screen.queryByText("УНП")).not.toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Выпустить демо-ЭЦП" })).toBeInTheDocument();
  });

  it("does not call the confirm endpoint without an explicit click", async () => {
    const confirm = vi.spyOn(api, "confirm");
    render(<DraftCard clientId={20} draft={draft} onUpdate={() => {}} />);
    await screen.findByRole("button", { name: "Выпустить демо-ЭЦП" });
    expect(confirm).not.toHaveBeenCalled();
    expect(screen.getByText("Ожидает подтверждения")).toBeInTheDocument();
  });

  it("signs and confirms once with an Idempotency-Key and shows the backend status", async () => {
    storeActiveLocalKey();
    vi.mocked(api.edsKeys).mockResolvedValue({ keys: [activeKey] });
    const confirm = vi
      .spyOn(api, "confirm")
      .mockResolvedValue({ ...draft, status: "SUCCEEDED", status_label: "Исполнен (имитация)", bank_reference: "SIM-1" });
    const onUpdate = vi.fn();
    render(<DraftCard clientId={20} draft={draft} onUpdate={onUpdate} />);

    const passphrase = await screen.findByLabelText("Пароль ЭЦП");
    fireEvent.change(passphrase, { target: { value: "secret123" } });
    fireEvent.click(screen.getByRole("button", { name: "Подписать и подтвердить" }));

    await waitFor(() => expect(onUpdate).toHaveBeenCalledTimes(1));
    expect(confirm).toHaveBeenCalledTimes(1);
    const [clientId, id, key, updatedAt, eds] = confirm.mock.calls[0];
    expect(clientId).toBe(20);
    expect(id).toBe(draft.id);
    expect(key).toMatch(/^idem_[0-9a-f]+$/);
    expect(updatedAt).toBe(draft.updated_at);
    expect(eds).toEqual({ keyId: activeKey.id, passphrase: "secret123" });
    expect(onUpdate.mock.calls[0][0].status).toBe("SUCCEEDED");
  });

  it("shows a server EDS rejection and reflects the backend draft state", async () => {
    storeActiveLocalKey();
    vi.mocked(api.edsKeys).mockResolvedValue({ keys: [activeKey] });
    vi.spyOn(api, "confirm").mockRejectedValue(
      new ApiError("EDS_SIGNATURE_INVALID", "Подпись ЭЦП недействительна. Платёж не исполнен."),
    );
    const payment = vi.spyOn(api, "payment").mockResolvedValue(draft);
    const onUpdate = vi.fn();
    render(<DraftCard clientId={20} draft={draft} onUpdate={onUpdate} />);

    fireEvent.change(await screen.findByLabelText("Пароль ЭЦП"), {
      target: { value: "wrong-pass" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Подписать и подтвердить" }));

    expect(await screen.findByText(/Подпись ЭЦП недействительна/)).toBeInTheDocument();
    expect(payment).toHaveBeenCalledWith(20, draft.id);
    expect(onUpdate).toHaveBeenCalledWith(draft);
  });

  it("saves draft changes through PATCH without executing the payment", async () => {
    vi.spyOn(api, "accounts").mockResolvedValue({
      accounts: [
        makeAccount(draft.account_iban, "5000.00", { display_name: "Основной счёт", is_primary: true }),
        makeAccount(secondAccount, "19830.00", { name: "Резервный", display_name: "Резервный" }),
      ],
    });
    const updated = { ...draft, account_iban: secondAccount, amount: "125.25", purpose: "материалы" };
    const update = vi.spyOn(api, "updatePayment").mockResolvedValue(updated);
    const confirm = vi.spyOn(api, "confirm");
    const onUpdate = vi.fn();
    render(<DraftCard clientId={20} draft={draft} onUpdate={onUpdate} />);

    await screen.findByRole("button", { name: "Выпустить демо-ЭЦП" });
    fireEvent.click(screen.getByRole("button", { name: "Изменить реквизиты черновика" }));
    const account = await screen.findByRole("combobox", { name: "Счёт списания" });
    fireEvent.change(account, { target: { value: secondAccount } });
    fireEvent.change(screen.getByLabelText("Сумма, BYN"), { target: { value: "125.25" } });
    fireEvent.change(screen.getByLabelText("Назначение"), { target: { value: "материалы" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));

    await waitFor(() => expect(update).toHaveBeenCalledTimes(1));
    expect(update).toHaveBeenCalledWith(20, draft.id, {
      account_iban: secondAccount,
      amount: "125.25",
      purpose: "материалы",
      recipient_iban: draft.recipient_iban,
    });
    expect(confirm).not.toHaveBeenCalled();
    expect(onUpdate).toHaveBeenCalledWith(updated);
    expect(screen.queryByLabelText("Сумма, BYN")).not.toBeInTheDocument();
  });

  it("shows the NBRB conversion and edits the amount in the source currency", async () => {
    const converted: Payment = {
      ...draft,
      amount: "163.95",
      source_amount: "50.00",
      source_currency: "USD",
      exchange_rate: "3.278900",
      rate_date: "2026-12-03",
      rate_source: "НБРБ",
    };
    vi.spyOn(api, "accounts").mockResolvedValue({
      accounts: [makeAccount(draft.account_iban, "5000.00", { display_name: "Основной счёт", is_primary: true })],
    });
    const update = vi.spyOn(api, "updatePayment").mockResolvedValue({
      ...converted, source_amount: "100.00", amount: "327.89",
    });
    render(<DraftCard clientId={20} draft={converted} onUpdate={() => {}} />);

    expect(screen.getByText("Конвертация")).toBeInTheDocument();
    expect(screen.getByText(/50,00 USD → 163,95 BYN/)).toBeInTheDocument();
    expect(screen.getByText(/Курс НБРБ 3\.278900 на 2026-12-03/)).toBeInTheDocument();

    await screen.findByRole("button", { name: "Выпустить демо-ЭЦП" });
    fireEvent.click(screen.getByRole("button", { name: "Изменить реквизиты черновика" }));
    const amount = await screen.findByLabelText("Сумма, USD");
    expect(amount).toHaveValue("50.00");
    fireEvent.change(amount, { target: { value: "100.00" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));

    await waitFor(() => expect(update).toHaveBeenCalledWith(20, converted.id, {
      account_iban: converted.account_iban,
      amount: "100.00",
      purpose: converted.purpose,
      recipient_iban: converted.recipient_iban,
    }));
  });

  it("shows a server validation error and keeps the draft editable", async () => {
    vi.spyOn(api, "accounts").mockResolvedValue({
      accounts: [
        makeAccount(draft.account_iban, "5000.00", { display_name: "Основной счёт", is_primary: true }),
      ],
    });
    vi.spyOn(api, "updatePayment").mockRejectedValue(
      new ApiError("LIMIT_EXCEEDED", "Черновик не изменён. Превышен лимит платежа."),
    );
    const confirm = vi.spyOn(api, "confirm");
    const onUpdate = vi.fn();
    render(<DraftCard clientId={20} draft={draft} onUpdate={onUpdate} />);

    await screen.findByRole("button", { name: "Выпустить демо-ЭЦП" });
    fireEvent.click(screen.getByRole("button", { name: "Изменить реквизиты черновика" }));
    await screen.findByRole("combobox", { name: "Счёт списания" });
    fireEvent.change(screen.getByLabelText("Сумма, BYN"), { target: { value: "10000.01" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Черновик не изменён");
    expect(screen.getByLabelText("Сумма, BYN")).toHaveValue("10000.01");
    expect(confirm).not.toHaveBeenCalled();
    expect(onUpdate).not.toHaveBeenCalled();
  });
});

describe("sumBalances", () => {
  it("adds decimal balances exactly", () => {
    const accounts = [
      makeAccount("A", "0.10", { client_id: 1 }),
      makeAccount("B", "0.20", { client_id: 1 }),
      makeAccount("C", null, { client_id: 1 }),
    ];
    expect(sumBalances(accounts)).toBe("0.30");
  });
});
