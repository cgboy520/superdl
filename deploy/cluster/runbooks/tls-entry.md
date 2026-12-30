# TLS entry (Caddy): prerequisites, issuance, troubleshooting

The entry is the Deployment `superdl-caddy` in the namespace `superdl` (`deploy/app/k8s/05-caddy.yaml`): the only LoadBalancer on 80/443. It terminates TLS for every hostname, with one certificate per hostname, and hands plain HTTP to the gateway. Design and constraints are in `docs/decisions.md`; the rules for which hostname may hold a certificate are in `docs/reference/services.md`.

## Prerequisites (first install, both tiers)

1. **DNS.** A public record for every platform hostname and a wildcard record `*.<instance suffix>`, all leading to the entry on TCP 80 and 443. The issuers validate over those two ports from the internet: a hostname without such a record gets no certificate. The address of the wildcard record also forwards the node port range (SSH and mapped ports).
2. **Hostnames.** One suffix in three places: `SUPERDL_INSTANCE_DOMAIN_SUFFIX` (`deploy/app/k8s/00-namespace-config.yaml`), the wildcard site of the Caddyfile, and the hostname of the `app` and `svc` listeners (`deploy/app/k8s/04-gateway.yaml`). The suffix holds at most 31 characters. Replace the platform hostnames and the account `email` of the Caddyfile as well; `preflight.sh` refuses `example.com`. A further hostname of the admin console goes in three places: `SUPERDL_ADMIN_EXTRA_HOSTS`, the platform site of the Caddyfile, and a listener of its own in `04-gateway.yaml` that the `superdl-admin` HTTPRoute names as a second parent (the source-IP allow-list and the rate limit follow the route); it may be a name under the instance suffix.
3. **ZeroSSL external account binding.** ZeroSSL dashboard › Developer › EAB Credentials for ACME Clients gives a key ID and an HMAC key. They go into the Secret `superdl/superdl-caddy-acme` as `ZEROSSL_EAB_KID` and `ZEROSSL_EAB_HMAC_KEY` (template in `deploy/app/secrets.example.yaml`). Without the Secret the entry refuses its configuration and does not start. Let's Encrypt, the second issuer, needs no credentials.
4. **Certificate volume.** Certificates, keys, ACME accounts and the locks the replicas coordinate through live on a CephFS volume:

   ```bash
   CEPH_ARGS="-n client.<admin id>" CEPH_FS_NAME=<fs> CEPH_SUBVOLUME_GROUP=<group> \
   CEPH_POOL_LAYOUT=<pool> CEPH_NAMESPACE_ISOLATED=true CEPH_AUTH_PREFIX=<prefix> \
     deploy/cluster/ceph/static-volume.sh --name superdl-caddy --size-gib 1 \
       --namespace superdl --uid 10002 --gid 10002 --mode 700 --fsid <fsid> | kubectl apply -f -
   ```

   The PVC `superdl-caddy` ships with the manifest. Losing the volume loses nothing that cannot be obtained again; the certificates are ordered anew at the next start and handshakes.
5. **Egress.** The entry's Pods reach every hostname under `zerossl.com`, `trust-provider.com` (ZeroSSL's renewal information) and `letsencrypt.org` on 443 (`CiliumClusterwideNetworkPolicy superdl-caddy-acme-egress`); a site firewall has to allow the same. An order whose renewal information cannot be fetched is held for minutes, until the requests time out, before its certificate is served.
6. **A layer in front of the entry** (CDN, L4 proxy, NAT host) is registered in the Caddyfile and nowhere else: `trusted_proxies static <cidrs>` in the `servers` block for a layer that sends `X-Forwarded-For`, or `listener_wrappers { proxy_protocol { allow <cidrs> } tls }` for a layer that speaks PROXY protocol. Unregistered, every request appears to come from that layer. A TCP layer passes both challenge types; an HTTP layer that terminates TLS must forward `/.well-known/acme-challenge/` on port 80 unchanged.

A changed Caddyfile takes effect with `kubectl -n superdl rollout restart deploy/superdl-caddy`.

## What happens when

