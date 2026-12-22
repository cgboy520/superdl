/** Generated SSH keys: a file OpenSSH cannot read, or that does not match the uploaded public key,
 *  locks the user out of the instance. */
import { expect, it } from "vitest";

import { canGenerateSshKey, generateSshKey } from "./sshKey";

const bytesOf = (base64: string) => Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));

function reader(bytes: Uint8Array) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  let at = 0;
  const take = (n: number) => bytes.slice(at, (at += n));
  const uint32 = () => {
    at += 4;
    return view.getUint32(at - 4);
  };
  const field = () => take(uint32());
  const text = () => new TextDecoder().decode(field());
  return { take, uint32, field, text, rest: () => bytes.slice(at) };
}

it("the private key file carries the pair whose public half is uploaded", async () => {
  expect(await canGenerateSshKey()).toBe(true);
  const { publicKey, privateKey } = await generateSshKey("dev-key");
  const [type, blob, comment] = publicKey.split(" ");
  expect([type, comment]).toEqual(["ssh-ed25519", "dev-key"]);

  const lines = privateKey.trimEnd().split("\n");
  const file = reader(bytesOf(lines.slice(1, -1).join("")));
  expect(new TextDecoder().decode(file.take(15))).toBe("openssh-key-v1\0");
  expect([file.text(), file.text(), file.text(), file.uint32()]).toEqual(["none", "none", "", 1]);
  expect(file.field()).toEqual(bytesOf(blob ?? ""));

  const section = file.field();
  expect(section.length % 8).toBe(0);
  const secret = reader(section);
  expect(secret.uint32()).toBe(secret.uint32());
  expect(secret.text()).toBe("ssh-ed25519");
  const publicRaw = secret.field();
  const pair = secret.field();
  expect(pair.slice(32)).toEqual(publicRaw);
  expect(secret.text()).toBe("dev-key");
  expect([...secret.rest()]).toEqual([...secret.rest()].map((_, i) => i + 1));

  const pkcs8Head = Uint8Array.from([48, 46, 2, 1, 0, 48, 5, 6, 3, 43, 101, 112, 4, 34, 4, 32]);
  const signer = await crypto.subtle.importKey(
    "pkcs8",
    Uint8Array.from([...pkcs8Head, ...pair.slice(0, 32)]),
    "Ed25519",
    false,
    ["sign"],
  );
  const verifier = await crypto.subtle.importKey("raw", Uint8Array.from(publicRaw), "Ed25519", false, ["verify"]);
  const message = new TextEncoder().encode("login");
  const signature = await crypto.subtle.sign("Ed25519", signer, message);
  expect(await crypto.subtle.verify("Ed25519", verifier, signature, message)).toBe(true);
});
