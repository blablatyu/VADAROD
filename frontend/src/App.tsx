import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { Chat } from "./components/Chat";
import { Home } from "./components/Home";
import type { Account, Client, Payment } from "./types";

type Tab = "home" | "payments" | "assistant" | "documents" | "more";
type Theme = "system" | "light" | "dark";

const THEME_KEY = "sber-demo-theme";

const TABS: { id: Tab; label: string; icon: string }[] = [
  { id: "home", label: "Главный", icon: "⌂" },
  { id: "payments", label: "Платежи", icon: "₽" },
  { id: "assistant", label: "Помощник", icon: "✦" },
  { id: "documents", label: "Документы", icon: "▤" },
  { id: "more", label: "Ещё", icon: "⋯" },
];

const THEMES: { id: Theme; label: string; icon: string }[] = [
  { id: "system", label: "Системная", icon: "◐" },
  { id: "light", label: "Светлая", icon: "☀" },
  { id: "dark", label: "Тёмная", icon: "☾" },
];

function initials(name: string) {
  return name
    .replace(/^(ИП|ООО|ОАО|ЗАО|РУП|УП)\s+/i, "")
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0] ?? "")
    .join("")
    .toUpperCase();
}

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
    <div className="stage">
      <div className="aurora aurora-a" aria-hidden="true" />
      <div className="aurora aurora-b" aria-hidden="true" />

      <aside className="controls" aria-label="Панель управления демо">
        <div className="controls-head">
          <span className="controls-kicker">Демо-стенд</span>
          <h1>AI-помощник СберБизнес</h1>
          <p>
            Переключатели ниже — часть демонстрации. В самом приложении их нет, как и в настоящем
            СберБизнесе.
          </p>
        </div>

        <section className="control-group">
          <h2 className="control-label">Оформление</h2>
          <div className="segmented" role="group" aria-label="Тема оформления">
            {THEMES.map((t) => (
              <button
                key={t.id}
                type="button"
                className={theme === t.id ? "is-on" : ""}
                aria-pressed={theme === t.id}
                onClick={() => changeTheme(t.id)}
              >
                <span className="seg-icon" aria-hidden="true">
                  {t.icon}
                </span>
                <span>{t.label}</span>
              </button>
            ))}
          </div>
        </section>

        <section className="control-group">
          <h2 className="control-label">Профиль</h2>
          <div className="profiles">
            {clients.map((c) => (
              <button
                key={c.id}
                type="button"
                className={`profile ${c.id === clientId ? "is-on" : ""}`}
                onClick={() => setClientId(c.id)}
                aria-pressed={c.id === clientId}
              >
                <span className="avatar" aria-hidden="true">
                  {initials(c.name)}
                </span>
                <span className="profile-text">
                  <span className="profile-name">{c.name}</span>
                  <span className="profile-meta">ID {c.id}</span>
                </span>
                <span className="profile-dot" aria-hidden="true" />
              </button>
            ))}
            {clients.length === 0 && <p className="muted small">Загрузка профилей…</p>}
          </div>
        </section>

        <p className="controls-note">
          Платёж выполняется только после кнопки «Подтвердить». Всё это имитация банка.
        </p>
      </aside>

      <div className="device">
        <div className="app">
          <div className="statusbar" aria-hidden="true">
            <span>{clock}</span>
            <span className="island" />
            <span className="status-icons">●●● ▮</span>
          </div>

          <header className="topbar">
            <div className="brand">
              <span className="logo">СБ</span>
              <div>
                <div className="brand-title">СберБизнес</div>
                <div className="brand-sub">{client?.name ?? "Загрузка…"}</div>
              </div>
            </div>
            <span className="badge-sim">Демо · имитация</span>
          </header>

          <main className="content">
            {clientId === null ? (
              <p className="check check-error">✕ {error ?? "Загрузка клиентов…"}</p>
            ) : (
              <div className="screen" key={`${tab}-${clientId}`}>
                {tab === "home" ? (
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
              </div>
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

          {toast && (
            <div className="toast" role="status">
              {toast}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function PaymentsList({ payments }: { payments: Payment[] | null }) {
  if (payments === null) return <div className="skeleton" />;
  if (payments.length === 0)
    return <p className="muted">Платежей пока нет. Подготовьте платёж в помощнике.</p>;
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
          <div className="amount">
            {p.amount} {p.currency}
          </div>
        </div>
      ))}
    </div>
  );
}
