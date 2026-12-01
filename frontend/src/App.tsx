import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { Chat } from "./components/Chat";
import { Home } from "./components/Home";
import type { Account, Client, Payment } from "./types";

type Tab = "home" | "payments" | "assistant" | "documents" | "more";
type Theme = "system" | "light" | "dark";

const THEME_KEY = "sber-demo-theme";

const THEMES: { id: Theme; label: string; icon: string }[] = [
  { id: "system", label: "Как в системе", icon: "◐" },
  { id: "light", label: "Светлая тема", icon: "☀" },
  { id: "dark", label: "Тёмная тема", icon: "☾" },
];

function useTheme() {
  const [theme, setTheme] = useState<Theme>(() => {
    const saved = window.localStorage.getItem(THEME_KEY);
    return saved === "light" || saved === "dark" || saved === "system" ? saved : "system";
  });

  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      const resolved = theme === "system" ? (media.matches ? "dark" : "light") : theme;
      document.documentElement.dataset.theme = resolved;
    };
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, [theme]);

  const change = (next: Theme) => {
    window.localStorage.setItem(THEME_KEY, next);
    setTheme(next);
  };

  return { theme, change };
}

const TABS: { id: Tab; label: string; icon: string }[] = [
  { id: "home", label: "Главный", icon: "⌂" },
  { id: "payments", label: "Платежи", icon: "₽" },
  { id: "assistant", label: "Помощник", icon: "✦" },
  { id: "documents", label: "Документы", icon: "▤" },
  { id: "more", label: "Ещё", icon: "⋯" },
];

export function App() {
  const [clients, setClients] = useState<Client[]>([]);
  const [clientId, setClientId] = useState<number | null>(null);
  const [tab, setTab] = useState<Tab>("home");
  const [accounts, setAccounts] = useState<Account[] | null>(null);
  const [payments, setPayments] = useState<Payment[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const { theme, change: changeTheme } = useTheme();

  useEffect(() => {
    api
      .clients()
      .then((res) => {
        setClients(res.clients);
        setClientId(res.clients[0]?.id ?? null);
      })
      .catch(() => setError("Сервер недоступен. Запустите backend (см. README)."));
  }, []);

  const refresh = useCallback(async () => {
    if (clientId === null) return;
    try {
      const [acc, pay] = await Promise.all([api.accounts(clientId), api.payments(clientId)]);
      setAccounts(acc.accounts);
      setPayments(pay.payments);
      setError(null);
    } catch {
      setError("Не удалось загрузить данные из банка (имитация).");
    }
  }, [clientId]);

  useEffect(() => {
    setAccounts(null);
    setPayments(null);
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 2500);
    return () => window.clearTimeout(t);
  }, [toast]);

  function selectTab(next: Tab) {
    if (next === "documents" || next === "more") {
      setToast("Раздел не входит в демо-прототип");
      return;
    }
    setTab(next);
  }

  const client = clients.find((c) => c.id === clientId);
  const clock = new Date().toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });

  return (
    <div className="device">
      <div className="app">
        <div className="statusbar" aria-hidden="true">
          <span>{clock}</span>
          <span className="island" />
          <span>●●● ▮</span>
        </div>

        <header className="topbar">
          <div className="brand">
            <span className="logo">СБ</span>
            <div>
              <div className="brand-title">СберБизнес</div>
              <div className="badge-sim">Демо · имитация банка</div>
            </div>
          </div>
          <div className="top-actions">
            <div className="theme-switch" role="group" aria-label="Тема оформления">
              {THEMES.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  aria-label={t.label}
                  title={t.label}
                  aria-pressed={theme === t.id}
                  onClick={() => changeTheme(t.id)}
                >
                  {t.icon}
                </button>
              ))}
            </div>
            <label className="client-switch">
              <span className="sr-only">Клиент</span>
              <select
                value={clientId ?? ""}
                onChange={(e) => setClientId(Number(e.target.value))}
                aria-label="Выбор клиента"
              >
                {clients.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </header>

      <main className="content">
        {clientId === null ? (
          <p className="check check-error">✕ {error ?? "Загрузка клиентов…"}</p>
        ) : tab === "home" ? (
          <Home
            clientName={client?.name ?? ""}
            accounts={accounts}
            payments={payments}
            error={error}
            onOpenAssistant={() => setTab("assistant")}
          />
        ) : tab === "payments" ? (
          <PaymentsList payments={payments} />
        ) : tab === "assistant" ? (
          <Chat key={clientId} clientId={clientId} onPaymentChanged={refresh} />
        ) : (
          <p className="muted">Раздел недоступен в демо.</p>
        )}
      </main>

      <nav className="bottom-nav" aria-label="Основная навигация">
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            className={`nav-item ${tab === t.id ? "is-active" : ""}`}
            onClick={() => selectTab(t.id)}
          >
            <span className="nav-icon">{t.icon}</span>
            <span>{t.label}</span>
          </button>
        ))}
      </nav>

      {toast && <div className="toast" role="status">{toast}</div>}
      </div>
    </div>
  );
}

function PaymentsList({ payments }: { payments: Payment[] | null }) {
  if (payments === null) return <div className="skeleton" />;
  if (payments.length === 0) return <p className="muted">Платежей пока нет. Подготовьте платёж в помощнике.</p>;
  return (
    <div>
      <h2 className="section-title">История платежей (имитация)</h2>
      {payments.map((p) => (
        <div key={p.id} className="card row">
          <div>
            <div>{p.recipient_name}</div>
            <div className="muted small mono">{p.id}</div>
            <div className="muted small">{p.status_label}</div>
            {p.error_message && <div className="check check-error small">✕ {p.error_message}</div>}
          </div>
          <div className="amount">{p.amount} {p.currency}</div>
        </div>
      ))}
    </div>
  );
}
