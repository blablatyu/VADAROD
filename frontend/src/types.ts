export type Client = { id: number; name: string };

export type SpeechVoice = {
  id: string;
  label: string;
  gender: "male" | "female";
};

export type SpeechStatus = {
  available: boolean;
  engine: "silero" | "piper" | null;
  label: string;
  speaker: string;
  voices: SpeechVoice[];
};

export type Account = {
  iban: string;
  client_id: number;
  name: string;
  display_name: string;
  is_primary: boolean;
  balance: string | null;
  currency: string;
  note: string;
  simulated: boolean;
};

export type BankTransaction = {
  id: number;
  date: string;
  counterparty: string;
  amount: string;
  currency: string;
  direction: "IN" | "OUT";
  purpose: string;
  status: string;
};

export type PaymentStatus =
  | "DRAFT"
  | "AWAITING_CONFIRMATION"
  | "PROCESSING"
  | "SUCCEEDED"
  | "FAILED"
  | "CANCELLED";

export type Check = {
  code: string;
  level: "ok" | "warn" | "error" | "info";
  message: string;
};

export type Payment = {
  id: string;
  status: PaymentStatus;
  status_label: string;
  client_id: number;
  kind: "EXTERNAL" | "INTERNAL";
  account_iban: string;
  counterparty_id: string | null;
  recipient_name: string;
  recipient_unp: string;
  recipient_iban: string;
  amount: string;
  currency: string;
  source_amount: string | null;
  source_currency: string;
  exchange_rate: string | null;
  rate_date: string | null;
  rate_source: string;
  purpose: string;
  bank_reference: string;
  error_code: string;
  error_message: string;
  created_at: string;
  updated_at: string;
  simulated: boolean;
  checks?: Check[];
};

export type EdsKey = {
  id: string;
  label: string;
  algorithm: string;
  fingerprint: string;
  created_at: string;
  active: boolean;
};

export type EdsOptions =
  | { required: false }
  | {
      required: true;
      key_id: string;
      fingerprint: string;
      algorithm: string;
      document: string;
      digest_sha256: string;
    };

export type CurrencyRate = {
  code: string;
  name: string;
  scale: number;
  official_rate: string;
  unit_rate: string;
  rate_date: string;
  source: string;
};

export type RatesResponse = {
  rates: CurrencyRate[];
  source: string;
  fetched_at: string;
  stale: boolean;
};

export type Step = {
  tool: string;
  title: string;
  params: Record<string, unknown>;
  request_id: string;
  http_status: number;
  status: "ok" | "error";
  result?: unknown;
  error_code?: string;
  error?: string;
  simulated: boolean;
};

export type ChatSession = {
  session_id: string;
  client_id: number;
  last_counterparty_id: string;
  last_payment_id: string;
  last_error_code: string;
  last_error_message: string;
};

export type ContactDeleteProposal = {
  id: string;
  name: string;
  scope: "private" | "directory";
  notice: string;
  confirm_label: string;
};

export type BalanceInsight = {
  kind: "balances";
  accounts: {
    iban: string;
    display_name: string;
    balance: string | null;
    currency: string;
    is_primary: boolean;
  }[];
  total: string | null;
  currency: string;
  known_count: number;
  unknown_count: number;
};

export type SummaryInsight = {
  kind: "summary";
  date_from: string;
  date_to: string;
  count: number;
  incoming: string;
  outgoing: string;
  net: string;
  currency: string;
  largest: { counterparty: string; amount: string; date: string } | null;
};

export type ChatInsight = BalanceInsight | SummaryInsight;

export type ChatReply = {
  contact_form?: { name: string };
  contact_delete?: ContactDeleteProposal;
  reply: string;
  reply_narration?: string;
  reply_details?: string;
  steps: Step[];
  draft: Payment | null;
  clarification: boolean;
  error: string | null;
  suggestions: string[];
  insights?: ChatInsight[];
  mode: string;
  llm_configured: boolean;
};

export type Contact = {
  id: string;
  name: string;
  unp: string;
  accounts: string[];
  linked: boolean;
  private: boolean;
};
export type ContactFields = { name: string; unp: string; iban: string };

export type AssistantPermissions = {
  contacts_create: boolean;
  contacts_delete: boolean;
  draft_edit: boolean;
};

export type AssistantCapability = {
  key: keyof AssistantPermissions;
  title: string;
  description: string;
  enabled: boolean;
};

export type AssistantStatus = {
  mode: "local-llm" | "demo-rules";
  llm_configured: boolean;
  provider: string;
  model: string;
  currency: string;
  payment_limit: string;
  confirmation_required: boolean;
  permissions: AssistantPermissions;
  capabilities: AssistantCapability[];
  simulated: boolean;
};

export type ChatResponse = { session: ChatSession; reply: ChatReply };

export type ApiErrorBody = { error: { code: string; message: string } };
