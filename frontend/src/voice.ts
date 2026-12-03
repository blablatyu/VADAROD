type RecognitionAlternative = { transcript: string; confidence: number };
type RecognitionResult = { isFinal: boolean; length: number; 0: RecognitionAlternative };
type RecognitionResults = { length: number; [index: number]: RecognitionResult };
type RecognitionEvent = { resultIndex: number; results: RecognitionResults };

type RecognitionLike = {
  lang: string;
  processLocally?: boolean;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((event: RecognitionEvent) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onnomatch: (() => void) | null;
  onspeechend: (() => void) | null;
  onstart: (() => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
};

type RecognitionCtor = new () => RecognitionLike;

type RecognitionCtorWithAvailability = RecognitionCtor & {
  available?: (options: { langs: string[]; processLocally?: boolean }) => Promise<string>;
};

export type VoiceInputHandlers = {
  onStart?: () => void;
  onInterim?: (text: string) => void;
  onFinal: (text: string) => void;
  onError: (message: string) => void;
  onEnd: () => void;
};

export type VoiceInputSession = {
  stop: () => void;
  abort: () => void;
};

const MALE_VOICE = /dmitr|dmitry|pavel|aleksandr|alexandr|artem|artём|artemiy|maxim|maksim|yuri|yuriy|ruslan|aidar|eugene|evgen|mikhail|ivan|oleg|andrey|sergey|nikolay|george|german/i;
const FEMALE_VOICE = /irina|elena|anna|maria|mariya|kseniya|xenia|baya|tatyana|olga|svetlana|katya|alena|daria|darya|julia|yulia|natasha|vera|milena|alisa/i;

export function localRussianVoices() {
  return window.speechSynthesis?.getVoices().filter(voice => voice.localService && voice.lang.toLowerCase().startsWith("ru")) ?? [];
}

export function isMaleRussianVoice(name: string) {
  return MALE_VOICE.test(name) && !FEMALE_VOICE.test(name);
}

/** Женские голоса выше мужских: помощник по умолчанию говорит женским голосом. */
export function sortRussianVoices<T extends { name: string }>(voices: T[]): T[] {
  return [...voices].sort((left, right) => {
    const score = (name: string) => (FEMALE_VOICE.test(name) ? 0 : isMaleRussianVoice(name) ? 2 : 1);
    return score(left.name) - score(right.name) || left.name.localeCompare(right.name, "ru");
  });
}

export function pickRussianVoice<T extends { name: string; voiceURI: string; default: boolean }>(
  voices: T[],
  voiceUri: string,
  gender: "male" | "female" = "female",
): T | undefined {
  const exact = voices.find(voice => voice.voiceURI === voiceUri);
  if (exact) return exact;
  const preferred = gender === "male"
    ? voices.find(voice => isMaleRussianVoice(voice.name))
    : voices.find(voice => FEMALE_VOICE.test(voice.name));
  return preferred
    ?? voices.find(voice => voice.default)
    ?? voices[0];
}

export function getRecognitionCtor(): RecognitionCtor | null {
  const w = window as unknown as {
    SpeechRecognition?: RecognitionCtor;
    webkitSpeechRecognition?: RecognitionCtor;
  };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

/** Локальное распознавание есть только в Chromium и требует языковой пакет. */
export function supportsLocalRecognition() {
  const ctor = getRecognitionCtor();
  return Boolean(ctor && "processLocally" in ctor.prototype);
}

/** Убирает слова-заполнители, которые распознавание добавляет в начало фразы. */
export function cleanVoiceText(raw: string) {
  let text = raw.replace(/\s+/g, " ").trim();
  text = text.replace(/^(?:(?:ну|э+|слушай(?:те)?|извини(?:те)?|пожалуйста|так|вот|короче)[\s,]+)+/i, "");
  text = text.replace(/[\s,]+пожалуйста[\s.!?]*$/i, "");
  return text.replace(/^[\s,]+|[\s,]+$/g, "");
}

export function voiceErrorMessage(code: string) {
  switch (code) {
    case "not-allowed":
    case "service-not-allowed":
      return "Браузер не получил доступ к микрофону. Разрешите его в настройках сайта.";
    case "audio-capture":
      return "Микрофон не найден. Подключите его и попробуйте снова.";
    case "no-speech":
      return "Не услышал голос. Нажмите на микрофон и повторите.";
    case "language-not-supported":
      return "Браузер не поддерживает распознавание русской речи. Введите запрос текстом или откройте сайт в Chrome.";
    case "network":
      return "Сервис распознавания речи недоступен. Проверьте интернет или введите запрос текстом.";
    case "aborted":
      return "";
    default:
      return `Не удалось распознать голос (${code}). Повторите или введите текст.`;
  }
}

export function startVoiceInput(handlers: VoiceInputHandlers): VoiceInputSession | null {
  const Ctor = getRecognitionCtor();
  if (!Ctor) {
    handlers.onError("Голосовой ввод недоступен в этом браузере. Введите запрос текстом.");
    return null;
  }
  const Recognition = Ctor;
  let current: RecognitionLike | null = null;
  let session = 0;
  let closed = false;
  let stopped = false;

  function launch(useLocal: boolean) {
    if (closed || stopped) return;
    const token = ++session;
    const rec = new Recognition();
    let restarting = false;
    let started = false;
    let gotResult = false;
    let failed = false;
    let watchdog: number | null = null;
    current = rec;
    const clearWatchdog = () => {
      if (watchdog !== null) {
        window.clearTimeout(watchdog);
        watchdog = null;
      }
    };
    const localSupported = "processLocally" in rec || "processLocally" in Recognition.prototype;
    if (localSupported) {
      try {
        rec.processLocally = useLocal;
      } catch {
        // Без локального режима браузер использует обычное распознавание.
        useLocal = false;
      }
    } else {
      useLocal = false;
    }
    rec.lang = "ru-RU";
    rec.continuous = false;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    let finalText = "";
    rec.onstart = () => {
      started = true;
      clearWatchdog();
      if (token === session) handlers.onStart?.();
    };
    rec.onresult = (event) => {
      if (token !== session) return;
      gotResult = true;
      let interim = "";
      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        const result = event.results[index];
        if (!result?.length) continue;
        const text = result[0].transcript;
        if (result.isFinal) finalText = `${finalText} ${text}`.trim();
        else interim = `${interim} ${text}`.trim();
      }
      if (interim) handlers.onInterim?.(cleanVoiceText(interim));
      if (finalText) {
        const text = cleanVoiceText(finalText);
        finalText = "";
        if (text) handlers.onFinal(text);
      }
    };
    rec.onspeechend = () => { if (token === session) rec.stop(); };
    rec.onnomatch = () => {
      failed = true;
      if (token === session) handlers.onError("Не разобрал фразу. Повторите чуть ближе к микрофону.");
    };
    rec.onerror = (event) => {
      if (token !== session) return;
      failed = true;
      clearWatchdog();
      // Локальному режиму нужен языковой пакет: если русского нет, повторяем
      // через обычное распознавание браузера — как работало раньше.
      if (useLocal && !stopped && (
        event.error === "language-not-supported"
        || event.error === "network"
        || event.error === "service-not-allowed"
        || event.error === "not-supported"
      )) {
        restarting = true;
        try { rec.abort(); } catch { /* Запись уже остановлена. */ }
        window.setTimeout(() => {
          if (token === session) launch(false);
        }, 0);
        return;
      }
      const message = voiceErrorMessage(event.error);
      if (message) handlers.onError(message);
    };
    rec.onend = () => {
      clearWatchdog();
      if (token !== session || restarting) return;
      handlers.onEnd();
      // Chrome может закончить запись без результата и без ошибки (например,
      // когда сервис распознавания не ответил). Не оставляем пользователя
      // в тишине: просим повторить или ввести текст.
      if (!closed && !stopped && !gotResult && !failed) {
        handlers.onError("Не разобрал фразу. Повторите чуть ближе к микрофону.");
      }
    };
    // Страховка от браузеров, где локальное распознавание «висит» без событий
    // (языковой пакет не установлен, но processLocally уже доступен).
    watchdog = window.setTimeout(() => {
      if (token !== session || started) return;
      if (useLocal && !stopped) {
        restarting = true;
        try { rec.abort(); } catch { /* Запись уже остановлена. */ }
        launch(false);
        return;
      }
      try { rec.abort(); } catch { /* Запись уже остановлена. */ }
      if (!stopped && !closed) {
        handlers.onError("Не удалось запустить распознавание. Разрешите микрофон и повторите.");
      }
    }, useLocal ? 3000 : 12000);
    try {
      rec.start();
    } catch {
      clearWatchdog();
      if (useLocal && !stopped) {
        launch(false);
        return;
      }
      handlers.onError("Микрофон уже занят или недоступен. Попробуйте ещё раз.");
    }
  }

  // Офлайн-режим Chrome работает только с установленным языковым пакетом.
  // Если пакет лишь доступен для скачивания, сразу слушаем через сеть, иначе
  // первый запуск теряет начало фразы, пока Chrome безуспешно стартует офлайн.
  const available = (Recognition as RecognitionCtorWithAvailability).available;
  if (typeof available === "function") {
    Promise.resolve()
      .then(() => available.call(Recognition, { langs: ["ru-RU"], processLocally: true }))
      .then((state) => { !closed && !stopped && launch(state === "available"); })
      .catch(() => { !closed && !stopped && launch(false); });
  } else {
    launch("processLocally" in Recognition.prototype);
  }

  return {
    stop: () => {
      stopped = true;
      if (current) current.stop();
      else closed = true;
    },
    abort: () => {
      closed = true;
      current?.abort();
    },
  };
}
