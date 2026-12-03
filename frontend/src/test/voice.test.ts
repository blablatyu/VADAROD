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

  it("starts standard browser recognition when on-device mode is missing", () => {
    const start = vi.fn();
    vi.stubGlobal("SpeechRecognition", class { start = start; });
    const handlers = { onFinal: vi.fn(), onError: vi.fn(), onEnd: vi.fn() };
    try {
      expect(startVoiceInput(handlers)).not.toBeNull();
      expect(start).toHaveBeenCalledTimes(1);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("prefers on-device recognition when the browser supports it", () => {
    const start = vi.fn();
    vi.stubGlobal("SpeechRecognition", class {
      private local = false;
      get processLocally() { return this.local; }
      set processLocally(value: boolean) { this.local = value; }
      start() { start(this.local); }
    });
    const handlers = { onFinal: vi.fn(), onError: vi.fn(), onEnd: vi.fn() };
    try {
      expect(startVoiceInput(handlers)).not.toBeNull();
      expect(start).toHaveBeenCalledWith(true);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("falls back to browser recognition when the Russian language pack is unavailable", async () => {
    const modes: boolean[] = [];
    vi.stubGlobal("SpeechRecognition", class {
      private local = false;
      get processLocally() { return this.local; }
      set processLocally(value: boolean) { this.local = value; }
      lang = "";
      continuous = false;
      interimResults = false;
      maxAlternatives = 1;
      onresult: ((event: unknown) => void) | null = null;
      onerror: ((event: { error: string }) => void) | null = null;
      onnomatch: (() => void) | null = null;
      onspeechend: (() => void) | null = null;
      onstart: (() => void) | null = null;
      onend: (() => void) | null = null;
      start() {
        modes.push(this.local);
        if (this.local) queueMicrotask(() => this.onerror?.({ error: "language-not-supported" }));
        else queueMicrotask(() => this.onstart?.());
      }
      stop() { this.onend?.(); }
      abort() { this.onend?.(); }
    });
    const handlers = { onFinal: vi.fn(), onError: vi.fn(), onEnd: vi.fn() };
    try {
      expect(startVoiceInput(handlers)).not.toBeNull();
      await new Promise(resolve => setTimeout(resolve, 10));
      expect(modes).toEqual([true, false]);
      expect(handlers.onError).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("starts network recognition directly when the Russian pack is not installed", async () => {
    const modes: boolean[] = [];
    vi.stubGlobal("SpeechRecognition", class {
      static available = vi.fn().mockResolvedValue("downloadable");
      processLocally = false;
      start() { modes.push(this.processLocally); }
      stop() { /* not used */ }
      abort() { /* not used */ }
    });
    const handlers = { onFinal: vi.fn(), onError: vi.fn(), onEnd: vi.fn() };
    try {
      expect(startVoiceInput(handlers)).not.toBeNull();
      await new Promise(resolve => setTimeout(resolve, 10));
      expect(modes).toEqual([false]);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("uses on-device recognition when Chrome reports the pack as installed", async () => {
    const modes: boolean[] = [];
    vi.stubGlobal("SpeechRecognition", class {
      static available = vi.fn().mockResolvedValue("available");
      processLocally = false;
      start() { modes.push(this.processLocally); }
      stop() { /* not used */ }
      abort() { /* not used */ }
    });
    const handlers = { onFinal: vi.fn(), onError: vi.fn(), onEnd: vi.fn() };
    try {
      startVoiceInput(handlers);
      await new Promise(resolve => setTimeout(resolve, 10));
      expect(modes).toEqual([true]);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("restarts in network mode when on-device service is not allowed", async () => {
    const modes: boolean[] = [];
    vi.stubGlobal("SpeechRecognition", class {
      private local = false;
      get processLocally() { return this.local; }
      set processLocally(value: boolean) { this.local = value; }
      onerror: ((event: { error: string }) => void) | null = null;
      onstart: (() => void) | null = null;
      onend: (() => void) | null = null;
      start() {
        modes.push(this.local);
        if (this.local) queueMicrotask(() => this.onerror?.({ error: "service-not-allowed" }));
        else queueMicrotask(() => this.onstart?.());
      }
      stop() { this.onend?.(); }
      abort() { this.onend?.(); }
    });
    const handlers = { onFinal: vi.fn(), onError: vi.fn(), onEnd: vi.fn() };
    try {
      startVoiceInput(handlers);
      await new Promise(resolve => setTimeout(resolve, 10));
      expect(modes).toEqual([true, false]);
      expect(handlers.onError).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("asks to repeat when recognition ends without a result", () => {
    const instances: Array<{ onend: (() => void) | null }> = [];
    vi.stubGlobal("SpeechRecognition", class {
      processLocally = true;
      onend: (() => void) | null = null;
      start() { instances.push(this); }
      stop() { /* not used */ }
      abort() { /* not used */ }
    });
    const handlers = { onFinal: vi.fn(), onError: vi.fn(), onEnd: vi.fn() };
    try {
      startVoiceInput(handlers);
      instances[0].onend?.();
      expect(handlers.onEnd).toHaveBeenCalledTimes(1);
      expect(handlers.onError).toHaveBeenCalledWith(expect.stringContaining("Не разобрал"));
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("does not blame recognition when the user stops it manually", () => {
    const instances: Array<{ onend: (() => void) | null; stop: () => void }> = [];
    vi.stubGlobal("SpeechRecognition", class {
      processLocally = true;
      onend: (() => void) | null = null;
      start() { instances.push(this); }
      stop() { this.onend?.(); }
      abort() { /* not used */ }
    });
    const handlers = { onFinal: vi.fn(), onError: vi.fn(), onEnd: vi.fn() };
    try {
      const session = startVoiceInput(handlers);
      session?.stop();
      expect(handlers.onError).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("retries through the network when local recognition never starts", () => {
    vi.useFakeTimers();
    const modes: boolean[] = [];
    vi.stubGlobal("SpeechRecognition", class {
      private local = false;
      get processLocally() { return this.local; }
      set processLocally(value: boolean) { this.local = value; }
      start() { modes.push(this.local); }
      stop() { /* not used */ }
      abort() { /* not used */ }
    });
    const handlers = { onFinal: vi.fn(), onError: vi.fn(), onEnd: vi.fn() };
    try {
      startVoiceInput(handlers);
      expect(modes).toEqual([true]);
      vi.advanceTimersByTime(3000);
      expect(modes).toEqual([true, false]);
    } finally {
      vi.unstubAllGlobals();
      vi.useRealTimers();
    }
  });
});
