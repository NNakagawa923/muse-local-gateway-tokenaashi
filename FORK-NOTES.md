# FORK-NOTES — muse-local-gateway-aashi

> This is a **modified fork** of [Toddoward/muse-local-gateway](https://github.com/Toddoward/muse-local-gateway),
> taken from snapshot `main` @ commit `c9ec4916ba9e0f72b5bb30213174b5dc66b5f8fc` (the snapshot that passed
> code vetting on 2026-11-28). It is distributed under the **Apache License 2.0**; the upstream `LICENSE`
> file is kept unchanged in this tree. This file is the fork's attribution and change record.

## The one change this fork makes

Upstream authenticates API callers only by (1) tailnet membership + ACL and (2) a peer-IP check inside
each service ("there is no key to leak"). This fork adds a third, independent lock on top — **nothing
upstream is removed or weakened**:

- Both HTTP services (files API `gateway/gateway.py` :8730, shell API `bench/bench.py` :8731) require
  `Authorization: Bearer <token>` on **every** API request, checked **before any other request
  handling**, in addition to the existing peer-IP check.
- The token comes from the environment variable **`MUSE_GATEWAY_TOKEN`**. It is never hardcoded;
  no token value appears anywhere in this tree.
- Comparison uses `hmac.compare_digest` on the full `Bearer <token>` string, compared as **bytes**
  (header values arrive latin-1-decoded; `compare_digest` raises on non-ASCII `str` inputs, and a
  hostile header must produce a 401, not a 500).
- Missing or wrong token → `401 {"error": "unauthorized"}`.
- **Fail closed:** if `MUSE_GATEWAY_TOKEN` is unset or empty, `token_ok()` returns `False` for every
  request — the services start, log `token auth=NOT SET - refusing all requests`, and refuse
  everything. There is deliberately **no** fallback to upstream's ACL-only behavior.
- **`/health` also requires the token** on both ports (a deliberate deviation: upstream exempted
  `/health` even from the peer check). Consequence: `bin/gateway-check.sh` now sends the token too.
- In `bench.py`, the token is **stripped from the environment of every executed command**
  (`Job`'s `Popen(env=...)`), so a shell command run through the bench cannot read the API token
  back out of its own environment.

## Changed files (9) — everything else is byte-identical to the snapshot

| File | Change |
|---|---|
| `gateway/gateway.py` | `import hmac`; `TOKEN` from env; `token_ok()`; `Handler._authorized()` called first in `do_GET` and `do_PUT` (the only two handlers); startup log line reports token-auth state; docstring updated. |
| `bench/bench.py` | Same token plumbing; `Handler._token_ok()` called first in `do_GET`, `do_DELETE`, `do_POST` (all three handlers), ahead of the existing `_allowed()` peer check; `Job` strips `MUSE_GATEWAY_TOKEN` from child env; startup log line; docstring updated. |
| `compose.yaml` | `MUSE_GATEWAY_TOKEN: ${MUSE_GATEWAY_TOKEN:-}` added to the `gateway` and `bench` service environments (sourced from `.env`, same pattern as `MAX_UPLOAD_MB`). Not given to the `tailscale` or `egress` containers. |
| `.env.example` | Documents `MUSE_GATEWAY_TOKEN=` and the fail-closed behavior. |
| `setup/setup.ps1` | After the Tailscale auth-key prompt: a hidden prompt for the gateway token; empty input generates one (32 random bytes, base64url) and prints it **once** with instructions to register it in Muse's connector setup. The value is added to the `.env` written by setup (which setup already ACL-restricts to the user + SYSTEM + Administrators). ASCII only, like the rest of the script. |
| `setup/setup.sh` | Same flow: hidden `read -s` prompt; empty input generates one from `/dev/urandom`; printed once; added to the `.env` heredoc (written under `umask 077`). |
| `bin/gateway-check.sh` | Requires `MUSE_GATEWAY_TOKEN` in the environment (fails fast if unset) and sends the `Authorization` header to `/health`. |
| `bin/gateway-put.sh` | Same env requirement; sends the header on the `PUT`. |
| `bin/gateway-exec.sh` | Same env requirement; sends the header on both the `POST /exec` and the polling `GET /exec/<id>`. |
| `SKILL.md` | API section documents the token requirement and the new `401` meaning. (10th file; doc-only.) |

Not changed, on purpose: `serve.json`, ports, the tailnet ACL example, compose networking,
`egress/squid.conf`, the `direct/` module, and all tests (see "Known consequences").

## Why `Authorization: Bearer` survives the path (header-path verification)

Request path, from the code: Muse client → (Muse runtime's Tailscale proxy) → tailnet (WireGuard)
→ Tailscale sidecar → `gateway:8730` / `bench:8731`.

- `serve.json` configures **`TCPForward`** — Tailscale Serve in raw layer-4 TCP-forward mode. It
  relays the byte stream; it does not parse HTTP, terminate it, or touch headers. Nothing in the
  repo's inbound path is an HTTP proxy (the Squid `egress` container sits only in the bench's
  *outbound* path). So a client-sent `Authorization` header reaches both services byte-for-byte.
- The one hop outside this repo is the Muse runtime's Tailscale proxy (port 3130, used by `bin/*.sh`
  and by connector helpers). It is platform infrastructure and cannot be inspected from this tree —
  but the sibling file-bridge connector's bearer-token flow over that same proxy was verified
  working in the 2026-11-28 trial, so the standard `Authorization: Bearer` header was kept as the
  single mechanism; no custom header name was needed.

## Token flow

- **Install time (PC):** `setup.ps1` / `setup.sh` prompt for the token (hidden input) or generate one
  and show it once → written into `.env` next to `TS_AUTHKEY` (ACL-restricted on Windows, mode 600
  via umask on Linux/macOS) → `docker compose` interpolates it into the `gateway` and `bench`
  containers only.
- **Call time (Muse side):** the same value is registered once in Muse's connector credential
  store (entered by the user on the secure capture page, never in chat). The connector helper
  attaches `Authorization: Bearer <token>` via the platform's surrogate exchange, exactly like the
  `custom.muse-file-bridge-ts` connector. The `bin/*.sh` scripts are the manual fallback: they read
  `MUSE_GATEWAY_TOKEN` from the caller's environment.
- **Rotation:** change the value in `.env` and in the connector registration, then
  `docker compose up -d` to recreate the two services. The old value stops working immediately.
- **`direct/` mode** (out of trial scope): `direct/run.sh` starts the same two services on the host,
  so it now also needs `MUSE_GATEWAY_TOKEN` exported in the shell that launches it — unset means
  the services refuse everything, as designed.

## Known consequences

- Upstream's own harnesses predate this patch and send no token: `gateway/test_gateway.py`'s
  end-to-end PUT test and `tests/smoke.py` (and the CI smoke job) will get `401`s / fail against the
  patched services until they are taught to set `MUSE_GATEWAY_TOKEN` and send the header. They were
  left untouched to keep the patch surface minimal; this is the fail-closed behavior working as
  designed, not a regression.
- If `.env` loses the `MUSE_GATEWAY_TOKEN` line (e.g. `.env` deleted and setup re-run with an old
  script), the stack comes up but refuses all API calls. Check with
  `docker compose logs gateway bench` for the `token auth=` startup line.
- The fork diverges from upstream from this commit on. Upstream updates do **not** flow in
  automatically — follow the re-diff procedure below before adopting any newer snapshot.

## Re-diff procedure for future upstream updates

1. Clone the new upstream snapshot into a scratch directory (do not overwrite this fork).
2. Re-run the code vetting read on the new snapshot first (the standing rule: a verdict covers one
   commit only). Do not install an unvetted snapshot.
3. Extract this fork's patch set: `diff -ru <vetted-old-snapshot> <this-fork>` — it should touch
   exactly the files listed in the table above.
4. Apply the same per-file changes to the new snapshot (the table above is the checklist; the
   `token_ok()` / `_authorized()` / `_token_ok()` blocks and the compose/setup lines are the whole
   patch). If upstream restructured a handler, re-check that the token check still runs first in
   **every** `do_*` method of both services.
5. `python3 -m py_compile gateway/gateway.py bench/bench.py` on the result, then update the
   snapshot commit recorded at the top of this file.

## Verification done for this patch (static only)

- `python3 -m py_compile` passes on both modified services (byte-compilation only; nothing was
  executed — no servers, tests, installers, docker, or compose were run).
- The full `diff -ru` against the vetted snapshot was re-read hunk by hunk: the token check is the
  first statement of every `do_*` handler in both services, and no upstream check (peer-IP, path
  containment, upload limits, process-group handling) was removed or altered.

## Fork owner's content change (2026-11-28)

- Removed the Korean-language files at the fork owner's direction: README.kr.md, SECURITY.kr.md, docs/direct.kr.md, docs/usb-serial.kr.md, docs/media/hero-kr-dark.svg, docs/media/hero-kr-light.svg. No code affected.

## Addendum 2026-11-28 (install findings, verified live)

- Transport reality of this stack (tailscale container, userspace networking): tailnet connections to the gateway node are spliced RAW to 127.0.0.1:<port> in the sidecar's network namespace. Tailscale Serve's Web-mode TLS termination never engages, and its proxy dials 127.0.0.1 with the configured port regardless of the backend host in the Proxy URL. Evidence: raw TLS ClientHello bytes arrived at the plain-HTTP gateway (its log shows them as 400 garbage), and Windows Schannel rejected the handshake from a member PC.
- Working shape: serve.json reverted to plain TCP forwarding with targets 127.0.0.1:8730 / 127.0.0.1:8731, plus a TLS-terminating relay (relay.py, compose.override.yaml) sharing the sidecar namespace via network_mode: service:tailscale. The relay terminates TLS with the node's own Let's Encrypt certificate and forwards plain HTTP to gateway:8730 / bench:8731.
- Certificate: exported once on the PC with `tailscale cert muse-gateway.<tailnet>.ts.net` inside the tailscale container, copied to the project folder, mounted into the relay. The exported copy goes stale at renewal (about 90 days); re-export and recreate the relay when TLS failures appear.
- Namespace rule: after ANY recreation or restart of the tailscale container, run `docker compose up -d --force-recreate relay` LAST. The relay binds the namespace that exists at its own creation time; a later tailscale restart orphans it silently (connections then get refused or spliced nowhere).
- Setup gotcha: setup writes COMPOSE_FILE=compose.yaml into .env, which stops compose from auto-loading compose.override.yaml. The installed .env was changed to COMPOSE_FILE=compose.yaml;compose.override.yaml (COMPOSE_PATH_SEPARATOR=; was already set).
- Platform note: the Muse credential surrogate swap does not fire for plain-HTTP API calls (two registrations returned 401 while the same token tested ok from the PC). HTTPS is required for the registered-credential path, which is why the relay terminates TLS instead of passing Serve's Web mode.
- Verified end to end 2026-11-28: health 200 on both APIs with the token, 401 without it, file PUT 201, bench exec returned stdout with exit code 0.
