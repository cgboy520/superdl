/** Form state ↔ request body of the gateway drawer. */
import type { GatewayOut } from "@superdl/api-client";
import { describe, expect, it } from "vitest";

import { EMPTY, fromGateway, hasAdvanced, toBody } from "./GatewayFormDrawer";

describe("toBody", () => {
  it("sends the WireGuard fields and the tunnel address, no PSK when empty", () => {
    const body = toBody({
      ...EMPTY,
      name: "corp",
      remote: ["10.1.0.0/16"],
      local: "10.250.0.2",
      endpoint: " vpn.example.com:51820 ",
      peerKey: "k",
    });
    expect(body).toEqual({
      name: "corp",
      remote_cidrs: ["10.1.0.0/16"],
      local_address: "10.250.0.2",
      dns: null,
      l3: null,
      tunnel: {
        protocol: "wireguard",
        endpoint: "vpn.example.com:51820",
        peer_public_key: "k",
        preshared_key: null,
        mtu: 1420,
      },
    });
  });

  it("drops the tunnel address for server-assigned protocols", () => {
    const body = toBody({ ...EMPTY, protocol: "openvpn", local: "10.250.0.2", profile: "client" });
    expect(body.local_address).toBeNull();
  });

  it("sends null for untouched secrets so an edit keeps the stored ones", () => {
    const ipsec = toBody({ ...EMPTY, protocol: "ipsec", peer: "9.9.9.9" });
    expect(ipsec.tunnel).toMatchObject({ protocol: "ipsec", psk: null });
    const ovpn = toBody({ ...EMPTY, protocol: "openvpn" });
    expect(ovpn.tunnel).toMatchObject({ protocol: "openvpn", config: null, password: null });
    const oc = toBody({ ...EMPTY, protocol: "openconnect", server: "https://vpn.example.com", username: "u" });
    expect(oc.tunnel).toMatchObject({ protocol: "openconnect", password: null });
  });

  it("sends whole-subnet access only when enabled, NAT forced for SSL VPN", () => {
    expect(toBody({ ...EMPTY, l3Cidr: "192.168.250.0/24" }).l3).toBeNull();
    expect(toBody({ ...EMPTY, l3: true, l3Cidr: " 192.168.250.0/24 " }).l3).toEqual({
      cidr: "192.168.250.0/24",
      nat: false,
    });
    const oc = toBody({ ...EMPTY, protocol: "openconnect", l3: true, l3Cidr: "192.168.250.0/24", l3Nat: false });
    expect(oc.l3).toEqual({ cidr: "192.168.250.0/24", nat: true });
  });

  it("sends DNS only when servers or domains are given", () => {
    const body = toBody({ ...EMPTY, dnsServers: ["10.1.0.53"], dnsDomains: ["corp.example"] });
    expect(body.dns).toEqual({ servers: ["10.1.0.53"], domains: ["corp.example"] });
  });
});

describe("fromGateway", () => {
  it("round-trips the non-secret IPsec fields for editing", () => {
    const g = {
      name: "dc",
      protocol: "ipsec",
      remote_cidrs: ["10.2.0.0/16"],
      local_address: "10.250.0.9",
      dns: null,
      l3: { cidr: "192.168.250.0/24", nat: true, address: "192.168.250.1", max_attachments: 250, attachments: [] },
      tunnel: { protocol: "ipsec", version: 1, peer: "9.9.9.9", local_id: "a", remote_id: null, proposals: "modern" },
    } as unknown as GatewayOut;
    const f = fromGateway(g);
    expect(f).toMatchObject({
      ipsecVersion: 1,
      peer: "9.9.9.9",
      localId: "a",
      remoteId: "",
      proposals: "modern",
      psk: "",
      l3: true,
      l3Cidr: "192.168.250.0/24",
      l3Nat: true,
    });
    expect(toBody(f).tunnel).toMatchObject({
      protocol: "ipsec",
      version: 1,
      local_id: "a",
      remote_id: null,
      psk: null,
    });
  });
});

describe("hasAdvanced", () => {
  it("keeps the advanced section closed for a form with defaults only", () => {
    expect(
      hasAdvanced({ ...EMPTY, name: "corp", remote: ["10.1.0.0/16"], endpoint: "vpn.example.com:51820" }, false),
    ).toBe(false);
  });

  it("opens it when an optional setting is in use, so an edit never hides a configured value", () => {
    expect(hasAdvanced({ ...EMPTY, dnsServers: ["10.1.0.53"] }, false)).toBe(true);
    expect(hasAdvanced({ ...EMPTY, mtu: 1380 }, false)).toBe(true);
    expect(hasAdvanced({ ...EMPTY, protocol: "ipsec", ipsecVersion: 1 }, false)).toBe(true);
    expect(hasAdvanced({ ...EMPTY, protocol: "openconnect", servercert: "pin-sha256:x" }, false)).toBe(true);
    expect(hasAdvanced({ ...EMPTY, l3: true }, false)).toBe(true);
  });

  it("ignores whole-subnet access on a tenant gateway, where its fields are required and shown up front", () => {
    expect(hasAdvanced({ ...EMPTY, l3: true }, true)).toBe(false);
  });
});
