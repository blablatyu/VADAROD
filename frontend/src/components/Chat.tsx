import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { startVoiceInput, getRecognitionCtor, localRussianVoices } from "../voice";
import type { ChatReply, Payment, Step } from "../types";
import { DraftCard } from "./DraftCard";
import { Icon } from "./Icon";

type Message =
  | { id: number; role: "user"; text: string }
  | { id: number; role: "assistant"; reply: ChatReply };

type Props = {
  clientId: number;
  prompt?: { text: string };
  voiceUri: string;
  voiceRate: number;
  onPaymentChanged: () => void;
};

const STARTERS = [
  "Что ты умеешь?",
  "Покажи контакты",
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

export function Chat({ clientId, prompt, voiceUri, voiceRate, onPaymentChanged }: Props) {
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
  const [speechProgress, setSpeechProgress] = useState<number | null>(null);
  const [speechPreparing, setSpeechPreparing] = useState(false);
  const [revealedReply, setRevealedReply] = useState<number>();
  const playback = useRef<{ request: AbortController; audio?: HTMLAudioElement; url?: string } | null>(null);
  const voiceOpen = useRef(false);
  const receiptInput = useRef<HTMLInputElement>(null);
  const clearDialog = useRef<HTMLDialogElement>(null);
  const clearing = useRef(false);
  const [clearPending, setClearPending] = useState(false);
  const [clearError, setClearError] = useState("");

  function openClearDialog() {
    const dialog = clearDialog.current;
    const phone = dialog?.closest(".app");
    if (!dialog || !phone) return;
    const position = () => {
      const { left, top, width, height } = phone.getBoundingClientRect();
      dialog.style.setProperty("--phone-center-x", `${left + width / 2}px`);
      dialog.style.setProperty("--phone-center-y", `${top + height / 2}px`);
      dialog.style.setProperty("--phone-width", `${width}px`);
      dialog.style.setProperty("--phone-height", `${height}px`);
    };
    position();
    setClearError("");
    dialog.showModal();
    window.addEventListener("resize", position);
    dialog.addEventListener("close", () => window.removeEventListener("resize", position), { once: true });
  }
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

  const stopSpeech = useCallback(() => {
    const active = playback.current;
    playback.current = null;
    active?.request.abort();
    active?.audio?.pause();
    if (active?.url) URL.revokeObjectURL(active.url);
    window.speechSynthesis?.cancel();
    if (active) setSpeechProgress(1);
    setSpeechPreparing(false);
    setSpeaking(false);
  }, []);

  useEffect(() => () => {
    voiceOpen.current = false;
    recRef.current?.abort();
    stopSpeech();
  }, [stopSpeech]);

  useEffect(() => {
    const el = scrollRef.current;
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: reducedMotion ? "instant" : "smooth" });
  }, [messages.length, pending]);

  async function speak(text: string) {
    stopSpeech();
    setVoiceError(null);
    setSpeechProgress(null);
    setSpeechPreparing(true);
    setSpeaking(true);
    const current: NonNullable<typeof playback.current> = { request: new AbortController() };
    playback.current = current;
    const finish = () => { if (playback.current === current) stopSpeech(); };
    if (!voiceUri) {
      try {
        const wav = await api.speech(text.slice(0, 4000), current.request.signal);
        if (playback.current !== current) return;
        current.url = URL.createObjectURL(wav);
        current.audio = new Audio(current.url);
        current.audio.playbackRate = voiceRate;
        const syncSubtitles = () => {
          const audio = current.audio;
          if (playback.current !== current || !audio || !Number.isFinite(audio.duration) || audio.duration <= 0) return;
          setSpeechProgress(Math.min(1, audio.currentTime / audio.duration));
        };
        current.audio.onplaying = () => {
          if (playback.current !== current) return;
          syncSubtitles();
          setSpeechPreparing(false);
        };
        current.audio.ontimeupdate = syncSubtitles;
        current.audio.onended = finish;
        current.audio.onerror = finish;
        await current.audio.play();
        return;
      } catch {
        if (playback.current !== current) return;
        if (current.url) URL.revokeObjectURL(current.url);
        current.url = undefined;
      }
    }
    const engine = window.speechSynthesis;
    const available = localRussianVoices();
    const voice = available.find(item => item.voiceURI === voiceUri) ?? available.find(item => item.default) ?? available[0];
    if (!voice) {
      setVoiceError("Локальный русский голос недоступен. Ответ показан субтитрами.");
      finish();
      return;
    }
    engine.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.voice = voice;
    utterance.lang = voice.lang;
    utterance.rate = voiceRate;
    utterance.onstart = () => { if (playback.current === current) setSpeechPreparing(false); };
    utterance.onboundary = event => {
      if (playback.current === current && event.name === "word") {
        setSpeechProgress((event.charIndex + (event.charLength || 1)) / text.length);
      }
    };
    utterance.onend = finish;
    utterance.onerror = finish;
    engine.speak(utterance);
  }

  async function send(text: string, receipt?: File) {
    const message = text.trim();
    if (!message || sending.current || clearDialog.current?.open) return;
    sending.current = true;
    const userId = nextId.current++;
    setMessages((m) => [...m, { id: userId, role: "user", text: message }]);
    setInput("");
    setPending(true);
    setSpeechProgress(null);
    try {
      if (receipt && receipt.size > 2 * 1024 * 1024) throw new ApiError("INVALID_RECEIPT", "Выберите файл чека до 2 МБ.");
      const res = receipt ? await api.receipt(clientId, receipt, sessionId) : await api.chat(clientId, message, sessionId);
      setSessionId(res.session.session_id);
      setMessages((m) => [...m, { id: nextId.current++, role: "assistant", reply: res.reply }]);
      if (voiceOpen.current && speakReplies) void speak(res.reply.reply);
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
    stopSpeech();
    setSpeaking(false);
    setVoiceError(null);
    setListening(true);
    try { recRef.current = startVoiceInput(
      (text) => {
        setListening(false);
        if (voiceOpen.current) void send(text);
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
    stopSpeech();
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

  async function clearHistory() {
    if (clearing.current) return;
    clearing.current = true;
    setClearPending(true);
    setClearError("");
    try {
      if (sessionId) await api.clearChat(clientId, sessionId);
      setMessages([]);
      setSessionId(undefined);
      setInput("");
      clearDialog.current?.close();
    } catch (error) {
      setClearError(error instanceof ApiError ? error.message : "Не удалось очистить историю. Попробуйте ещё раз.");
    } finally {
      clearing.current = false;
      setClearPending(false);
    }
  }

  return (
    <div className={`chat ${voiceMode ? "voice-mode" : ""}`} onClick={event => {
      if (voiceMode && subtitle && lastReply && event.target instanceof Element &&
          !event.target.closest("button, input, label, dialog")) setRevealedReply(lastReply.id);
    }}>
      <div className="section-head chat-heading">
        <h1 className="page-title">{voiceMode ? "Голосовой диалог" : "ИИ-помощник"}</h1>
        {voiceMode && <button className="icon-btn" type="button" onClick={closeVoice} aria-label="Закрыть голосовой режим"><Icon name="close" /></button>}
        {lastReply?.role === "assistant" && lastReply.reply.mode === "local-llm" &&
          <span className="badge-sim">Локальная модель</span>}
        {!voiceMode && <button className="icon-btn clear-chat-button" type="button" disabled={pending || !messages.length}
          aria-label="Очистить историю чата" title="Очистить историю чата"
          onClick={openClearDialog}>
          <Icon name="trash" />
        </button>}
      </div>
      <dialog className="settings-dialog clear-chat-dialog" ref={clearDialog} aria-labelledby="clear-chat-title"
        onCancel={event => { if (clearing.current) event.preventDefault(); }}>
        <h2 id="clear-chat-title">Уверены ли Вы, что хотите очистить историю чата?</h2>
        {clearError && <p className="check check-error" role="alert">{clearError}</p>}
        <div className="draft-actions">
          <button type="button" className="btn btn-ghost" autoFocus disabled={clearPending}
            onClick={() => clearDialog.current?.close()}>Нет</button>
          <button type="button" className="btn btn-primary" disabled={clearPending}
            onClick={() => void clearHistory()}>Да</button>
        </div>
      </dialog>
      {voiceMode && <>
        <div className="voice-caption">
          <div className={`voice-light ${listening || speaking || pending ? "is-active" : ""}`} aria-hidden="true" />
          <div className="voice-subtitles">
            {subtitle && lastReply && !pending ? (
              <button type="button" className="voice-subtitle-reveal" aria-label="Показать ответ целиком"
                onClick={() => setRevealedReply(lastReply.id)}>
                <ProgressiveSubtitle key={lastReply.id} text={subtitle.reply} full={revealedReply === lastReply.id}
                  progress={speechProgress} preparing={speechPreparing} rate={voiceRate} />
              </button>
            ) : <span role="status">{pending ? "Готовлю ответ…" : listening ? "Слушаю…" : "Задайте вопрос голосом или текстом"}</span>}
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
            if (!e.target.checked) stopSpeech();
          }} /> Озвучивать ответы</label>
          {subtitle && <button className="chip voice-playback" type="button"
            onClick={() => speaking ? stopSpeech() : void speak(subtitle.reply)}>
            {speaking ? "Остановить ответ" : "Прослушать ответ"}
          </button>}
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

function ProgressiveSubtitle({ text, full, progress, preparing, rate }: {
  text: string; full: boolean; progress: number | null; preparing: boolean; rate: number;
}) {
  const [visible, setVisible] = useState(1);
  const caption = useRef<HTMLSpanElement>(null);
  const [reducedMotion] = useState(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  const words = text.match(/\S+\s*|^\s+/g) ?? [text];
  useEffect(() => {
    if (full || reducedMotion || preparing || progress !== null || visible >= words.length) return;
    const timer = window.setTimeout(() => setVisible(count => count + 1), 275 / rate);
    return () => window.clearTimeout(timer);
  }, [full, reducedMotion, preparing, progress, visible, words.length, rate]);
  const length = full || reducedMotion ? words.length : preparing ? 0
    : progress === null ? visible : Math.min(words.length, Math.max(1, Math.ceil(words.length * progress)));
  useEffect(() => {
    const scroll = caption.current?.closest(".voice-subtitles");
    if (scroll) scroll.scrollTop = full ? 0 : scroll.scrollHeight;
  }, [full, length]);
  return (
    <>
      <span className="voice-caption-announcement" role="status">{text}</span>
      <span aria-hidden="true" ref={caption}>
        {length === 0 && "…"}
        {words.slice(0, length).map((word, index) => (
          <span key={index} className={full || reducedMotion ? undefined : "voice-subtitle-word"}>{word}</span>
        ))}
      </span>
    </>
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
          </div>
        </li>
      ))}
      </ol>
    </details>
  );
}
