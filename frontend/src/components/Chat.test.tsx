import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ChatReply } from "../types";
import { Chat } from "./Chat";

const RAW_TEXT = "На счетах: Основной счёт — 24 950,00 BYN.";

function assistantReply(overrides: Partial<ChatReply> = {}): ChatReply {
  return {
    reply: RAW_TEXT,
    steps: [],
    draft: null,
    clarification: false,
    error: null,
    suggestions: [],
    mode: "demo-rules",
    llm_configured: false,
    ...overrides,
  };
}

const props = {
  clientId: 20,
  voiceUri: "",
  voiceRate: 1,
  serverVoiceAvailable: false,
  onPaymentChanged: () => {},
};

beforeEach(() => {
  localStorage.clear();
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
  HTMLElement.prototype.scrollTo = vi.fn();
});

describe("Chat structured replies", () => {
  it("shows rich balance cards instead of the raw text line", () => {
    localStorage.setItem("demo-assistant-dialogue-20", JSON.stringify({
      messages: [{
        id: 1,
        role: "assistant",
        reply: assistantReply({
          insights: [{
            kind: "balances",
            accounts: [{
              iban: "BY02BPSB30121962750139330010", display_name: "Основной счёт",
              balance: "24950.00", currency: "BYN", is_primary: true,
            }],
            total: "24950.00",
            currency: "BYN",
            known_count: 1,
            unknown_count: 0,
          }],
        }),
      }],
    }));

    render(<Chat {...props} />);

    expect(screen.getByLabelText("Остатки по счетам")).toBeInTheDocument();
    expect(screen.getAllByText(/24\s950,00/)).toHaveLength(2);
    expect(screen.queryByText(RAW_TEXT)).not.toBeInTheDocument();
  });

  it("keeps the plain text bubble when a reply has no structured data", () => {
    localStorage.setItem("demo-assistant-dialogue-20", JSON.stringify({
      messages: [{ id: 1, role: "assistant", reply: assistantReply() }],
    }));

    render(<Chat {...props} />);

    expect(screen.getByText(RAW_TEXT)).toBeInTheDocument();
    expect(screen.queryByLabelText("Остатки по счетам")).not.toBeInTheDocument();
  });

  it("prefers the live narration over the template", () => {
    const narration = "Подготовил черновик на 42,00 BYN для ООО Альфа.";
    localStorage.setItem("demo-assistant-dialogue-20", JSON.stringify({
      messages: [{
        id: 1,
        role: "assistant",
        reply: assistantReply({ reply_narration: narration }),
      }],
    }));

    render(<Chat {...props} />);

    expect(screen.getByText(narration)).toBeInTheDocument();
    expect(screen.queryByText(RAW_TEXT)).not.toBeInTheDocument();
  });

  it("shows narration together with insight cards", () => {
    const narration = "На счетах в сумме 24 950,00 BYN.";
    localStorage.setItem("demo-assistant-dialogue-20", JSON.stringify({
      messages: [{
        id: 1,
        role: "assistant",
        reply: assistantReply({
          reply_narration: narration,
          insights: [{
            kind: "balances",
            accounts: [{
              iban: "BY02BPSB30121962750139330010", display_name: "Основной счёт",
              balance: "24950.00", currency: "BYN", is_primary: true,
            }],
            total: "24950.00",
            currency: "BYN",
            known_count: 1,
            unknown_count: 0,
          }],
        }),
      }],
    }));

    render(<Chat {...props} />);

    expect(screen.getByText(narration)).toBeInTheDocument();
    expect(screen.getByLabelText("Остатки по счетам")).toBeInTheDocument();
  });

  it("shows the original template under the details toggle", () => {
    const narration = "Подготовил черновик на 42,00 BYN для ООО Альфа.";
    localStorage.setItem("demo-assistant-dialogue-20", JSON.stringify({
      messages: [{
        id: 1,
        role: "assistant",
        reply: assistantReply({ reply_narration: narration, reply_details: RAW_TEXT }),
      }],
    }));

    render(<Chat {...props} />);

    expect(screen.getByText(narration)).toBeInTheDocument();
    expect(screen.getByText("Подробности")).toBeInTheDocument();
    expect(screen.getByText(RAW_TEXT)).toBeInTheDocument();
  });
});
