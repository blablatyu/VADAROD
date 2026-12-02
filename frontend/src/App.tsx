import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { Chat } from "./components/Chat";
import { Contacts } from "./components/Contacts";
import { localRussianVoices, sortRussianVoices } from "./voice";
import { formatMoney, Home, TransactionList } from "./components/Home";
import { Icon, type IconName } from "./components/Icon";
import { SberMark } from "./components/SberMark";
import type {
  Account, AssistantPermissions, AssistantStatus, BankTransaction, Client, Payment, SpeechStatus,
} from "./types";

type Tab = "home" | "history" | "payments" | "assistant" | "contacts" | "settings";
type SettingsSection = "assistant" | "appearance";
type Theme = "system" | "light" | "dark";
type Overview = {
  clientId: number;
  accounts: Account[];
  payments: Payment[];
  transactions: BankTransaction[];
};

const THEME_KEY = "sber-demo-theme";
const VOICE_SPEED_PRESETS = [50, 75, 100, 125, 150, 175, 200];
const MIN_VOICE_SPEED = 50;
const MAX_VOICE_SPEED = 200;
const VOICE_SPEED_BUTTON_STEP = 5;
const NORMAL_VOICE_RATE = 1;
const voiceSpeedFormat = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const formatVoiceSpeed = (speed: number) => `${voiceSpeedFormat.format(speed / 100)}x`;
const TABS: { id: Tab; label: string; icon: IconName }[] = [
  { id: "home", label: "Главная", icon: "home" },
  { id: "history", label: "Операции", icon: "history" },
  { id: "payments", label: "Платежи", icon: "transfer" },
  { id: "settings", label: "Настройки", icon: "settings" },
];
const THEMES: { id: Theme; label: string; icon: IconName }[] = [
  { id: "system", label: "Система", icon: "system" },
  { id: "light", label: "Светлая", icon: "sun" },
  { id: "dark", label: "Тёмная", icon: "moon" },
];
const PERMISSIONS_KEY = "demo-assistant-permissions";
const SHOW_STEPS_KEY = "demo-assistant-show-steps";
const DEFAULT_PERMISSIONS: AssistantPermissions = {
  contacts_create: true,
  contacts_delete: true,
  draft_edit: true,
};
const FALLBACK_CAPABILITIES: AssistantStatus["capabilities"] = [
  {
    key: "contacts_create", title: "Создание контактов", enabled: true,
    description: "Ассистент предлагает карточку контакта и сохраняет её только после кнопки «Сохранить контакт».",
  },
  {
    key: "contacts_delete", title: "Удаление контактов", enabled: true,
    description: "Ассистент может предложить удалить контакт, но удаление — только по отдельной кнопке в чате.",
  },
  {
    key: "draft_edit", title: "Редактирование черновика", enabled: true,
    description: "Можно изменить счёт списания, сумму, назначение и счёт получателя до подтверждения платежа.",
  },
];

function loadPermissions(): AssistantPermissions {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(PERMISSIONS_KEY) ?? "{}");
    if (!saved || typeof saved !== "object") return { ...DEFAULT_PERMISSIONS };
    const values = saved as Record<string, unknown>;
    return {
      contacts_create: typeof values.contacts_create === "boolean" ? values.contacts_create : true,
      contacts_delete: typeof values.contacts_delete === "boolean" ? values.contacts_delete : true,
      draft_edit: typeof values.draft_edit === "boolean" ? values.draft_edit : true,
    };
  } catch {
    return { ...DEFAULT_PERMISSIONS };
  }
}

function useTheme() {
  const [theme, setTheme] = useState<Theme>(() => {
    const saved = window.localStorage.getItem(THEME_KEY);
    return saved === "light" || saved === "dark" || saved === "system" ? saved : "dark";
  });

  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      document.documentElement.dataset.theme = theme === "system" ? (media.matches ? "dark" : "light") : theme;
    };
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, [theme]);

  function change(next: Theme) {
    window.localStorage.setItem(THEME_KEY, next);
    setTheme(next);
  }
  return { theme, change };
}

