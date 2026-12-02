type RecognitionAlternative = { transcript: string; confidence: number };
type RecognitionResult = { isFinal: boolean; length: number; 0: RecognitionAlternative };
type RecognitionResults = { length: number; [index: number]: RecognitionResult };
type RecognitionEvent = { resultIndex: number; results: RecognitionResults };

type RecognitionLike = {
  lang: string;
  processLocally: boolean;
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

export type VoiceInputHandlers = {
  onStart?: () => void;
  onInterim?: (text: string) => void;
  onFinal: (text: string) => void;
  onError: (message: string) => void;
  onEnd: () => void;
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
  const ctor = w.SpeechRecognition ?? w.webkitSpeechRecognition;
  return ctor && "processLocally" in ctor.prototype ? ctor : null;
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
      return "Русский язык недоступен для локального распознавания в этом браузере. Введите запрос текстом.";
    case "network":
      return "Локальное распознавание сейчас недоступно. Введите запрос текстом.";
    case "aborted":
      return "";
    default:
      return `Не удалось распознать голос (${code}). Повторите или введите текст.`;
  }
}

export function startVoiceInput(handlers: VoiceInputHandlers): RecognitionLike | null {
  const Ctor = getRecognitionCtor();
  if (!Ctor) {
    handlers.onError("Локальный голосовой ввод недоступен в этом браузере. Введите запрос текстом.");
    return null;
  }
  const rec = new Ctor();
  rec.processLocally = true;
  rec.lang = "ru-RU";
  rec.continuous = false;
  rec.interimResults = true;
  rec.maxAlternatives = 1;
  let finalText = "";
  rec.onstart = () => handlers.onStart?.();
  rec.onresult = (event) => {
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
  rec.onspeechend = () => rec.stop();
  rec.onnomatch = () => handlers.onError("Не разобрал фразу. Повторите чуть ближе к микрофону.");
  rec.onerror = (event) => {
    const message = voiceErrorMessage(event.error);
    if (message) handlers.onError(message);
  };
  rec.onend = handlers.onEnd;
  try {
    rec.start();
  } catch {
    handlers.onError("Микрофон уже занят или недоступен. Попробуйте ещё раз.");
    return null;
  }
  return rec;
}
