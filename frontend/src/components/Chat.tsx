import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { startVoiceInput, getRecognitionCtor } from "../voice";
import type { ChatReply, Payment, Step } from "../types";
import { DraftCard } from "./DraftCard";

type Message =
  | { id: number; role: "user"; text: string }
  | { id: number; role: "assistant"; reply: ChatReply };

type Props = {
  clientId: number;
  onPaymentChanged: () => void;
};

const WELCOME =
  "Здравствуйте! Я AI-помощник. Могу показать остатки, найти контрагента, подготовить платёж (черновик) и объяснить результат. Ничего не отправляю в банк без вашего подтверждения.";

export function Chat({ clientId, onPaymentChanged }: Props) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [sessionId, setSessionId] = useState<string | undefined>(undefined);
  const [input, setInput] = useState("");
  const [pending, setPending] = useState(false);
  const [listening, setListening] = useState(false);
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const nextId = useRef(1);
  const scrollRef = useRef<HTMLDivElement>(null);
  const recRef = useRef<ReturnType<typeof startVoiceInput>>(null);
  const voiceSupported = getRecognitionCtor() !== null;

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages.length, pending]);

  async function send(text: string) {
    const message = text.trim();
    if (!message || pending) return;
    const userId = nextId.current++;
    setMessages((m) => [...m, { id: userId, role: "user", text: message }]);
    setInput("");
    setPending(true);
    try {
      const res = await api.chat(clientId, message, sessionId);
      setSessionId(res.session.session_id);
      setMessages((m) => [...m, { id: nextId.current++, role: "assistant", reply: res.reply }]);
      if (res.reply.draft) onPaymentChanged();
    } catch (err) {
      const text = err instanceof ApiError ? err.message : "Не удалось получить ответ сервера.";
      setMessages((m) => [
        ...m,
        {
          id: nextId.current++,
          role: "assistant",
          reply: {
            reply: `Ошибка: ${text} Платёж не создан и не выполнен.`,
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
      setPending(false);
    }
  }

  function toggleVoice() {
    if (listening) {
      recRef.current?.stop();
      return;
    }
    setVoiceError(null);
    setListening(true);
    recRef.current = startVoiceInput(
      (text) => {
        setListening(false);
        void send(text);
      },
      (msg) => {
        setListening(false);
        setVoiceError(msg);
      },
      () => setListening(false),
    );
    if (!recRef.current) setListening(false);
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
    <div className="chat">
      <div className="chat-scroll" ref={scrollRef}>
        <div className="bubble bubble-assistant">{WELCOME}</div>
      {messages.map((m) =>
        m.role === "user" ? (
          <div key={m.id} className="bubble bubble-user">
            {m.text}
          </div>
        ) : (
          <div key={m.id} className="assistant-block">
            <div className="bubble bubble-assistant">{m.reply.reply}</div>
            {m.reply.steps.length > 0 && <StepTimeline steps={m.reply.steps} />}
            {m.reply.draft && (
              <DraftCard clientId={clientId} draft={m.reply.draft} onUpdate={updateDraft} />
            )}
            {m.reply.suggestions.length > 0 && (
              <div className="chips">
                {m.reply.suggestions.map((s) => (
                  <button key={s} type="button" className="chip" onClick={() => void send(s)}>
                    {s}
                  </button>
                ))}
              </div>
            )}
          </div>
        ),
      )}
      {pending && <div className="bubble bubble-assistant typing">Агент выполняет шаги…</div>}
      </div>

      <form
        className="composer"
        onSubmit={(e) => {
          e.preventDefault();
          void send(input);
        }}
      >
        <button
          type="button"
          className={`icon-btn ${listening ? "is-listening" : ""}`}
          onClick={toggleVoice}
          disabled={!voiceSupported && !listening}
          aria-label={listening ? "Остановить запись" : "Голосовой ввод"}
          title={voiceSupported ? "Голосовой ввод" : "Голос недоступен в этом браузере"}
        >
          🎤
        </button>
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Например: Подготовь платёж ООО Альфа на 450 BYN за канцтовары"
          aria-label="Запрос агенту"
          maxLength={1000}
        />
        <button type="submit" className="btn btn-primary" disabled={pending || !input.trim()}>
          Отправить
        </button>
      </form>
      {voiceError && <p className="hint check-warn">! {voiceError}</p>}
    </div>
  );
}

function StepTimeline({ steps }: { steps: Step[] }) {
  return (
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
  );
}
