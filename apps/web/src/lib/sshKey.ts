/** Ed25519 key pair made in the browser: the public key as an authorized_keys line, the private key
 *  as an unencrypted OpenSSH file (openssh/PROTOCOL.key). The private key never leaves the page
 *  except as the user's download. */

export interface SshKeyPair {
  publicKey: string;
  privateKey: string;
}

const KEY_TYPE = "ssh-ed25519";
const PEM_LABEL = "OPENSSH PRIVATE KEY";
const CIPHER_BLOCK = 8;

const ascii = (text: string) => new TextEncoder().encode(text);

function concat(...parts: Uint8Array[]): Uint8Array {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) {
    out.set(p, at);
    at += p.length;
  }
  return out;
}

function uint32(n: number): Uint8Array {
  const out = new Uint8Array(4);
  new DataView(out.buffer).setUint32(0, n);
  return out;
}

/** The length-prefixed `string` of the SSH wire format. */
const field = (data: Uint8Array | string) => {
  const bytes = typeof data === "string" ? ascii(data) : data;
  return concat(uint32(bytes.length), bytes);
};

const toBase64 = (bytes: Uint8Array) => btoa(String.fromCharCode(...bytes));

function fromBase64Url(text: string): Uint8Array {
  return Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
}

function privateKeyFile(seed: Uint8Array, publicRaw: Uint8Array, comment: string): string {
  const check = crypto.getRandomValues(new Uint8Array(4));
  const secret = concat(
    check,
    check,
    field(KEY_TYPE),
    field(publicRaw),
    field(concat(seed, publicRaw)),
    field(comment),
  );
  const padding = Uint8Array.from({ length: -secret.length & (CIPHER_BLOCK - 1) }, (_, i) => i + 1);
  const body = concat(
    ascii("openssh-key-v1\0"),
    field("none"),
    field("none"),
    field(""),
    uint32(1),
    field(concat(field(KEY_TYPE), field(publicRaw))),
    field(concat(secret, padding)),
  );
  const lines = toBase64(body).match(/.{1,70}/g) ?? [];
  return [`-----BEGIN ${PEM_LABEL}-----`, ...lines, `-----END ${PEM_LABEL}-----`, ""].join("\n");
}

/** False on plain http and in browsers without Ed25519. */
export async function canGenerateSshKey(): Promise<boolean> {
  try {
    await crypto.subtle.generateKey("Ed25519", false, ["sign", "verify"]);
    return true;
  } catch {
    return false;
  }
}

export async function generateSshKey(comment: string): Promise<SshKeyPair> {
  const pair = await crypto.subtle.generateKey("Ed25519", true, ["sign", "verify"]);
  const { d, x } = await crypto.subtle.exportKey("jwk", pair.privateKey);
  if (!d || !x) throw new Error("the browser exported an incomplete key");
  const publicRaw = fromBase64Url(x);
  return {
    publicKey: `${KEY_TYPE} ${toBase64(concat(field(KEY_TYPE), field(publicRaw)))} ${comment}`,
    privateKey: privateKeyFile(fromBase64Url(d), publicRaw, comment),
  };
}
