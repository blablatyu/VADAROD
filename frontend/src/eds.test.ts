import { webcrypto } from "node:crypto";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import {
  createEdsKey, EDS_PASSPHRASE_MIN, localEdsMeta, signEdsDocument, storeEdsKey,
} from "./eds";

function fromBase64Url(value: string): Uint8Array<ArrayBuffer> {
  const normalized = value.replace(/-/g, "+").replace(/_/g, "/");
  const padded = normalized + "=".repeat((4 - (normalized.length % 4)) % 4);
  const binary = atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

beforeAll(() => {
  vi.stubGlobal("crypto", webcrypto);
});
afterAll(() => {
  vi.unstubAllGlobals();
});
beforeEach(() => {
  localStorage.clear();
});

describe("demo EDS crypto", () => {
  it("creates a password-protected P-256 key and signs the exact document", async () => {
    const material = await createEdsKey("secret123");
    storeEdsKey(20, { id: "eds_test0000000001", fingerprint: "f".repeat(64) }, material.publicJwk, material.encrypted);

    expect(localEdsMeta(20)).toEqual({ key_id: "eds_test0000000001", fingerprint: "f".repeat(64) });
    const document = '{"amount":"42.00","confirmation_key":"idem_test"}';
    const signature = await signEdsDocument(20, "eds_test0000000001", document, "secret123");

    // Web Crypto P-256 ECDSA returns r || s; the server converts these 64 bytes to DER.
    expect(fromBase64Url(signature)).toHaveLength(64);
    const publicKey = await webcrypto.subtle.importKey(
      "jwk", material.publicJwk as JsonWebKey, { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"],
    );
    const valid = await webcrypto.subtle.verify(
      { name: "ECDSA", hash: "SHA-256" },
      publicKey,
      fromBase64Url(signature),
      new TextEncoder().encode(document),
    );
    expect(valid).toBe(true);
    expect(await webcrypto.subtle.verify(
      { name: "ECDSA", hash: "SHA-256" },
      publicKey,
      fromBase64Url(signature),
      new TextEncoder().encode(`${document} `),
    )).toBe(false);
  });

  it("rejects a short passphrase and a wrong passphrase", async () => {
    await expect(createEdsKey("12345")).rejects.toThrow(`не короче ${EDS_PASSPHRASE_MIN}`);
    const material = await createEdsKey("secret123");
    storeEdsKey(20, { id: "eds_test0000000001", fingerprint: "f".repeat(64) }, material.publicJwk, material.encrypted);

    await expect(
      signEdsDocument(20, "eds_test0000000001", "{}", "wrong-pass"),
    ).rejects.toThrow("Проверьте пароль");
    await expect(
      signEdsDocument(20, "eds_other000000001", "{}", "secret123"),
    ).rejects.toThrow("нет ключа");
  });
});
