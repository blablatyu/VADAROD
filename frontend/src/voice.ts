type RecognitionLike = {
  lang: string;
  interimResults: boolean;
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
};

type RecognitionCtor = new () => RecognitionLike;

export function localRussianVoices() {
  return window.speechSynthesis?.getVoices().filter(voice => voice.localService && voice.lang.toLowerCase().startsWith("ru")) ?? [];
}

export function getRecognitionCtor(): RecognitionCtor | null {
  const w = window as unknown as {
    SpeechRecognition?: RecognitionCtor;
    webkitSpeechRecognition?: RecognitionCtor;
  };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

export function startVoiceInput(
  onText: (text: string) => void,
  onError: (message: string) => void,
  onEnd: () => void,
): RecognitionLike | null {
  const Ctor = getRecognitionCtor();
  if (!Ctor) {
    onError("Голосовой ввод недоступен в этом браузере. Введите запрос текстом.");
    return null;
  }
  const rec = new Ctor();
  rec.lang = "ru-RU";
  rec.interimResults = false;
  rec.onresult = (event) => onText(event.results[0][0].transcript);
  rec.onerror = (event) => onError(`Голос не распознан (${event.error}). Попробуйте ещё раз или введите текстом.`);
  rec.onend = onEnd;
  rec.start();
  return rec;
}