export function App() {
  const [clients, setClients] = useState<Client[]>([]);
  const [clientId, setClientId] = useState<number | null>(null);
  const [tab, setTab] = useState<Tab>("home");
  const [settingsSection, setSettingsSection] = useState<SettingsSection | null>(null);
  const [sessionEnded, setSessionEnded] = useState(false);
  const [voiceUri, setVoiceUri] = useState(() => localStorage.getItem("demo-assistant-voice") ?? "");
  const [voiceSpeed, setVoiceSpeed] = useState(() => {
    const saved = Number(localStorage.getItem("demo-assistant-voice-speed") ?? 100);
    if (!Number.isFinite(saved) || saved < MIN_VOICE_SPEED || saved > MAX_VOICE_SPEED) return 100;
    return Math.round(saved);
  });
  useEffect(() => {
    localStorage.setItem("demo-assistant-voice-speed", String(voiceSpeed));
  }, [voiceSpeed]);
  const voiceSpeedLabel = formatVoiceSpeed(voiceSpeed);
  const [voices, setVoices] = useState(() => sortRussianVoices(localRussianVoices()));
  const [speechStatus, setSpeechStatus] = useState<SpeechStatus | null>(null);
  useEffect(() => {
    const engine = window.speechSynthesis;
    const sync = () => setVoices(sortRussianVoices(localRussianVoices()));
    engine?.addEventListener("voiceschanged", sync);
    sync();
    return () => engine?.removeEventListener("voiceschanged", sync);
  }, []);
  useEffect(() => {
    api.speechStatus()
      .then(setSpeechStatus)
      .catch(() => setSpeechStatus({ available: false, engine: null, label: "", speaker: "", voices: [] }));
  }, []);
  const [disabledProfiles, setDisabledProfiles] = useState<number[]>(() => {
    try {
      const saved: unknown = JSON.parse(localStorage.getItem("demo-disabled-assistant") ?? "[]");
      return Array.isArray(saved) ? saved.filter((id): id is number => Number.isInteger(id)) : [];
    } catch { return []; }
  });
  const [permissions, setPermissions] = useState<AssistantPermissions>(loadPermissions);
  const [showSteps, setShowSteps] = useState(() => localStorage.getItem(SHOW_STEPS_KEY) !== "0");
  useEffect(() => {
    localStorage.setItem(PERMISSIONS_KEY, JSON.stringify(permissions));
  }, [permissions]);
  useEffect(() => {
    localStorage.setItem(SHOW_STEPS_KEY, showSteps ? "1" : "0");
  }, [showSteps]);
  const [assistantInfo, setAssistantInfo] = useState<AssistantStatus | null>(null);
  useEffect(() => {
    if (clientId === null) return;
    let active = true;
    api.assistantStatus(clientId)
      .then(status => { if (active) setAssistantInfo(status); })
      .catch(() => { if (active) setAssistantInfo(null); });
    return () => { active = false; };
  }, [clientId]);
  const [overview, setOverview] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [prompt, setPrompt] = useState<{ text: string }>();
  const version = useRef(0);
  const selectedClient = useRef<number | null>(null);
  const content = useRef<HTMLElement>(null);
  const sessionDialog = useRef<HTMLDialogElement>(null);
  const { theme, change: changeTheme } = useTheme();

  useEffect(() => {
    api.clients().then(({ clients }) => {
      setClients(clients);
      selectedClient.current = clients[0]?.id ?? null;
      setClientId(selectedClient.current);
      if (!clients.length) setError("Нет профилей. Загрузите демо-данные.");
    }).catch(() => setError("Сервер недоступен. Запустите backend."));
  }, []);

  const refresh = useCallback(async () => {
    if (clientId === null || clientId !== selectedClient.current) return;
    const requestVersion = ++version.current;
    try {
      const [acc, pay, tx] = await Promise.all([
        api.accounts(clientId), api.payments(clientId), api.transactions(clientId),
      ]);
      if (requestVersion !== version.current) return;
      setOverview({ clientId, accounts: acc.accounts, payments: pay.payments, transactions: tx.transactions });
      setError(null);
    } catch {
      if (requestVersion === version.current) setError("Не удалось загрузить данные демо-банка.");
    }
  }, [clientId]);

  useEffect(() => {
    void refresh();
    return () => { version.current++; };
  }, [refresh]);

  useEffect(() => {
    if (content.current) content.current.scrollTop = 0;
  }, [tab, clientId]);

  function selectClient(id: number) {
    if (id !== clientId) {
      version.current++;
      selectedClient.current = id;
      setError(null);
      setPrompt(undefined);
      setClientId(id);
    }
  }

  function openAssistant(text?: string) {
    if (text && assistantEnabled) setPrompt({ text });
    setTab("assistant");
  }

  function openSettings() {
    setSettingsSection(null);
    setTab("settings");
  }

  function openSessionDialog() {
    const dialog = sessionDialog.current;
    const phone = dialog?.closest(".app");
    if (!dialog || !phone || dialog.open) return;
    const { left, top, width, height } = phone.getBoundingClientRect();
    dialog.style.setProperty("--phone-center-x", `${left + width / 2}px`);
    dialog.style.setProperty("--phone-center-y", `${top + height / 2}px`);
    dialog.style.setProperty("--phone-width", `${width}px`);
    dialog.style.setProperty("--phone-height", `${height}px`);
    dialog.showModal();
  }

  function endSession() {
    sessionDialog.current?.close();
    setSessionEnded(true);
    setTab("home");
    setPrompt(undefined);
  }

  const assistantEnabled = clientId === null || !disabledProfiles.includes(clientId);
  function toggleAssistant() {
    if (clientId === null) return;
    const next = assistantEnabled ? [...disabledProfiles, clientId] : disabledProfiles.filter(id => id !== clientId);
    setDisabledProfiles(next);
    localStorage.setItem("demo-disabled-assistant", JSON.stringify(next));
    setPrompt(undefined);
  }

  function togglePermission(key: keyof AssistantPermissions) {
    setPermissions(current => ({ ...current, [key]: !current[key] }));
  }

  const capabilities = assistantInfo?.capabilities?.length ? assistantInfo.capabilities : FALLBACK_CAPABILITIES;
  const enabledCapabilities = capabilities.filter(capability => permissions[capability.key]).length;
  const assistantMode = assistantInfo?.llm_configured
    ? `Модель: ${assistantInfo.model || assistantInfo.provider}`
    : "Демо-правила без LLM";

  const client = clients.find((candidate) => candidate.id === clientId);
  const data = overview?.clientId === clientId ? overview : null;
  const activeTab = TABS.findIndex((item) => item.id === (tab === "contacts" ? "payments" : tab));
  const themeLabel = THEMES.find((item) => item.id === theme)?.label ?? "Система";
  const serverVoices = speechStatus?.voices ?? [];
  const defaultServerVoice = speechStatus?.speaker || serverVoices[0]?.id || "";
  const selectValue = (() => {
    if (voiceUri.startsWith("server:")) {
      return serverVoices.some(voice => `server:${voice.id}` === voiceUri) ? voiceUri : "";
    }
    if (voiceUri && voices.some(voice => voice.voiceURI === voiceUri)) return voiceUri;
    return speechStatus?.available && defaultServerVoice ? `server:${defaultServerVoice}` : "";
  })();
  const assistantControls = (
    <section className="control-group assistant-setting">
      <button type="button" className="switch-row" role="switch" aria-checked={assistantEnabled}
        disabled={clientId === null} onClick={toggleAssistant}>
        <span className="switch-text">
          <strong>ИИ-помощник</strong>
          <small>{assistantEnabled ? "Включён" : "Выключен · обычный функционал банка"}</small>
        </span>
        <span className="switch-track" aria-hidden="true" />
      </button>
      <div className="assistant-mode">
        <span className="settings-card-icon"><Icon name="sparkle" /></span>
        <span className="assistant-mode-text">
          <strong>{assistantMode}</strong>
          <small>
            {assistantInfo?.llm_configured
              ? "Ответы формирует подключённая модель, действия проверяет сервер."
              : "Сценарии и демо-ответы работают без ключа модели."}
          </small>
        </span>
      </div>
      <div className="assistant-facts" aria-label="Параметры демо-банка">
        <span>Валюта: {assistantInfo?.currency ?? "BYN"}</span>
        <span>Лимит платежа: {assistantInfo ? formatMoney(assistantInfo.payment_limit) : "—"} {assistantInfo?.currency ?? "BYN"}</span>
      </div>
      <h2 className="control-label assistant-section-label">
        Возможности · {enabledCapabilities} из {capabilities.length}
      </h2>
      <div className="capability-list">
        {capabilities.map(capability => (
          <button key={capability.key} type="button" className="switch-row capability-row" role="switch"
            aria-checked={permissions[capability.key]} onClick={() => togglePermission(capability.key)}>
            <span className="switch-text">
              <strong>{capability.title}</strong>
              <small>{capability.description}</small>
            </span>
            <span className="switch-track" aria-hidden="true" />
          </button>
        ))}
        <button type="button" className="switch-row capability-row" role="switch" aria-checked={showSteps}
          onClick={() => setShowSteps(value => !value)}>
          <span className="switch-text">
            <strong>Показывать шаги</strong>
            <small>Инструменты и результаты выполнения под ответом помощника.</small>
          </span>
          <span className="switch-track" aria-hidden="true" />
        </button>
      </div>
      <div className="assistant-locked">
        <span className="settings-card-icon"><Icon name="shield" /></span>
        <span className="switch-text">
          <strong>Подтверждение платежа</strong>
          <small>Всегда отдельной кнопкой в карточке. Ни модель, ни текст «подтверждаю» не заменяют действие пользователя.</small>
        </span>
        <span className="settings-badge">Всегда</span>
      </div>
      <label className="voice-setting">
        Голос помощника
        <select value={selectValue}
          disabled={!voices.length && !speechStatus?.available} onChange={(event) => {
            setVoiceUri(event.target.value);
            localStorage.setItem("demo-assistant-voice", event.target.value);
          }}>
          {!serverVoices.length && (
            <option value="">
              {speechStatus?.available ? `${speechStatus.label} · локально` : "Женский голос браузера (авто)"}
            </option>
          )}
          {serverVoices.map(voice => (
            <option key={voice.id} value={`server:${voice.id}`}>
              {voice.label} · {voice.gender === "male" ? "мужской" : "женский"} · локально
            </option>
          ))}
          {voices.map(voice => <option key={voice.voiceURI} value={voice.voiceURI}>{voice.name}</option>)}
        </select>
      </label>
      <details className="voice-setup">
        <summary>{speechStatus?.available ? "Нейроголос подключён" : "Как включить нейроголос"}</summary>
        <p>
          {speechStatus?.available
            ? "Silero v5: «Анна» (женский) и «Артём» (мужской). Синтез работает локально, без сети; ударения и «ё» расставляются автоматически."
            : "Сейчас используется голос браузера. Женский и мужской нейроголоса Silero v5 включаются за три шага."}
        </p>
        {!speechStatus?.available && (
          <ol>
            <li><code>pip install -r backend/requirements-voice.txt</code></li>
            <li><code>python backend/manage.py setup_voice</code></li>
            <li>Перезапустить backend и обновить страницу.</li>
          </ol>
        )}
        <p>
          Модель занимает около 140 МБ и скачивается один раз. Голоса: «Анна» (<code>baya</code>) и{" "}
          «Артём» (<code>aidar</code>); голос по умолчанию задаётся в{" "}
          <code>backend/.env</code> параметром <code>VOICE_SILERO_SPEAKER</code>. Отключить серверный
          синтез можно через{" "}
          <code>VOICE_PROVIDER=browser</code>.
        </p>
      </details>
      <div className="voice-setting voice-speed-setting">
        <div className="voice-speed-label"><span>Скорость голоса</span><output>{voiceSpeedLabel}</output></div>
        <div className="voice-speed">
          <button type="button" className="icon-btn" aria-label="Замедлить голос" disabled={voiceSpeed === MIN_VOICE_SPEED}
            onClick={() => setVoiceSpeed(speed => Math.max(MIN_VOICE_SPEED, speed - VOICE_SPEED_BUTTON_STEP))}>−</button>
          <input type="range" min={MIN_VOICE_SPEED} max={MAX_VOICE_SPEED} step={1} value={voiceSpeed}
            aria-label="Скорость голоса" aria-valuetext={voiceSpeedLabel}
            onChange={event => setVoiceSpeed(event.target.valueAsNumber)} />
          <button type="button" className="icon-btn" aria-label="Ускорить голос" disabled={voiceSpeed === MAX_VOICE_SPEED}
            onClick={() => setVoiceSpeed(speed => Math.min(MAX_VOICE_SPEED, speed + VOICE_SPEED_BUTTON_STEP))}>+</button>
        </div>
        <div className="voice-speed-presets" role="group" aria-label="Быстрые скорости голоса">
          {VOICE_SPEED_PRESETS.map(speed => (
            <div className="voice-speed-preset" key={speed}>
              <button type="button" className="chip" aria-pressed={voiceSpeed === speed}
                aria-label={speed === 100 ? "1x Normal" : formatVoiceSpeed(speed)}
                onClick={() => setVoiceSpeed(speed)}>{formatVoiceSpeed(speed)}</button>
              {speed === 100 && <span aria-hidden="true">Normal</span>}
            </div>
          ))}
        </div>
      </div>
      </section>
  );
  const themeControls = (
    <section className="control-group">
      <h2 className="control-label">Тема</h2>
      <div className="segmented" role="group" aria-label="Тема оформления">
        {THEMES.map((item) => (
          <button key={item.id} type="button" className={theme === item.id ? "is-on" : ""}
            aria-pressed={theme === item.id} onClick={() => changeTheme(item.id)}>
            <Icon name={item.icon} />
            {item.label}
          </button>
        ))}
      </div>
    </section>
  );
  const profileControls = (
    <section className="control-group">
      <h2 className="control-label">Профиль</h2>
      <div className="profiles">
        {clients.map((item) => (
          <button key={item.id} type="button" className={`profile ${item.id === clientId ? "is-on" : ""}`}
            onClick={() => selectClient(item.id)} aria-pressed={item.id === clientId}>
            <span className="avatar"><Icon name="building" /></span>
            <span className="profile-name">{item.name}</span>
            <span className="profile-dot" aria-hidden="true" />
          </button>
        ))}
        {!clients.length && <p className="muted small">{error ?? "Загружаем профили…"}</p>}
      </div>
    </section>
  );
  const demoControls = data && data.accounts.length > 0
    ? <DemoBalanceEditor key={data.clientId} clientId={data.clientId} accounts={data.accounts} refresh={refresh} />
    : null;
  const controls = (
    <>
      {themeControls}
      {profileControls}
      {demoControls}
    </>
  );

  return (
    <div className="stage">
      <aside className="controls" aria-label="Настройки демонстрации">
        <div className="controls-head">
          <span className="controls-kicker">Беларусь · демо-стенд</span>
          <h2>Сбер Бизнес</h2>
          <p>Тестовая среда для работы со счетами, платежами и курсами НБРБ.</p>
        </div>
        {controls}
      </aside>
      <div className="device">
        <div className="app">
          <div className="phone-chrome" aria-hidden="true"><span /><i /></div>
          <header className="topbar">
            <div className="brand">
              <span className="logo logo-sber"><SberMark /></span>
              <div>
                <div className="brand-title">Сбер Бизнес</div>
                <div className="brand-sub">
                  Беларусь · {sessionEnded ? "Банк для бизнеса" : client?.name ?? "Банк для бизнеса"}
                </div>
              </div>
            </div>
            <div className="topbar-actions">
              <span className="badge-sim">Имитация банка</span>
              {!sessionEnded && (
                <button type="button" className="icon-btn settings-toggle" aria-label="Настройки"
                  onClick={openSettings}>
                  <Icon name="settings" />
                </button>
              )}
            </div>
          </header>

          <main className="content" ref={content}>
            {sessionEnded ? (
              <div className="session-ended">
                <span className="welcome-icon"><Icon name="logout" /></span>
                <h1 className="page-title">Сессия завершена</h1>
                <p>Вы вышли из демо-банка на этом устройстве. Это имитация: реальные деньги не двигались.</p>
                <button className="btn btn-primary" type="button" onClick={() => { setSessionEnded(false); setTab("home"); }}>
                  Войти снова
                </button>
              </div>
            ) : clientId === null ? (
              error ? <p className="check check-error" role="alert">{error}</p> : <div className="skeleton" />
            ) : (
              <>
                <div className="screen" hidden={tab !== "home"}>
                  <Home key={clientId} clientId={clientId} accounts={data?.accounts ?? null} transactions={data?.transactions ?? null}
                    error={error} onOpenAssistant={openAssistant} onOpenHistory={() => setTab("history")}
                    onAccountsChanged={refresh} assistantEnabled={assistantEnabled} />
                </div>
                {tab === "history" && (
                  <div className="screen">
                    <h1 className="page-title">Операции</h1>
                    <div className="ledger-panel">
                      {error ? <p className="check check-error" role="alert">{error}</p> :
                        <TransactionList transactions={data?.transactions ?? null} />}
                    </div>
                  </div>
                )}
                {tab === "payments" && (
                  <div className="screen">
                    <h1 className="page-title">Платежи</h1>
                    <div className="payments-actions">
                      <button className="btn btn-primary" type="button" onClick={() => openAssistant("Подготовь платёж")}>
                        <Icon name="transfer" /> Новый платёж
                      </button>
                      <button className="btn btn-ghost" type="button" onClick={() => setTab("contacts")}>Справочник</button>
                    </div>
                    {error ? <p className="check check-error" role="alert">{error}</p> :
                      <PaymentsList payments={data?.payments ?? null} />}
                  </div>
                )}
                {tab === "contacts" && <div className="screen"><Contacts key={clientId} clientId={clientId} onBack={() => setTab("payments")} /></div>}
                {tab === "settings" && (
                  settingsSection ? (
                    <div className="screen settings-screen settings-detail">
                      <div className="settings-detail-head">
                        <button className="icon-btn settings-back" type="button"
                          onClick={() => setSettingsSection(null)} aria-label="Назад">
                          <Icon name="back" />
                        </button>
                        <h1 className="page-title">
                          {settingsSection === "assistant" ? "Настройка ИИ" : "Оформление"}
                        </h1>
                      </div>
                      <section className="settings-card">
                        {settingsSection === "assistant" && assistantControls}
                        {settingsSection === "appearance" && themeControls}
                      </section>
                    </div>
                  ) : (
                    <div className="screen settings-screen">
                      <h1 className="page-title">Настройки</h1>
                      <section className="settings-group" aria-label="Настройки приложения">
                        <button className="settings-item" type="button" onClick={() => setSettingsSection("assistant")}>
                          <span className="settings-card-icon"><Icon name="sparkle" /></span>
                          <span className="settings-item-text">
                            <strong>ИИ-помощник</strong>
                            <small>{assistantEnabled
                              ? `Включён · возможностей: ${enabledCapabilities} из ${capabilities.length}`
                              : "Выключен · обычный функционал банка"}</small>
                          </span>
                          <span className={`settings-state ${assistantEnabled ? "is-on" : ""}`}>
                            {assistantEnabled ? "Вкл." : "Выкл."}
                          </span>
                          <Icon name="chevron" />
                        </button>
                        <button className="settings-item" type="button" onClick={() => setSettingsSection("appearance")}>
                          <span className="settings-card-icon"><Icon name="moon" /></span>
                          <span className="settings-item-text">
                            <strong>Оформление</strong>
                            <small>Тема интерфейса</small>
                          </span>
                          <span className="settings-state">{themeLabel}</span>
                          <Icon name="chevron" />
                        </button>
                      </section>
                      <h2 className="settings-group-label">Сервисы</h2>
                      <section className="settings-group" aria-label="Сервисы банка">
                        <div className="settings-item is-stub">
                          <span className="settings-card-icon"><Icon name="bell" /></span>
                          <span className="settings-item-text">
                            <strong>Уведомления</strong>
                            <small>Push, SMS и e-mail</small>
                          </span>
                          <span className="settings-badge">Скоро</span>
                        </div>
                        <div className="settings-item is-stub">
                          <span className="settings-card-icon"><Icon name="shield" /></span>
                          <span className="settings-item-text">
                            <strong>Безопасность</strong>
                            <small>Вход, лимиты и устройства</small>
                          </span>
                          <span className="settings-badge">Скоро</span>
                        </div>
                        <div className="settings-item is-stub">
                          <span className="settings-card-icon"><Icon name="document" /></span>
                          <span className="settings-item-text">
                            <strong>Документы</strong>
                            <small>Выписки и справки</small>
                          </span>
                          <span className="settings-badge">Скоро</span>
                        </div>
                        <div className="settings-item is-stub">
                          <span className="settings-card-icon"><Icon name="help" /></span>
                          <span className="settings-item-text">
                            <strong>Поддержка</strong>
                            <small>Чат с банком и телефон</small>
                          </span>
                          <span className="settings-badge">Скоро</span>
                        </div>
                        <div className="settings-item is-stub">
                          <span className="settings-card-icon"><Icon name="info" /></span>
                          <span className="settings-item-text">
                            <strong>О приложении</strong>
                            <small>Сбер Бизнес · Беларусь · демо</small>
                          </span>
                          <span className="settings-badge">0.1</span>
                        </div>
                      </section>
                      <h2 className="settings-group-label">Сессия</h2>
                      <section className="settings-group" aria-label="Сессия">
                        <button className="settings-item is-danger" type="button" onClick={openSessionDialog}>
                          <span className="settings-card-icon"><Icon name="logout" /></span>
                          <span className="settings-item-text">
                            <strong>Завершить сессию</strong>
                            <small>Выйти из демо-банка на этом устройстве</small>
                          </span>
                          <Icon name="chevron" />
                        </button>
                      </section>
                      <p className="settings-footnote">Демо-режим: реальные деньги не двигаются.</p>
                      <dialog className="settings-dialog session-dialog" ref={sessionDialog} aria-labelledby="session-dialog-title">
                        <h2 id="session-dialog-title">Завершить сессию?</h2>
                        <p className="dialog-note">
                          Вы выйдете из демо-банка. Операции останутся в истории — это имитация, реальные деньги не двигаются.
                        </p>
                        <div className="draft-actions">
                          <button className="btn btn-ghost" type="button"
                            onClick={() => sessionDialog.current?.close()}>Отмена</button>
                          <button className="btn btn-primary" type="button" onClick={endSession}>Завершить</button>
                        </div>
                      </dialog>
                    </div>
                  )
                )}
                <div className="screen chat-screen" hidden={tab !== "assistant"}>
                  {assistantEnabled
                    ? <Chat key={clientId} clientId={clientId} prompt={prompt} voiceUri={voiceUri}
                        voiceRate={voiceSpeed / 100 * NORMAL_VOICE_RATE}
                        serverVoiceAvailable={Boolean(speechStatus?.available)}
                        permissions={permissions} showSteps={showSteps}
                        onPaymentChanged={refresh} onBack={() => setTab("home")} />
                    : <div className="assistant-off">
                        <span className="welcome-icon"><Icon name="building" /></span>
                        <h1 className="page-title">Обычный функционал банка</h1>
                        <p>ИИ-помощник выключен. Счета, операции и история платежей доступны как обычно.</p>
                        <div className="chips">
                          <button className="btn btn-primary" type="button" onClick={toggleAssistant}>Включить помощника</button>
                          <button className="btn btn-ghost" type="button" onClick={openSettings}>Настройки</button>
                        </div>
                      </div>}
                </div>
              </>
            )}
          </main>
          {!sessionEnded && (
            <nav className="bottom-nav" aria-label="Основная навигация" data-active={activeTab}>
              {TABS.map((item) => (
                <button key={item.id} type="button" className={`nav-item ${tab === item.id ? "is-active" : ""}`}
                  aria-current={tab === item.id ? "page" : undefined}
                  onClick={() => item.id === "settings" ? openSettings() : setTab(item.id)}>
                  <span className="nav-icon"><Icon name={item.icon} /></span>
                  <span>{item.label}</span>
                </button>
              ))}
            </nav>
          )}
        </div>
      </div>
    </div>
  );
}

