import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { startVoiceInput, getRecognitionCtor, isMaleRussianVoice, localRussianVoices, pickRussianVoice } from "../voice";
import type { AssistantPermissions, ChatReply, ContactDeleteProposal, ContactFields, Payment, Step } from "../types";
import { DraftCard } from "./DraftCard";
import { ContactForm } from "./Contacts";
import { ChatInsights } from "./ChatInsights";
import { Icon } from "./Icon";

type Message =
  | { id: number; role: "user"; text: string }
  | { id: number; role: "assistant"; reply: ChatReply };

type Props = {
  clientId: number;
  prompt?: { text: string };
  voiceUri: string;
  voiceRate: number;
  serverVoiceAvailable: boolean;
  permissions?: AssistantPermissions;
  showSteps?: boolean;
  onPaymentChanged: () => void;
  onBack?: () => void;
};

function spokenText(reply: ChatReply): string {
  return reply.reply_narration || reply.reply;
}

const STARTERS = [
  "Что ты умеешь?",
  "Как перевести деньги?",
  "Кому я могу отправить деньги?",
  "Список моих контактов",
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

export function Chat({ clientId, prompt, voiceUri, voiceRate, serverVoiceAvailable, permissions, showSteps = true, onPaymentChanged, onBack }: Props) {
  const storageKey = `demo-assistant-dialogue-${clientId}`;
  const [saved] = useState(() => loadDialogue(storageKey));
  const [messages, setMessages] = useState<Message[]>(saved.messages);
  const [sessionId, setSessionId] = useState(saved.sessionId);
  const [input, setInput] = useState("");
  const [pending, setPending] = useState(false);
  const [listening, setListening] = useState(false);
  const [voiceMode, setVoiceMode] = useState(false);
  const [speakReplies, setSpeakReplies] = useState(true);
  const [handsFree, setHandsFree] = useState(() => localStorage.getItem("demo-assistant-hands-free") !== "0");
  const [voiceStart, setVoiceStart] = useState(0);
  const [speaking, setSpeaking] = useState(false);
  const [speechProgress, setSpeechProgress] = useState<number | null>(null);
  const [speechPreparing, setSpeechPreparing] = useState(false);
  const [revealedReply, setRevealedReply] = useState<number>();
  const [interim, setInterim] = useState("");
  const [lastVoiceText, setLastVoiceText] = useState("");
  const playback = useRef<{ request: AbortController; audio?: HTMLAudioElement; url?: string } | null>(null);
  const voiceOpen = useRef(false);
  const listeningRef = useRef(false);
  const speakingRef = useRef(false);
  const serverDown = useRef(!serverVoiceAvailable);
  const handsFreeRef = useRef(handsFree);
  const resumeTimer = useRef<number | null>(null);
  const startListeningRef = useRef<() => void>(() => undefined);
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

  useEffect(() => {
    handsFreeRef.current = handsFree;
    localStorage.setItem("demo-assistant-hands-free", handsFree ? "1" : "0");
  }, [handsFree]);

  useEffect(() => {
    if (serverVoiceAvailable) serverDown.current = false;
  }, [serverVoiceAvailable]);

  useEffect(() => { listeningRef.current = listening; }, [listening]);
  useEffect(() => { speakingRef.current = speaking; }, [speaking]);

  const clearResume = useCallback(() => {
    if (resumeTimer.current !== null) {
      window.clearTimeout(resumeTimer.current);
      resumeTimer.current = null;
    }
  }, []);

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
    clearResume();
    recRef.current?.abort();
    stopSpeech();
  }, [clearResume, stopSpeech]);

  useEffect(() => {
    const el = scrollRef.current;
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: reducedMotion ? "instant" : "smooth" });
  }, [messages.length, pending]);

  function scheduleResume() {
    clearResume();
    if (!voiceOpen.current || !handsFreeRef.current) return;
    resumeTimer.current = window.setTimeout(() => {
      resumeTimer.current = null;
      if (!voiceOpen.current || !handsFreeRef.current) return;
      if (sending.current || listeningRef.current || speakingRef.current) return;
      startListeningRef.current();
    }, 500);
  }

  async function speak(text: string, resumeAfter = false) {
    stopSpeech();
    clearResume();
    setVoiceError(null);
    setSpeechProgress(null);
    setSpeechPreparing(true);
    setSpeaking(true);
    const current: NonNullable<typeof playback.current> = { request: new AbortController() };
    playback.current = current;
    const finish = () => {
      if (playback.current !== current) return;
      stopSpeech();
      if (resumeAfter) scheduleResume();
    };
    const serverSpeaker = voiceUri.startsWith("server:") ? voiceUri.slice("server:".length) : undefined;
    if (serverSpeaker || (!voiceUri && !serverDown.current)) {
      try {
        const wav = await api.speech(text.slice(0, 4000), current.request.signal, serverSpeaker);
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
        serverDown.current = true;
        if (current.url) URL.revokeObjectURL(current.url);
        current.url = undefined;
      }
    }
    const engine = window.speechSynthesis;
    const available = localRussianVoices();
    const voice = pickRussianVoice(available, voiceUri, isMaleRussianVoice(serverSpeaker ?? "") ? "male" : "female");
    if (!voice) {
      setVoiceError("Локальный русский голос недоступен. Ответ показан субтитрами.");
      if (playback.current === current) stopSpeech();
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

  async function saveContact(fields: ContactFields) {
    if (sending.current) throw new Error("Дождитесь ответа помощника.");
    if (!sessionId) throw new Error("Откройте карточку заново командой «Добавить контакт».");
    sending.current = true;
    setPending(true);
    try {
      const { reply } = await api.saveChatContact(clientId, sessionId, fields, permissions);
      setMessages(items => [...items, { id: nextId.current++, role: "assistant", reply }]);
    } finally {
      sending.current = false;
      setPending(false);
    }
  }

  async function deleteContact(proposal: ContactDeleteProposal) {
    if (sending.current) throw new Error("Дождитесь ответа помощника.");
    if (!sessionId) throw new Error("Сессия чата не найдена. Откройте чат заново.");
    sending.current = true;
    setPending(true);
    try {
      const { reply } = await api.deleteChatContact(clientId, sessionId, proposal.id, permissions);
      setMessages(items => [...items, { id: nextId.current++, role: "assistant", reply }]);
    } finally {
      sending.current = false;
      setPending(false);
    }
  }

  async function send(text: string, receipt?: File) {
    const message = text.trim();
    if (!message || sending.current || clearDialog.current?.open) return;
    sending.current = true;
    let replyText: string | null = null;
    const userId = nextId.current++;
    setMessages((m) => [...m, { id: userId, role: "user", text: message }]);
    setInput("");
    if (voiceOpen.current) setLastVoiceText(message);
    setPending(true);
    setSpeechProgress(null);
    try {
      if (receipt && receipt.size > 2 * 1024 * 1024) throw new ApiError("INVALID_RECEIPT", "Выберите файл чека до 2 МБ.");
      const res = receipt ? await api.receipt(clientId, receipt, sessionId) : await api.chat(clientId, message, sessionId, permissions);
      setSessionId(res.session.session_id);
      const cancelled = res.reply.draft?.status === "CANCELLED" ? res.reply.draft : null;
      if (cancelled) updateDraft(cancelled);
      setMessages((m) => [...m, { id: nextId.current++, role: "assistant", reply: cancelled ? { ...res.reply, draft: null } : res.reply }]);
      replyText = spokenText(res.reply);
      if (res.reply.draft && !cancelled) onPaymentChanged();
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
    if (voiceOpen.current) {
      if (replyText && speakReplies) void speak(replyText, true);
      else scheduleResume();
    }
  }

  function startListening() {
    if (listeningRef.current || sending.current || !voiceOpen.current) return;
    clearResume();
    stopSpeech();
    setInterim("");
    setVoiceError(null);
    listeningRef.current = true;
    setListening(true);
    const rec = startVoiceInput({
      onStart: () => setListening(true),
      onInterim: (text) => setInterim(text),
      onFinal: (text) => {
        listeningRef.current = false;
        setListening(false);
        setInterim("");
        if (voiceOpen.current) void send(text);
      },
      onError: (message) => {
        listeningRef.current = false;
        setListening(false);
        setInterim("");
        if (message) setVoiceError(message);
      },
      onEnd: () => {
        listeningRef.current = false;
        setListening(false);
        setInterim("");
      },
    });
    recRef.current = rec;
    if (!rec) {
      listeningRef.current = false;
      setListening(false);
    }
  }

  useEffect(() => { startListeningRef.current = startListening; });

  function toggleVoice() {
    if (listening) {
      recRef.current?.stop();
      return;
    }
    setLastVoiceText("");
    setVoiceError(null);
    startListening();
  }

  function closeVoice() {
    voiceOpen.current = false;
    setVoiceMode(false);
    setVoiceError(null);
    setListening(false);
    setInterim("");
    setLastVoiceText("");
    listeningRef.current = false;
    recRef.current?.abort();
    clearResume();
    stopSpeech();
  }

  function updateDraft(payment: Payment) {
    setMessages((list) =>
      list.map((m) =>
        m.role === "assistant" && m.reply.draft?.id === payment.id
          ? { ...m, reply: { ...m.reply, draft: { ...payment, checks: payment.checks ?? m.reply.draft.checks } } }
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
        <div className="chat-heading-main">
          {!voiceMode && onBack && (
            <button className="icon-btn chat-back" type="button" onClick={onBack} aria-label="Назад">
              <Icon name="back" />
            </button>
          )}
          <h1 className="page-title">{voiceMode ? "Голосовой диалог" : "ИИ-помощник"}</h1>
        </div>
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
          <div className="voice-subtitles" tabIndex={0}>
            {pending
              ? (lastVoiceText ? `Вы: ${lastVoiceText}` : "Готовлю ответ…")
              : listening
                ? (interim ? `Слышу: ${interim}` : "Слушаю…")
                : subtitle && lastReply
                  ? (
                    <button type="button" className="voice-subtitle-reveal" aria-label="Показать ответ целиком"
                      onClick={() => setRevealedReply(lastReply.id)}>
                      <ProgressiveSubtitle key={lastReply.id} text={spokenText(subtitle)} full={revealedReply === lastReply.id}
                        progress={speechProgress} preparing={speechPreparing} rate={voiceRate} />
                    </button>
                  )
                  : speaking ? "Озвучиваю ответ" : "Задайте вопрос голосом или текстом"}
          </div>
          {subtitle?.draft && <button className="chip" type="button" onClick={closeVoice}>Открыть черновик в чате</button>}
        </div>
        <section className="voice-panel" aria-label="Управление голосом">
          <button type="button" className={`voice-orb ${listening ? "is-listening" : ""}`} onClick={toggleVoice}
            disabled={pending || !voiceSupported} aria-label={listening ? "Остановить запись" : "Начать запись"}>
            <Icon name="microphone" />
          </button>
          <span className="voice-hint">{speaking ? "Озвучиваю ответ" : listening ? "Идёт запись" : voiceSupported ? "Нажмите, чтобы говорить" : "Распознавание голоса недоступно"}</span>
          <div className="voice-options">
            <button type="button" role="switch" aria-checked={speakReplies} className="voice-option"
              onClick={() => {
                const next = !speakReplies;
                setSpeakReplies(next);
                if (!next) stopSpeech();
              }}>
              <span className="voice-option-icon"><Icon name="volume" /></span>
              <span className="voice-option-text">
                <strong>Озвучивать ответы</strong>
                <small>Голосом, с субтитрами</small>
              </span>
              <span className="voice-option-switch" aria-hidden="true" />
            </button>
            <button type="button" role="switch" aria-checked={handsFree} className="voice-option"
              onClick={() => setHandsFree(!handsFree)}>
              <span className="voice-option-icon"><Icon name="repeat" /></span>
              <span className="voice-option-text">
                <strong>Слушать после ответа</strong>
                <small>Микрофон включается сам</small>
              </span>
              <span className="voice-option-switch" aria-hidden="true" />
            </button>
          </div>
          {subtitle && (
            <button className="btn btn-ghost voice-playback" type="button"
              onClick={() => speaking ? stopSpeech() : void speak(spokenText(subtitle))}>
              <Icon name={speaking ? "stop" : "volume"} />
              {speaking ? "Остановить озвучивание" : "Озвучить ответ"}
            </button>
          )}
        </section>
      </>}
      <div className="chat-scroll" hidden={voiceMode} ref={scrollRef} role="log" aria-label="Диалог с помощником">
        {!messages.length && (
          <div className="chat-welcome">
            <span className="welcome-icon"><Icon name="sparkle" /></span>
            <h2>Чем помочь?</h2>
            <p>Спросите про счета, операции или переводы.</p>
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
            {m.reply.insights?.length ? (
              <>
                {m.reply.reply_narration && <div className="bubble bubble-assistant">{m.reply.reply_narration}</div>}
                <ChatInsights insights={m.reply.insights} />
              </>
            ) : (
              <div className="bubble bubble-assistant">{spokenText(m.reply)}</div>
            )}
            {m.reply.reply_details && (
              <details className="reply-details">
                <summary>Подробности</summary>
                <div className="bubble bubble-assistant">{m.reply.reply_details}</div>
              </details>
            )}
            {m.reply.mode === "llm-fallback" && <p className="hint">Модель не ответила — ответ собран по демо-правилам. На платежи это не влияет.</p>}
            {m.reply.steps.length > 0 && showSteps && <StepTimeline steps={m.reply.steps} />}
            {m.reply.draft && (
              <DraftCard clientId={clientId} draft={m.reply.draft} onUpdate={updateDraft} />
            )}
            {m.id === lastReply?.id && m.reply.contact_form && (
              <ContactForm name={m.reply.contact_form.name} onSave={saveContact} />
            )}
            {m.id === lastReply?.id && m.reply.contact_delete && (
              <ContactDeleteCard
                proposal={m.reply.contact_delete}
                disabled={permissions?.contacts_delete === false}
                onDelete={deleteContact}
              />
            )}
            {m.id === lastReply?.id && m.reply.suggestions.includes("Сохранить контакт") && (
              <div className="chips">
                <button className="btn btn-primary" type="button" onClick={() => void send("Сохранить контакт")}>Сохранить контакт</button>
                <button className="btn btn-ghost" type="button" onClick={() => void send("Отменить добавление контакта")}>Отмена</button>
              </div>
            )}
            {m.id === lastReply?.id && m.reply.suggestions.includes("Сохранить напоминание") && (
              <div className="chips">
                <button type="button" className="btn btn-primary" disabled={pending} onClick={() => void send("Сохранить напоминание")}>
                  Сохранить напоминание
                </button>
                <button type="button" className="btn btn-ghost" disabled={pending} onClick={() => void send("Отменить настройку напоминания")}>
                  Отмена
                </button>
              </div>
            )}
            {m.id === lastReply?.id && m.reply.suggestions.length > 0 && !m.reply.suggestions.includes("Сохранить напоминание") && (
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
      {voiceError && (
        <p className="voice-error" role="alert">
          <span aria-hidden="true">!</span>
          {voiceError}
        </p>
      )}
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

function ContactDeleteCard({ proposal, disabled, onDelete }: {
  proposal: ContactDeleteProposal;
  disabled: boolean;
  onDelete: (proposal: ContactDeleteProposal) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return (
    <section className="card contact-delete" aria-label="Удаление контакта">
      <strong>Удалить «{proposal.name}»?</strong>
      <p className="hint">{proposal.notice}</p>
      {disabled && <p className="check check-warn">Удаление контактов отключено в настройках ИИ.</p>}
      {error && <p className="check check-error" role="alert">✕ {error}</p>}
      <button type="button" className="btn btn-danger" disabled={busy || disabled}
        onClick={async () => {
          setBusy(true);
          setError("");
          try {
            await onDelete(proposal);
          } catch (err) {
            setError(err instanceof ApiError ? err.message : "Не удалось удалить контакт.");
          } finally {
            setBusy(false);
          }
        }}>
        {busy ? "Удаляю…" : proposal.confirm_label}
      </button>
    </section>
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