- **Platform hostnames** (the ones listed in the Caddyfile) are obtained when the entry starts and renewed 30 days before they expire, whether or not the API runs.
- **Instance and service hostnames** are obtained at the first handshake that names them. The entry first asks the API (`/api/internal/v1/tls-allow`); a refused or unanswered question fails the handshake. The cluster worker makes that first handshake itself right after it created the instance's route, so a user normally finds the certificate in place; an order takes seconds, the handshake waits for it.
- **Issuers** are tried in order for every order: ZeroSSL, then Let's Encrypt. Let's Encrypt issues at most 50 certificates per registered domain per week: it bridges an outage of ZeroSSL and does not replace it.
- **A running instance answers on the new suffix from its next start, and on no hostname until then.** The route and Jupyter's allowed origin are written when the Pod is created; after `SUPERDL_INSTANCE_DOMAIN_SUFFIX` changes, that route no longer matches the gateway's listener (404 on the new hostname) and the entry no longer serves the old one. Change the suffix with no instance running, or restart the running ones after it.

## Acceptance

- [ ] `kubectl -n superdl get deploy superdl-caddy`: every replica ready; Admin › Platform status › HTTPS entry is healthy.
- [ ] Each platform hostname opens over HTTPS, and `http://` redirects to `https://`.
- [ ] `openssl s_client -connect <entry address>:443 -servername <hostname> </dev/null 2>/dev/null | openssl x509 -noout -issuer -ext subjectAltName`: the issuer is ZeroSSL (or Let's Encrypt) and the only name is that hostname, no wildcard.
- [ ] A new instance: Jupyter opens at `https://<uuid>.<suffix>`; a new online service answers at `https://svc-<slug>.<suffix>` with its key and 401 without it.
- [ ] A name nobody owns (`https://00000000000000000000000000000000.<suffix>`): the handshake fails and the entry's log shows no order.
- [ ] From outside the admin allow-list the admin hostname answers 403, from inside it works; `audit_log.ip` of a console action is the user's address.
- [ ] Admin › Platform status › Site certificate shows the days left (the `cert_probe` job of the core worker has run).

## Troubleshooting

Start with the entry's log: `kubectl -n superdl logs deploy/superdl-caddy --all-containers --tail=200`. Every order logs the hostname, the issuer and the challenge. The stored state is under `/data/caddy` on the volume (`certificates/<issuer directory>/<hostname>/`, `acme/`, `locks/`).

### No handshake for a platform hostname {#probe}

Alert `PlatformCertProbeFailing`: the worker could not complete a handshake with the entry for that hostname for 30 minutes.

1. Entry down: `kubectl -n superdl get pod -l app=superdl-caddy -o wide`, then the Pod's events and log. A missing Secret or volume and a Caddyfile that does not parse keep it from starting.
2. Entry up, no certificate for the name: the hostname is missing from the Caddyfile, or its order keeps failing — continue with the next section.

### A certificate is not obtained or not renewed {#issue}

Alerts `InstanceCertIssueFailing` (new hostnames) and `PlatformCertExpiringSoon` / `PlatformCertExpiringCritical` (renewal has been failing since 30 days before expiry).

1. **The issuers cannot reach the entry.** From outside: `curl -sI http://<hostname>/` must reach the entry (a 308 redirect) and `openssl s_client -connect <hostname>:443` must connect. Check the DNS record, the forwarding of 80 and 443, and a front layer that swallows the challenge.
2. **The entry cannot reach the issuers.** The log shows timeouts towards the ACME directory: check the Cilium policy and the site firewall.
3. **The account is refused.** A wrong or revoked external account binding makes ZeroSSL refuse the registration; the log names it and Let's Encrypt takes over. Create new credentials, update the Secret, restart the entry.
4. **The API refuses or does not answer** (instance and service hostnames only): `kubectl -n superdl logs deploy/superdl-api | grep tls-allow`. 404 means the hostname belongs to no live instance or service; no line at all means the entry cannot reach the API (NetworkPolicy `caddy-egress` / `api-ingress`).
5. **A rate limit.** The issuer's answer in the log says so and when it ends. Nothing to do but wait; the other issuer is tried meanwhile.
6. **The volume is not writable**: the log shows permission errors under `/data`. The subvolume must belong to uid / gid 10002.

A single hostname can be ordered again by deleting its directory under `/data/caddy/certificates/` on the volume and restarting the entry.

### Rotating the external account binding

The binding is used once, when the entry registers its ZeroSSL account; the account key then lives on the volume and keeps working after the credentials in the dashboard are deleted. Update the Secret whenever new credentials are created, so that an entry starting on an empty volume can register again.
