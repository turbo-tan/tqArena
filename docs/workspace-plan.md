# Arena workspace expansion

Plan (2026-10-19) to close the identified Open WebUI feature gaps.

P0: integrate credential-transfer / proposal-secret / benchmark escaping fixes.
P1: knowledge collections, document indexing, local BM25 retrieval and optional
configured embeddings with hybrid rank fusion; source links; explicit Chat/Room
context selection; editable opt-in memory; folders/tags/pins; prompt templates.
P2: browser dictation/read-aloud, configured image generation, optional OCR and
isolated code execution. Missing runtimes/providers must be shown as unavailable,
never simulated. Code must not execute in the Arena host's Python process.
P3: explicit opt-in scheduled prompts, durable status/output and interruption
handling. No paid calls on creation or retries after unknown execution status.
P4: team accounts, per-user histories/knowledge/tool permissions, SSO and MFA.
This needs principal-scoped persistence and vault/session changes throughout the
app; do not expose a login page that still shares owner data or tool authority.
P5: native reusable skills, OpenAPI import, extension versioning and permission
review. Retain existing MCP transports and provider/connector contracts.

Each phase needs backend contracts and actual browser workflows with disposable
data. Authentication, CSRF and source escaping are mandatory. Migrate/deploy only
in coordination with the current live owner. Never test against owner data.

Initial RAG storage uses existing ConversationStore control-record methods and
DuckDB transactions per document, with explicit collection/document/chunk bounds.
No external vector database or embedding-model download is required. A collection
can optionally choose an existing OpenAI-compatible embedding endpoint/model;
indexing then sends its text to that explicitly selected provider. Local keyword
retrieval remains usable offline. Citations identify original document chunks.
Collection deletion excludes its documents from future retrieval immediately;
previously generated answers can still contain quotations. Memory is manually
managed, per-conversation opt-in, and is never learned silently from chat.
