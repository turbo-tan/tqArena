# Team access: security gate before enabling accounts

Status: local accounts and native MFA implemented on the isolated development branch;
not deployed. Sharing and SSO/OIDC remain design-only.
The owner requested accounts/permissions, SSO/MFA and sharing alongside workspace
features. These cannot be implemented as an extra login form over owner data.

## Identity and isolation

Use stable server-generated account IDs. An authenticated session, never request
JSON, determines Principal(user_id, role). Roles: owner, admin, member, viewer.
The server owner remains a trusted administrator. Admin does not implicitly read
other users' private chats. Viewers cannot write even through a shared write grant.
All unknown actions/resource types and unauthenticated access fail closed.

Persist resource ownership and explicit grants for chats, Rooms, knowledge,
attachments, profiles, model connections, prompts, memory and tasks. Model 'use'
is distinct from permission to read/edit its configuration or credentials.
Shares cannot grant a new global role. Preserve ConversationStore as the storage
boundary; claim ownership atomically rather than read-then-overwrite.

Before integration, enumerate EVERY API, WebSocket, provider endpoint and worker:
- Filter list/search/export and import ownership; no global owner lists for members.
- Validate guessed IDs and foreign references, including parent messages and files.
- Scope RAG chunks, query-time embedding authority, memory and retrieval traces.
- Scope tasks/results, schedule execution principal, rooms and reconnect events.
- Restrict engines/profiles/tools and deny stdio/plugin/config/admin changes by default.
- Ensure API bearer keys cannot inherit owner authority or cross resource grants.
- Keep owner config/secrets redacted; no credential references to arbitrary host files
  for ordinary members. MCP/filesystem tools are explicit privileged capabilities.

Existing owner data stays in its current store. New accounts get private DuckDB
files and attachment directories keyed by server-generated account IDs. No owner
data is copied or implicitly shared. Data ownership must accompany the resource;
an ACL helper alone is not sufficient to retrofit this on arbitrary endpoints.
Do not enable accounts until Alice/Bob/anonymous cross-resource tests cover all
listed paths and unknown/new routes deny non-owner access by default.

## Authentication

Local account passwords use unique salts and a password-hardening KDF; store no
plaintext passwords. Invitations/reset tokens are short-lived, hashed and single
use. Revoke account sessions on disable/reset. Preserve CSRF, Origin checks,
HTTP-only cookies, WebSocket expiry/revocation and brute-force limits.

Inference credentials remain in the owner-unlocked encrypted vault. A member's
password must not decrypt that vault or become a master key. Document behaviour
when the administrator locks/restarts the service; do not store an extra plaintext
vault key merely to keep team inference running.

Use a maintained OIDC implementation for SSO: verified issuer/audience/signature,
state, nonce and PKCE; never hand-roll JWT verification. Map issuer+subject to
local IDs. No owner/admin role granted solely from a claimed email/domain.
External identity-provider credentials are administrator configuration, not chat.

MFA needs verified TOTP enrollment, encrypted secrets, replay-resistant verification,
one-time recovery codes and session revocation on reset. A failed second factor
must not leave behind a usable owner session or unlock a previously locked vault.

## Acceptance

Owner/Alice/Bob/viewer/anonymous matrix for CRUD, list/search/export, attachments,
RAG, Room subscriptions, task runners, APIs and tools; forged roles and guessed
IDs; share revocation on open sockets; interrupted/failed migrations; CSRF and
login abuse. No multi-user release until these gates pass on the integrated app.

## Current implementation and remaining gates

The integrated TeamContext middleware derives the account from a verified vault
session, selects its private store, and restricts members to a fixed route/method
allowlist. Unknown routes fail closed. Profiles, engines and tools are explicitly
granted; model use never grants access to credentials or provider administration.
An administrator policy helper exists, but the UI currently creates only members
and viewers. No shared resource access is enabled.

Native MFA uses RFC 6238 SHA1 TOTP, a 30-second period with one adjacent window,
strictly increasing accepted counters, encrypted seeds and ten one-use hashed
recovery codes. Password and factor attempts have independent five-failure,
five-minute account budgets. Enrollment and password changes revoke other sessions.
Member password changes are implemented; owner vault re-encryption is not.

Accounts require owner setup/unlock. Service unlock consent retains the existing
vault key in RAM only while team operation is enabled. Explicit Lock and process
restart clear it. This trusted-server model does not protect users against the
machine administrator or encrypt private conversation/document files at rest.

API tests cover cross-user history/RAG/attachments, foreign Room sockets and
cancellation, route restrictions, role escalation, disabled-account session
revocation, MFA replay/recovery and failed-factor vault isolation. These results
do not imply penetration-testing certification, OIDC support, resource sharing,
or real provider/plugin sandbox validation. Freeze and re-run the complete gates
on the exact deployment tree before enabling accounts on a live network.
