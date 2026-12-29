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