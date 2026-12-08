## What it is {#what}

A private network connection lets your instances reach your own network. The platform creates a gateway that dials out to your VPN server; instances reach your network through it, and your network can reach the instances.

Supported protocols:

- WireGuard
- IPsec (IKEv2 / IKEv1 site-to-site with a pre-shared key)
- OpenVPN
- SSL VPN (AnyConnect, Fortinet, GlobalProtect, Pulse, F5, Array and others)

## Before you start {#prepare}

1. On your VPN server or firewall, allow the platform egress addresses shown on the [Private network]({{console}}/network) page. The gateway only dials out to your server; it opens no inbound ports. The server address must be a public IP or domain name.
2. Decide the **tunnel networks**: your internal ranges, for example `10.1.0.0/16`. They must not overlap the platform's own ranges.
3. Decide the **gateway tunnel address**: the address the gateway uses inside the tunnel, for example `10.250.0.2`. Allow and route it on your VPN side.
4. Give the gateway a **name**: it starts with a lowercase letter and may contain digits and hyphens. Instances reach the gateway by this name.

Each protocol needs a little more:

- **WireGuard**: the platform generates the gateway's key pair. Add the gateway public key shown on the page to your server, with the gateway tunnel address as its allowed address.
- **IPsec**: the pre-shared key has 16–128 characters and no double quotes or backslashes. The local ID is usually the platform egress address or a domain name. Three cipher sets are offered; pick the one your device uses, or **Compatible** when unsure.
- **OpenVPN**: paste or import a `.ovpn` profile. Certificates and keys must be inline blocks; scripts and external files are not supported.
- **SSL VPN**: if the server uses a self-signed certificate, enter its fingerprint (`pin-sha256:…`). Sign-in methods that need a one-time code are not supported.

## How instances reach your network {#access}

There are three ways, and you can combine them.

**SOCKS5 proxy.** Point the instance at `socks5h://<gateway name>:1080` to reach any address in the tunnel networks. TCP only; names are resolved on the gateway side; it cannot be used to reach the internet.

**Forwards.** Give an internal `address:port` a name, and instances reach it as `name:port`. A forward also works the other way: your network connects to `gateway tunnel address:listen port` and the gateway passes it on to a port of an instance.

**Whole-subnet access.** Attach an instance to the gateway and it gets an address in the instance network, with any protocol and any port open to and from the tunnel networks (UDP and ping included). No forward or proxy is needed.

## The two whole-subnet access modes {#modes}

- **NAT**: instances reach your network from the gateway tunnel address, so nothing changes on your VPN side. Your network cannot open connections to the instances; add a forward where you need one.
- **Routed**: traffic flows both ways and your network sees the instances' real addresses. Route the instance network into this tunnel on your VPN side:
  - WireGuard: add the instance network to the AllowedIPs of the gateway's peer and route it to the tunnel.
  - OpenVPN: configure `iroute <instance network>` for the gateway's client and add the matching `route`.
  - IPsec: add the instance network to the tunnel's remote subnets.

An SSL VPN server hands out a single address, so only NAT is available.

The instance network is a private range assigned to attached instances, /16 to /29, and must not overlap the tunnel networks; its first address belongs to the gateway. An attached instance connects at its next start; restart a running instance once. While instances are attached, whole-subnet access cannot be turned off and the instance network cannot be changed. Dedicated instances cannot be attached.

## Name resolution {#dns}

You can name internal DNS servers to resolve chosen domains. The servers must sit inside the tunnel networks. An instance attached for whole-subnet access can use the gateway address as its DNS server to resolve those domains.

## Tenant gateways {#org-gateway}

A tenant's owner and admins can create tenant gateways and attach members' instances to the tenant's network.

- A tenant gateway offers whole-subnet access only, and its tunnel networks must be private ranges.
- Only members' dev instances can be attached. The member is notified and can detach at any time.
- In routed mode, the tenant's network can reach any port of an attached instance.

## Deleting a gateway {#delete}

The tunnel drops at once, instances can no longer reach those networks, and the gateway's forwards are deleted with it.
