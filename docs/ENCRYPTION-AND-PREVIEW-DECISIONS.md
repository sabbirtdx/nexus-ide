# Encryption and Preview Architecture Decisions

Date: 2026-12-29
Status: Architecture decision record; no storage migration or runtime behavior change approved by this document.

## 1. SQLite at-rest encryption

### Current state

- The runtime uses Python's standard-library `sqlite3` module and ordered SQL migrations.
- Windows local data directories, database files, and pre-existing SQLite journal/WAL sidecars now receive a protected DACL.
- POSIX data directory and database file permissions are tightened.
- Backups support AES-GCM encryption when the operator supplies a passphrase. Ordinary automatic backups exclude credential secrets.
- The SQLite database itself is not encrypted.

### Decision

Do not switch the production runtime to SQLCipher until the complete platform and recovery matrix is proven.

SQLCipher does not transparently encrypt an existing standard SQLite file merely by applying a key pragma. A plaintext database must be exported into a new encrypted database and verified before the application switches over. The official migration path uses a new database plus `sqlcipher_export()`; the original must remain recoverable until the encrypted copy passes integrity and application-level checks.

Python SQLCipher bindings are not yet a demonstrated universal dependency for this project. The project must verify compatible wheels or reproducible native builds for:
- Linux x86_64 and ARM64,
- Windows x86_64,
- macOS Apple Silicon and Intel where supported,
- Android/Termux ARM64.

A package having Linux, Windows, or macOS wheels does not prove Termux compatibility. No SQLCipher package is added until the Termux/native build path and CI matrix are demonstrated.

### Required implementation gates

1. Add a database-key provider abstraction. Do not store the database key beside the encrypted database and assume that this alone protects against compromise of the same local account.
2. Evaluate OS key stores (Windows DPAPI/Credential Manager, macOS Keychain, Linux Secret Service) and a clearly documented passphrase-based fallback for headless Linux/Termux.
3. Test first-run key creation, wrong-key behavior, key loss, rotation, crash during conversion, low-disk behavior, and recovery.
4. Take a verified pre-migration backup and preserve the original database until the new database passes `PRAGMA integrity_check` equivalent plus schema and representative application-level checks.
5. Update backup/restore: the current restore path uses standard-library SQLite and must be adapted to read/write SQLCipher databases without producing plaintext temporary copies.
6. Test WAL/SHM/journal handling, checkpointing, backup snapshots, and rollback on every supported platform.
7. Only then introduce a versioned, explicit, reversible migration with a user-visible recovery path.

## 2. Workspace-content encryption

### Current state

Workspace files are ordinary files because Git, package managers, compilers, language servers, and the approval-gated terminal need normal filesystem paths. POSIX permissions and Windows DACLs restrict OS-level access, but the content is not application-encrypted.

### Decision

Do not encrypt each workspace file in place while continuing to expose the same directory to Git and build tools. Transparent per-file encryption would break these tools unless NEXUS adds a virtual filesystem or a controlled decrypted working copy.

Before implementation, compare:
- OS full-disk encryption as the simplest supported at-rest protection;
- an encrypted project archive/export format for portable sharing and backups;
- an encrypted backing store plus short-lived decrypted workspace with explicit key-unlock, crash cleanup, disk-space, and process-isolation guarantees.

A decrypted working copy must never be exposed outside the project sandbox or left behind after crashes. This requires a dedicated design and recovery tests.

## 3. Live JavaScript/Vite preview

### Current state

- HTML/SVG preview is a static preview of the last saved file.
- The browser iframe uses an empty sandbox attribute and a strict CSP. Scripts, forms, network loads, and top navigation are blocked.
- This is intentionally not a full browser runtime.
- Terminal execution uses bubblewrap with an isolated network namespace (`--unshare-all`) and no unsafe host-shell fallback.

### Decision

Do not enable Vite/React preview by simply sharing the host network or exposing a host-bound development server. Project code is untrusted executable code. A development server must not gain access to host services, credentials, or unrestricted outbound network access.

A full preview service needs a separate sandbox design with:
1. per-project process ownership and strict lifecycle cleanup;
2. CPU, memory, process-count, output, and wall-clock limits;
3. no host filesystem access beyond the selected project and explicitly required read-only runtime files;
4. network isolation with a narrowly scoped browser-to-preview bridge, not general host networking;
5. per-preview unguessable capability token, origin isolation, and safe port routing;
6. automatic stop on project switch, runtime shutdown, timeout, or user stop;
7. tests proving the preview cannot reach loopback host services, metadata endpoints, other projects, or arbitrary internet destinations.

Until these controls exist, keep the current script-free HTML/SVG preview and do not weaken the terminal sandbox.

## 4. Release interpretation

Windows ACL coverage is CI-verified, but ACLs are not content encryption. SQLCipher, workspace encryption, and dynamic Vite preview remain open capabilities. These decisions intentionally avoid risky migrations or unsafe network exposure; they do not mark those capabilities as complete.

## References