function DemoBalanceEditor({ clientId, accounts, refresh }: {
  clientId: number;
  accounts: Account[];
  refresh: () => Promise<void>;
}) {
  const [iban, setIban] = useState(accounts[0].iban);
  const [value, setValue] = useState("");
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const account = accounts.find(item => item.iban === iban);

  return (
    <details className="control-group demo-balance">
      <summary>Настроить демо-баланс</summary>
      <form className="voice-setting" onSubmit={async event => {
        event.preventDefault();
        if (saving || !value.trim() || !account) return;
        setSaving(true);
        setNotice("");
        try {
          await api.setDemoBalance(clientId, iban, value.trim());
          await refresh();
          setValue("");
          setNotice("Демо-баланс обновлён.");
        } catch (error) {
          setNotice(error instanceof Error ? error.message : "Не удалось обновить демо-баланс.");
        } finally {
          setSaving(false);
        }
      }}>
        <label>Счёт
          <select value={iban} disabled={saving} onChange={event => {
            setIban(event.target.value);
            setValue("");
            setNotice("");
          }}>
            {accounts.map(item => <option key={item.iban} value={item.iban}>{item.iban}</option>)}
          </select>
        </label>
        <label>Новый остаток, {account?.currency ?? "BYN"}
          <input value={value} inputMode="decimal" maxLength={20} disabled={saving}
            placeholder={account?.balance ?? "0,00"} onChange={event => setValue(event.target.value)} />
        </label>
        <button type="submit" className="btn btn-primary" disabled={saving || !value.trim()}>Сохранить баланс</button>
        {notice && <p role="status">{notice}</p>}
      </form>
    </details>
  );
}

function PaymentsList({ payments }: { payments: Payment[] | null }) {
  if (!payments) return <div className="skeleton" />;
  if (!payments.length) return <p className="empty-state">Здесь появятся черновики и тестовые платежи.</p>;
  return (
    <ul className="ledger ledger-panel">
      {payments.map((payment) => (
        <li key={payment.id} className="ledger-entry">
          <span className="ledger-icon"><Icon name="transfer" /></span>
          <div className="ledger-detail">
            <strong>{payment.recipient_name}</strong>
            <span>{payment.status_label}</span>
            {payment.error_message && <small className="check-error">{payment.error_message}</small>}
          </div>
          <strong className="amount">{formatMoney(payment.amount)} <small>{payment.currency}</small></strong>
        </li>
      ))}
    </ul>
  );
}
