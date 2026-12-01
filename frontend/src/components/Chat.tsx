import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { startVoiceInput, getRecognitionCtor } from "../voice";
import type { ChatReply, Payment, Step } from "../types";
import { DraftCard } from "./DraftCard";
import { Icon } from "./Icon";

type Message =
  | { id: number; role: "user"; text: string }
  | { id: number; role: "assistant"; reply: ChatReply };

type Props = {
  clientId: number;
  prompt?: { text: string };
  onPaymentChanged: () => void;
};

const STARTERS = [
  "Сколько денег на счетах?",
  "Найди последнюю операцию с ООО Альфа",
  "Оцени остаток через 14 дней",
];

function loadDialogue(key: string): { sessionId?: string; messages: Message[] } {
  try {
    const saved = JSON.parse(localStorage.getItem(key) ?? "{}");
    if (Array.isArray(saved.messages)) return saved;
  } catch { /* Start a fresh dialogue if local storage is unavailable. */ }
  return { messages: [] };
}

export function Chat({ clientId, prompt, onPaymentChanged }: Props) {
  const storageKey = `demo-assistant-dialogue-${clientId}`;
  const [saved] = useState(() => loadDialogue(storageKey));
  const [messages, setMessages] = useState<Message[]>(saved.messages);
  const [sessionId, setSessionId] = useState(saved.sessionId);
  const [input, setInput] = useState("");
  const [pending, setPending] = useState(false);
  const [listening, setListening] = useState(false);
  const [voiceMode, setVoiceMode] = useState(false);
  const [speakReplies, setSpeakReplies] = useState(true);
  const [voiceStart, setVoiceStart] = useState(0);
  const [speaking, setSpeaking] = useState(false);
  const voiceOpen = useRef(false);
  const receiptInput = useRef<HTMLInputElement>(null);
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const nextId = useRef((saved.messages[saved.messages.length - 1]?.id ?? 0) + 1);
  const sending = useRef(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const recRef = useRef<ReturnType<typeof startVoiceInput>>(null);
  const voiceSupported = getRecognitionCtor() !== null;
  const lastReply = messages[messages.length - 1];
  const subtitle = lastReply?.role === "assistant" && lastReply.id > voiceStart ? lastReply.reply : null;

  useEffect(() => {
    try {
      localStorage.setItem(storageKey, JSON.stringify({
        sessionId,
        messages: messages.slice(-80).map(message => message.role === "user" ? message :
          { ...message, reply: { ...message.reply, steps: [], draft: null } }),
      }));
    } catch { /* The active dialogue still works when storage is full. */ }
  }, [messages, sessionId, storageKey]);

  useEffect(() => {
    if (prompt) setInput(prompt.text);
  }, [prompt]);

  useEffect(() => () => {
    voiceOpen.current = false;
    recRef.current?.abort();
    window.speechSynthesis?.cancel();
  }, []);

  useEffect(() => {
    const el = scrollRef.current;
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: reducedMotion ? "instant" : "smooth" });
  }, [messages.length, pending]);

  function speak(text: string) {
    const engine = window.speechSynthesis;
    const voice = engine?.getVoices().find(v => v.localService && v.lang.toLowerCase().startsWith("ru"));
    if (!voice) {
      setVoiceError("Локальный русский голос недоступен. Ответ показан субтитрами.");
      return;
    }
    engine.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.voice = voice;
    utterance.lang = voice.lang;
    utterance.onstart = () => { if (voiceOpen.current) setSpeaking(true); };
    utterance.onend = () => setSpeaking(false);
    utterance.onerror = () => setSpeaking(false);
    engine.speak(utterance);
  }

  async function send(text: string, receipt?: File) {
    const message = text.trim();
    if (!message || sending.current) return;
    sending.current = true;
    const userId = nextId.current++;
    setMessages((m) => [...m, { id: userId, role: "user", text: message }]);
    setInput("");
    setPending(true);
    try {
      if (receipt && receipt.size > 2 * 1024 * 1024) throw new ApiError("INVALID_RECEIPT", "Выберите файл чека до 2 МБ.");
      const res = receipt ? await api.receipt(clientId, receipt, sessionId) : await api.chat(clientId, message, sessionId);
      setSessionId(res.session.session_id);
      setMessages((m) => [...m, { id: nextId.current++, role: "assistant", reply: res.reply }]);
      if (voiceOpen.current && speakReplies) speak(res.reply.reply);
      if (res.reply.draft) onPaymentChanged();
    } catch (err) {
      if (err instanceof ApiError && err.code === "SESSION_NOT_FOUND") setSessionId(undefined);
      const text = err instanceof ApiError ? err.message : "Не удалось получить ответ сервера.";
      setMessages((m) => [
        ...m,
        {
          id: nextId.current++,
          role: "assistant",
          reply: {
            reply: text,
            steps: [],
            draft: null,
            clarification: false,
            error: text,
            suggestions: [],
            mode: "error",
            llm_configured: false,
          },
        },
      ]);
    } finally {
      sending.current = false;
      setPending(false);
    }
  }

  function toggleVoice() {
    if (listening) {
      recRef.current?.stop();
      return;
    }
    window.speechSynthesis?.cancel();
    setSpeaking(false);
    setVoiceError(null);
    setListening(true);
    try { recRef.current = startVoiceInput(
      (text) => {
        setListening(false);
        if (voiceOpen.current) setInput(text);
      },
      (msg) => {
        setListening(false);
        setVoiceError(msg);
      },
      () => setListening(false),
    ); } catch {
      recRef.current = null;
      setVoiceError("Микрофон не запустился. Проверьте разрешение браузера.");
    }
    if (!recRef.current) setListening(false);
  }

  function closeVoice() {
    voiceOpen.current = false;
    setVoiceMode(false);
    setVoiceError(null);
    setListening(false);
    setSpeaking(false);
    recRef.current?.abort();
    window.speechSynthesis?.cancel();
  }

  function updateDraft(payment: Payment) {
    setMessages((list) =>
      list.map((m) =>
        m.role === "assistant" && m.reply.draft?.id === payment.id
          ? { ...m, reply: { ...m.reply, draft: { ...payment, checks: m.reply.draft.checks } } }
          : m,
      ),
    );
    onPaymentChanged();
  }

  return (
    <div className={`chat ${voiceMode ? "voice-mode" : ""}`}>
      <div className="section-head chat-heading">
        <h1 className="page-title">{voiceMode ? "Голосовой диалог" : "ИИ-помощник"}</h1>
        {voiceMode && <button className="icon-btn" type="button" onClick={closeVoice} aria-label="Закрыть голосовой режим"><Icon name="close" /></button>}
        {lastReply?.role === "assistant" && lastReply.reply.mode === "local-llm" &&
          <span className="badge-sim">Локальная модель</span>}
      </div>
      {voiceMode && <>
        <div className="voice-caption" role="status" aria-live="polite">
          <div className={`voice-light ${listening || speaking || pending ? "is-active" : ""}`} aria-hidden="true" />
          <div className="voice-subtitles" tabIndex={0}>
            {pending ? "Готовлю ответ…" : subtitle?.reply ?? (listening ? "Слушаю…" : "Задайте вопрос голосом или текстом")}
          </div>
          {subtitle?.draft && <button className="chip" type="button" onClick={closeVoice}>Открыть черновик в чате</button>}
        </div>
        <section className="voice-panel" aria-label="Управление голосом">
          <button type="button" className={`voice-orb ${listening ? "is-listening" : ""}`} onClick={toggleVoice}
            disabled={pending || !voiceSupported} aria-label={listening ? "Остановить запись" : "Начать запись"}>
            <Icon name="microphone" />
          </button>
          <span>{speaking ? "Озвучиваю ответ" : listening ? "Идёт запись" : voiceSupported ? "Нажмите, чтобы говорить" : "Распознавание голоса недоступно"}</span>
          <label><input type="checkbox" checked={speakReplies} onChange={(e) => {
            setSpeakReplies(e.target.checked);
            if (!e.target.checked) { window.speechSynthesis?.cancel(); setSpeaking(false); }
          }} /> Озвучивать ответы</label>
          {subtitle && <button className="chip" type="button" onClick={() => speak(subtitle.reply)}>Прослушать ответ</button>}
        </section>
      </>}
      <div className="chat-scroll" hidden={voiceMode} ref={scrollRef} role="log" aria-label="Диалог с помощником">
        {!messages.length && (
          <div className="chat-welcome">
            <span className="welcome-icon"><Icon name="sparkle" /></span>
            <h2>Чем помочь?</h2>
            <p>Проверю остатки, найду операцию или подготовлю черновик платежа.</p>
            <Suggestions items={STARTERS} send={send} />
          </div>
        )}
      {messages.map((m) =>
        m.role === "user" ? (
          <div key={m.id} className="bubble bubble-user">
            {m.text}
          </div>
        ) : (
          <div key={m.id} className="assistant-block">
            <div className="bubble bubble-assistant">{m.reply.reply}</div>
            {m.reply.mode === "llm-fallback" && <p className="hint">Модель недоступна. Ответ сформирован в демо-режиме.</p>}
            {m.reply.steps.length > 0 && <StepTimeline steps={m.reply.steps} />}
            {m.reply.draft && (
              <DraftCard clientId={clientId} draft={m.reply.draft} onUpdate={updateDraft} />
            )}
            {m.reply.suggestions.length > 0 && (
              <Suggestions items={m.reply.suggestions} send={send} />
            )}
          </div>
        ),
      )}
      {pending && <div className="bubble bubble-assistant typing">Готовлю ответ…</div>}
      </div>

      <form
        className="composer"
        onSubmit={(e) => {
          e.preventDefault();
          void send(input);
        }}
      >
        {!voiceMode && <button
          type="button"
          className={`icon-btn ${listening ? "is-listening" : ""}`}
          onClick={() => { voiceOpen.current = true; setVoiceStart(lastReply?.id ?? 0); setVoiceMode(true); toggleVoice(); }}
          disabled={pending}
          aria-label="Голосовой режим"
          title={voiceSupported ? "Голосовой ввод" : "Голос недоступен в этом браузере"}
        >
          <Icon name="microphone" />
        </button>}
        {!voiceMode && <button className="icon-btn" type="button" disabled={pending} aria-label="Прикрепить чек"
          onClick={() => receiptInput.current?.click()}><Icon name="attachment" /></button>}
        <input hidden ref={receiptInput} type="file" accept=".txt,.png,.jpg,.jpeg" onChange={event => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (file) void send(`Чек: ${file.name}`, file);
        }} />
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Напишите запрос"
          aria-label="Запрос агенту"
          maxLength={1000}
        />
        <button type="submit" className="btn btn-primary send-button" aria-label="Отправить" disabled={pending || !input.trim()}>
          <Icon name="send" />
        </button>
      </form>
      {voiceError && <p className="hint check-warn">! {voiceError}</p>}
    </div>
  );
}

function Suggestions({ items, send }: { items: string[]; send: (text: string) => void }) {
  return (
    <details className="chat-suggestions">
      <summary><span className="suggestions-open">Показать подсказки</span><span className="suggestions-close">Скрыть подсказки</span></summary>
      <div className="chips">
        {items.map(text => <button key={text} type="button" className="chip" onClick={() => send(text)}>{text}</button>)}
      </div>
    </details>
  );
}

function StepTimeline({ steps }: { steps: Step[] }) {
  return (
    <details className="execution">
      <summary>Шаги помощника · {steps.length}</summary>
      <ol className="timeline" aria-label="Шаги агента">
      {steps.map((s) => (
        <li key={s.request_id} className={`step step-${s.status}`}>
          <span className="step-mark">{s.status === "ok" ? "✓" : "✕"}</span>
          <div>
            <div className="step-title">{s.title}</div>
            <div className="step-meta mono">
              {s.tool} · HTTP {s.http_status} · {s.request_id}
              {s.simulated ? " · имитация" : ""}
            </div>
            {s.status === "error" && s.error && <div className="step-error">{s.error}</div>}
          </div>
        </li>
      ))}
      </ol>
    </details>
  );
}
