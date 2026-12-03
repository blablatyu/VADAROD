import type {
  Account,
  AssistantPermissions,
  AssistantStatus,
  BankTransaction,
  ChatResponse,
  Client,
  Contact,
  ContactFields,
  EdsKey,
  EdsOptions,
  Payment,
  RatesResponse,
  SpeechStatus,
} from "./types";
import { signEdsDocument } from "./eds";

export class ApiError extends Error {
  code: string;
  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      ...init,
      headers: { ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }), ...(init?.headers ?? {}) },
    });
  } catch {
    throw new ApiError("NETWORK_ERROR", "Нет связи с сервером. Результат операции неизвестен — проверьте историю платежей.");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const err = data?.error ?? { code: "HTTP_" + response.status, message: "Ошибка сервера" };
    throw new ApiError(err.code, err.message);
  }
  return data as T;
}

async function deviceCredential(operation: () => Promise<Credential | null>) {
  try {
    const credential = await operation();
    if (!(credential instanceof PublicKeyCredential)) throw new Error();
    return credential.toJSON();
  } catch {
    throw new ApiError("PASSKEY_DEVICE", "Проверка на устройстве отменена или недоступна. Повторите на устройстве с ключом доступа.");
  }
}

export const api = {
  contacts: (clientId: number) => request<{ counterparties: Contact[] }>(`/v1/counterparties?client_id=${clientId}`),
  saveContact: (clientId: number, fields: ContactFields | { contact_id: string; iban: string }) =>
    request<{ saved: boolean }>(`/v1/counterparties?client_id=${clientId}`, {
      method: "POST", body: JSON.stringify(fields),
    }),
  deleteContact: (clientId: number, contactId: string) =>
    request<{ id: string; name: string; removed: boolean; deleted: boolean; scope: "private" | "directory" }>(
      `/v1/counterparties/${encodeURIComponent(contactId)}?client_id=${clientId}`,
      { method: "DELETE" },
    ),
  saveChatContact: (clientId: number, sessionId: string, fields: ContactFields, permissions?: AssistantPermissions) =>
    request<ChatResponse>("/v1/chat/contact", {
      method: "POST",
      body: JSON.stringify({ client_id: clientId, session_id: sessionId, ...fields, permissions }),
    }),
  deleteChatContact: (clientId: number, sessionId: string, contactId: string, permissions?: AssistantPermissions) =>
    request<ChatResponse>("/v1/chat/contact/delete", {
      method: "POST",
      body: JSON.stringify({
        client_id: clientId, session_id: sessionId, contact_id: contactId, confirmed: true, permissions,
      }),
    }),
  transactions: (clientId: number) =>
    request<{ transactions: BankTransaction[] }>(`/v1/transactions?client_id=${clientId}`),
  clients: () => request<{ clients: Client[] }>("/v1/clients"),
  accounts: (clientId: number) =>
    request<{ accounts: Account[] }>(`/v1/accounts?client_id=${clientId}`),
  rates: () => request<RatesResponse>("/v1/rates"),
  updateAccount: (clientId: number, iban: string, changes: { name?: string; is_primary?: boolean }) =>
    request<Account>(`/v1/accounts/${encodeURIComponent(iban)}?client_id=${clientId}`, {
      method: "PATCH", body: JSON.stringify(changes),
    }),
  setDemoBalance: (clientId: number, iban: string, balance: string) =>
    request<Account>(`/v1/accounts/${encodeURIComponent(iban)}/balance?client_id=${clientId}`, {
      method: "PATCH", body: JSON.stringify({ balance }),
    }),
  speech: async (text: string, signal: AbortSignal, speaker?: string) => {
    const response = await fetch("/api/v1/chat/speech", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(speaker ? { text, speaker } : { text }), signal,
    });
    if (!response.ok) throw new Error("Local speech unavailable");
    return response.blob();
  },
  speechStatus: () => request<SpeechStatus>("/v1/chat/speech/status"),
  payments: (clientId: number) =>
    request<{ payments: Payment[] }>(`/v1/payments?client_id=${clientId}`),
  payment: (clientId: number, id: string) =>
    request<Payment>(`/v1/payments/${id}?client_id=${clientId}`),
  paymentPasskey: () => request<{ enrolled: boolean }>("/v1/payment-passkey"),
  edsKeys: (clientId: number) =>
    request<{ keys: EdsKey[] }>(`/v1/eds/keys?client_id=${clientId}`),
  registerEdsKey: (
    clientId: number,
    publicJwk: { kty: "EC"; crv: "P-256"; x: string; y: string },
    label = "Демо-ЭЦП",
  ) =>
    request<{ key: EdsKey }>("/v1/eds/keys", {
      method: "POST",
      body: JSON.stringify({ client_id: clientId, public_jwk: publicJwk, label }),
    }),
  revokeEdsKey: (clientId: number, keyId: string) =>
    request<{ key: EdsKey }>(`/v1/eds/keys/${encodeURIComponent(keyId)}?client_id=${clientId}`, {
      method: "DELETE",
    }),
  enrollPaymentPasskey: async (password: string) => {
    const { token, options } = await request<{ token: string; options: PublicKeyCredentialCreationOptionsJSON }>(
      "/v1/payment-passkey/options", { method: "POST", body: JSON.stringify({ payment_password: password }) },
    );
    const credential = await deviceCredential(() => navigator.credentials.create({
      publicKey: PublicKeyCredential.parseCreationOptionsFromJSON(options),
    }));
    return request<{ enrolled: boolean }>("/v1/payment-passkey/register", {
      method: "POST", body: JSON.stringify({ token, credential }),
    });
  },
  confirm: async (
    clientId: number,
    id: string,
    idempotencyKey: string,
    updatedAt: string,
    eds?: { keyId: string; passphrase: string },
  ) => {
    const edsOptions = await request<EdsOptions>(`/v1/payments/${id}/eds-options`, {
      method: "POST",
      body: JSON.stringify({
        client_id: clientId,
        confirmation_key: idempotencyKey,
        updated_at: updatedAt,
        key_id: eds?.keyId,
      }),
    });
    if (edsOptions.required) {
      if (!eds) {
        throw new ApiError("EDS_LOCAL_KEY", "На этом устройстве нет ключа ЭЦП. Выпустите ключ или откройте устройство с ним.");
      }
      if (eds.keyId !== edsOptions.key_id) {
        throw new ApiError("EDS_KEY_CHANGED", "Действующий ключ ЭЦП изменился. Обновите страницу и подпишите заново.");
      }
      let signature: string;
      try {
        signature = await signEdsDocument(clientId, eds.keyId, edsOptions.document, eds.passphrase);
      } catch (err) {
        throw new ApiError("EDS_SIGN_LOCAL", err instanceof Error ? err.message : "Не удалось подписать платёж.");
      }
      return request<Payment>(`/v1/payments/${id}/confirm`, {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify({
          client_id: clientId,
          confirmed: true,
          eds_proof: { key_id: eds.keyId, signature },
        }),
      });
    }

    const challenge = await request<
      { required: false } | { required: true; token: string; options: PublicKeyCredentialRequestOptionsJSON }
    >(`/v1/payments/${id}/signature-options`, {
      method: "POST", body: JSON.stringify({ client_id: clientId, confirmation_key: idempotencyKey, updated_at: updatedAt }),
    });
    const proof = challenge.required ? {
      token: challenge.token,
      credential: await deviceCredential(() => navigator.credentials.get({
        publicKey: PublicKeyCredential.parseRequestOptionsFromJSON(challenge.options),
      })),
    } : undefined;
    return request<Payment>(`/v1/payments/${id}/confirm`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({ client_id: clientId, confirmed: true, passkey_proof: proof }),
    });
  },
  cancel: (clientId: number, id: string) =>
    request<Payment>(`/v1/payments/${id}/cancel`, {
      method: "POST",
      body: JSON.stringify({ client_id: clientId }),
    }),
  updatePayment: (
    clientId: number,
    id: string,
    changes: Partial<Pick<Payment, "account_iban" | "amount" | "currency" | "purpose" | "recipient_iban">>,
  ) =>
    request<Payment>(`/v1/payments/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ client_id: clientId, ...changes }),
    }),
  chat: (clientId: number, message: string, sessionId?: string, permissions?: AssistantPermissions) =>
    request<ChatResponse>("/v1/chat", {
      method: "POST",
      body: JSON.stringify({ client_id: clientId, message, session_id: sessionId, permissions }),
    }),
  assistantStatus: (clientId: number, sessionId?: string) =>
    request<AssistantStatus>(
      `/v1/chat/status?client_id=${clientId}${sessionId ? `&session_id=${encodeURIComponent(sessionId)}` : ""}`,
    ),
  clearChat: (clientId: number, sessionId: string) =>
    request<{ cleared: boolean }>(`/v1/sessions/${encodeURIComponent(sessionId)}?client_id=${clientId}`, {
      method: "DELETE",
    }),
  receipt: (clientId: number, file: File, sessionId?: string) => {
    const body = new FormData();
    body.set("receipt", file);
    if (sessionId) body.set("session_id", sessionId);
    return request<ChatResponse>(`/v1/chat/receipt?client_id=${clientId}`, { method: "POST", body });
  },
};

export function newIdempotencyKey(): string {
  return `idem_${crypto.randomUUID().replace(/-/g, "")}`;
}
