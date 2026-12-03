/**
 * Демо-ЭЦП в браузере: ECDSA P-256, приватный ключ шифруется паролем и
 * остаётся в localStorage. На сервер уходит только публичный JWK и подпись.
 */

export const EDS_PASSPHRASE_MIN = 6;
const STORAGE_PREFIX = "vadarod.eds.v1.";
const PBKDF2_ITERATIONS = 150_000;

export type EdsPublicJwk = {
  kty: "EC";
  crv: "P-256";
  x: string;
  y: string;
};

export type EdsEncryptedPrivateKey = {
  salt: string;
  iv: string;
  data: string;
  iterations: number;
};

export type EdsLocalKeyMeta = {
  key_id: string;
  fingerprint: string;
};

type StoredEdsKey = EdsLocalKeyMeta & {
  v: 1;
  public_jwk: EdsPublicJwk;
  salt: string;
  iv: string;
  data: string;
  iterations: number;
};

export function hasWebCrypto(): boolean {
  return typeof globalThis.crypto !== "undefined" && Boolean(globalThis.crypto.subtle);
}

function storageName(clientId: number): string {
  return `${STORAGE_PREFIX}${clientId}`;
}

function toBase64Url(bytes: ArrayBuffer | Uint8Array): string {
  const view = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let binary = "";
  for (const byte of view) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function fromBase64Url(value: string): Uint8Array<ArrayBuffer> {
  const normalized = value.replace(/-/g, "+").replace(/_/g, "/");
  const padded = normalized + "=".repeat((4 - (normalized.length % 4)) % 4);
  const binary = atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

function requireCrypto(): Crypto {
  if (!hasWebCrypto()) {
    throw new Error("Браузер не поддерживает Web Crypto. ЭЦП доступна только по HTTPS или на localhost.");
  }
  return globalThis.crypto;
}

async function deriveKey(
  passphrase: string,
  salt: Uint8Array<ArrayBuffer>,
  iterations: number,
): Promise<CryptoKey> {
  const crypto = requireCrypto();
  const material = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(passphrase), "PBKDF2", false, ["deriveKey"],
  );
  return crypto.subtle.deriveKey(
    { name: "PBKDF2", salt, iterations, hash: "SHA-256" },
    material,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"],
  );
}

export function localEdsMeta(clientId: number): EdsLocalKeyMeta | null {
  let raw: string | null = null;
  try {
    raw = localStorage.getItem(storageName(clientId));
  } catch {
    return null;
  }
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<StoredEdsKey>;
    if (parsed.v !== 1 || typeof parsed.key_id !== "string" || typeof parsed.fingerprint !== "string") {
      return null;
    }
    return { key_id: parsed.key_id, fingerprint: parsed.fingerprint };
  } catch {
    return null;
  }
}

export async function createEdsKey(passphrase: string): Promise<{
  publicJwk: EdsPublicJwk;
  encrypted: EdsEncryptedPrivateKey;
}> {
  if (passphrase.length < EDS_PASSPHRASE_MIN) {
    throw new Error(`Пароль ЭЦП должен быть не короче ${EDS_PASSPHRASE_MIN} символов.`);
  }
  const crypto = requireCrypto();
  const pair = await crypto.subtle.generateKey(
    { name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"],
  ) as CryptoKeyPair;
  const publicJwk = await crypto.subtle.exportKey("jwk", pair.publicKey);
  const privateJwk = await crypto.subtle.exportKey("jwk", pair.privateKey);
  if (!publicJwk.x || !publicJwk.y) throw new Error("Не удалось получить публичный ключ ЭЦП.");

  const salt = crypto.getRandomValues(new Uint8Array(16));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const data = await crypto.subtle.encrypt(
    { name: "AES-GCM", iv },
    await deriveKey(passphrase, salt, PBKDF2_ITERATIONS),
    new TextEncoder().encode(JSON.stringify(privateJwk)),
  );
  return {
    publicJwk: { kty: "EC", crv: "P-256", x: publicJwk.x, y: publicJwk.y },
    encrypted: {
      salt: toBase64Url(salt),
      iv: toBase64Url(iv),
      data: toBase64Url(data),
      iterations: PBKDF2_ITERATIONS,
    },
  };
}

export function storeEdsKey(
  clientId: number,
  key: { id: string; fingerprint: string },
  publicJwk: EdsPublicJwk,
  encrypted: EdsEncryptedPrivateKey,
): void {
  const stored: StoredEdsKey = {
    v: 1,
    key_id: key.id,
    fingerprint: key.fingerprint,
    public_jwk: publicJwk,
    ...encrypted,
  };
  try {
    localStorage.setItem(storageName(clientId), JSON.stringify(stored));
  } catch {
    throw new Error("Не удалось сохранить ключ ЭЦП в браузере. Разрешите localStorage и выпустите ключ снова.");
  }
}

export async function signEdsDocument(
  clientId: number,
  keyId: string,
  document: string,
  passphrase: string,
): Promise<string> {
  const crypto = requireCrypto();
  const stored = localEdsMeta(clientId);
  if (!stored || stored.key_id !== keyId) {
    throw new Error("На этом устройстве нет ключа для текущей ЭЦП. Выпустите новый ключ.");
  }
  let raw: string | null = null;
  try {
    raw = localStorage.getItem(storageName(clientId));
  } catch {
    throw new Error("Нет доступа к хранилищу ключа ЭЦП.");
  }
  const parsed = raw ? JSON.parse(raw) as Partial<StoredEdsKey> : null;
  if (!parsed?.salt || !parsed.iv || !parsed.data || !parsed.iterations) {
    throw new Error("Ключ ЭЦП повреждён. Выпустите новый.");
  }

  let privateJwk: JsonWebKey;
  try {
    const decrypted = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv: fromBase64Url(parsed.iv) },
      await deriveKey(passphrase, fromBase64Url(parsed.salt), parsed.iterations),
      fromBase64Url(parsed.data),
    );
    privateJwk = JSON.parse(new TextDecoder().decode(decrypted)) as JsonWebKey;
  } catch {
    throw new Error("Не удалось расшифровать ключ ЭЦП. Проверьте пароль.");
  }

  const privateKey = await crypto.subtle.importKey(
    "jwk", privateJwk, { name: "ECDSA", namedCurve: "P-256" }, false, ["sign"],
  );
  const signature = await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" },
    privateKey,
    new TextEncoder().encode(document),
  );
  return toBase64Url(signature);
}
