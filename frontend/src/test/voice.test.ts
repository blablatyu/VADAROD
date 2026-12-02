import { describe, expect, it, vi } from "vitest";
import {
  cleanVoiceText,
  getRecognitionCtor,
  isMaleRussianVoice,
  pickRussianVoice,
  sortRussianVoices,
  startVoiceInput,
  voiceErrorMessage,
} from "../voice";

const voice = (name: string, voiceURI = name, isDefault = false) => ({
  name, voiceURI, default: isDefault, localService: true, lang: "ru-RU",
});

describe("voice input helpers", () => {
  it("cleans fillers that speech recognition adds", () => {
    expect(cleanVoiceText("  ну, пожалуйста, переведи   альфа  ")).toBe("переведи альфа");
    expect(cleanVoiceText("сколько денег на счетах, пожалуйста")).toBe("сколько денег на счетах");
  });

  it("prefers a female Russian voice", () => {
    const voices = [voice("Microsoft Irina"), voice("Microsoft Dmitry"), voice("Google русский")];
    expect(isMaleRussianVoice("Microsoft Dmitry")).toBe(true);
    expect(isMaleRussianVoice("Microsoft Irina")).toBe(false);
    expect(sortRussianVoices(voices).map(item => item.name)).toEqual([
      "Microsoft Irina", "Google русский", "Microsoft Dmitry",
    ]);
    expect(pickRussianVoice(voices, "")?.name).toBe("Microsoft Irina");
    expect(pickRussianVoice(voices, "", "male")?.name).toBe("Microsoft Dmitry");
    expect(pickRussianVoice(voices, "Microsoft Dmitry")?.name).toBe("Microsoft Dmitry");
  });

  it("explains recognition errors in plain Russian", () => {
    expect(voiceErrorMessage("not-allowed")).toContain("микрофон");
    expect(voiceErrorMessage("no-speech")).toContain("Не услышал");
    expect(voiceErrorMessage("aborted")).toBe("");
    expect(voiceErrorMessage("weird")).toContain("weird");
  });

  it("reports unsupported recognition instead of throwing", () => {
    expect(getRecognitionCtor()).toBeNull();
    const messages: string[] = [];
    const started = startVoiceInput({
      onFinal: () => undefined,
      onError: message => messages.push(message),
      onEnd: () => undefined,
    });
    expect(started).toBeNull();
    expect(messages.join(" ")).toContain("недоступен");
  });

  it("only starts on-device recognition", () => {
    const start = vi.fn();
    vi.stubGlobal("SpeechRecognition", class { start = start; });
    const handlers = { onFinal: vi.fn(), onError: vi.fn(), onEnd: vi.fn() };
    try {
      expect(startVoiceInput(handlers)).toBeNull();
      expect(start).not.toHaveBeenCalled();

      vi.stubGlobal("SpeechRecognition", class {
        private local = false;
        get processLocally() { return this.local; }
        set processLocally(value: boolean) { this.local = value; }
        start() { start(this.local); }
      });
      expect(startVoiceInput(handlers)).not.toBeNull();
      expect(start).toHaveBeenCalledWith(true);
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