- SQLCipher project: https://github.com/sqlcipher/sqlcipher
- SQLCipher plaintext-to-encrypted migration: https://www.zetetic.net/sqlcipher/encrypting-plaintext-databases/
- SQLCipher API and export behavior: https://www.zetetic.net/sqlcipher/sqlcipher-api/
- Python SQLCipher bindings and platform wheel details: https://pypi.org/project/sqlcipher3-binary/

## 5. Dynamic preview bridge feasibility — candidate, not approved for runtime

Date: 2026-12-29

A host-network-bound Vite port is rejected. A possible alternative for a future prototype is a per-preview Unix-domain socket (UDS) bridge:

1. The runtime creates a private per-preview directory and a random preview capability.
2. The preview process runs inside its own sandbox and listens only on a UDS located in that preview's private directory. No TCP listener is exposed by the preview process.
3. The host runtime owns the browser-facing HTTP/WebSocket endpoint and proxies only to that preview's exact UDS. It must never accept a caller-supplied socket path, project path, host, or upstream URL.
4. The UDS directory is mounted into only the selected preview sandbox. The socket path and capability are unique per preview and are removed during every cleanup path.
5. Browser access requires a short-lived, unguessable capability bound to the preview and project. Responses must enforce an isolated origin, strict no-store/no-referrer behavior, and restrictive response headers. The capability must not be placed in query strings where it can leak through logs or referrers.
6. HTTP and WebSocket proxying must apply the same authentication, project binding, size limits, timeouts, and lifecycle checks. WebSocket upgrade must not bypass authorization.
7. The proxy must reject absolute-form URLs, hop-by-hop header abuse, path traversal, host override headers, cross-project identifiers, and requests after the preview is stopped.

### Threats that remain to be proven

- A malicious project process can speak directly to its own mounted UDS. The proxy protocol must therefore expose only a narrow byte-stream relay to that one preview, not privileged host operations.
- A preview server can serve malicious HTML/JavaScript to the browser. It must run on a dedicated isolated origin with no ambient runtime credentials, no parent-origin access, and no permissive CORS.
- WebSocket and hot-module-reload traffic must not create an alternate route to host services.
- The host proxy must not become a general-purpose SSRF/open-proxy endpoint.
- A compromised preview must not access another preview's socket or capability.
- The design must work without Linux network namespaces only if the process/filesystem sandbox still provides adequate isolation. If Termux cannot provide the required process and filesystem isolation, Dynamic Preview must remain unavailable there.

### Prototype acceptance gates

- Unit tests for capability generation, expiry, project binding, revocation, path normalization, header filtering, and request-size limits.
- Integration tests proving a preview cannot connect to host loopback services, cloud metadata endpoints, arbitrary internet destinations, or another project's socket.
- WebSocket/HMR authentication and cross-project isolation tests.
- Process-tree cleanup tests for normal stop, timeout, crash, project switch, and runtime shutdown.
- Resource limits for CPU, memory, process count, output, and wall-clock time.
- CI on Linux plus a documented Termux capability check. No host-network fallback.
- Security review before enabling the feature in the UI or marking it as supported.

**Decision:** This is a feasibility candidate only. No preview bridge, TCP port exposure, runtime behavior, or terminal sandbox change is approved by this section. Keep static HTML/SVG preview as the only supported preview until every acceptance gate passes.

## 6. Preview prototype implementation constraints — follow-up audit

The current Bubblewrap command builder provides a useful baseline: isolated namespaces, dropped Linux capabilities, read-only runtime/system mounts, a project-scoped writable workspace, private temporary filesystem, cleared environment, and bounded execution/output for one-shot terminal commands.

However, the current sandbox builder does not establish explicit CPU, memory, or PID quotas. Interactive terminal session-count, idle-time, absolute-duration, and output limits are not equivalent to kernel-enforced resource quotas.

This is a blocking gap for an always-running development server. A malicious or compromised project can consume host resources even when its network namespace is isolated. Do not launch Vite preview processes using the current terminal sandbox unchanged.

### Required preview launcher

1. Keep Vite bound to loopback inside the preview network namespace, never to the host interface.
2. Start a small Node adapter in the same sandbox. It exposes only one fixed UDS path mounted for this preview and forwards HTTP plus WebSocket/HMR traffic only to the fixed in-namespace Vite loopback address and port.
3. The host proxy maps an authenticated preview capability to a server-owned socket handle. No request field may select an arbitrary socket, host, port, project, or upstream.
4. Mount only this preview's socket directory into the sandbox. Use restrictive directory permissions and verify ownership before connect; never share a global writable socket directory.
5. Enforce kernel-backed CPU, memory, and PID limits where supported, such as cgroup v2 on compatible Linux hosts. If limits cannot be established and verified, refuse to start preview rather than silently running without quotas.
6. Apply a hard wall-clock timeout, output and request-body limits, bounded concurrent connections, and deterministic process-group cleanup.
7. Termux support is conditional: detect required sandbox, filesystem, and resource-control primitives at runtime. If any are unavailable, keep Dynamic Preview disabled while static preview continues to work.

### Revised decision

The UDS adapter is technically plausible as a prototype architecture, but the current runtime does not yet meet the resource-isolation gate. No preview process should be launched until kernel-enforced resource limits and all bridge isolation tests are implemented. Static HTML/SVG preview remains the only supported preview mode.
