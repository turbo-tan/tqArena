# Library, scheduled prompts, Python and accounts

Open **Library** in the sidebar. It has Documents, Collections, Memory and Prompts. The
**This chat uses** card shows what the open chat or Room uses.
Opening the page never starts generation, embedding, a schedule or a plugin.

## Documents

Add a document with **Library > Documents > Add a document**, or with **+ > Document** in a chat: .txt, .md, .html, .docx or a
.pdf with text, up to 20 MB and 2,000 passages. A chat can have four. Short documents go to the model whole; from long ones it
gets the passages that fit the question. A number in the answer opens the passage.

- Documents go only to local models: this computer, private network addresses, `.local` and `.test` names. Online services are refused.
- **Settings > Documents** chooses the models that read documents: one for search by meaning, a second one to compare the search
  results of both, and one for labels. The labels come from a list that you can change. The **Document labels** add-in shows them.
- Only the owner can use documents.

## Collections

1. **New collection**, with a name. The default is local keyword retrieval (BM25),
   requiring neither an embedding model nor an external vector database.
2. **Add a document**: UTF-8 text/code or a searchable PDF, or paste the text. Indexing
   creates overlapping chunks and a SHA256 content identity. Duplicate text in
   one collection is rejected. Scanned PDFs need OCR/extraction before indexing.
3. **Search this collection** shows the passages a question would find.
4. **Change** on the card This chat uses, tick the collections and Save. Only these collections are
   retrieved for subsequent messages in that conversation. Other chats/Rooms do
   not inherit the selection. In either composer, **+ > Saved knowledge** opens
   the same dialog. Arena retrieves sources for local engines.
5. Answers are instructed to cite [K1] links pointing to authenticated original
   chunks. Select a citation to read the exact passage without leaving the
   conversation. The same dialog lists the passages used in the last answers. Source
   presence is not a guarantee that a model's answer is correct or well-cited.

Optional semantic search: choose a configured OpenAI-compatible provider and an
embedding model when creating a collection. Its /embeddings endpoint receives
chunk text at indexing time and queries at search time. Responses require finite,
nonzero vectors, unique input indices and consistent dimensions. BM25 and cosine
rankings combine by reciprocal-rank fusion. This is an explicitly configured
provider, not a bundled model or a claim of measured retrieval quality. An endpoint
or embedding-dimension change requires a newly indexed collection.

Bounds: 100 collections, 512 documents, 10000 chunks, 400000 characters/document,
20 MiB upload, up to eight collections per conversation and up to 12 search hits.
Generation uses six hits. Indexing a document replaces no existing document;
failed provider responses do not leave a partially indexed document.

Deleting a collection/document removes its index from future retrieval. Existing
answers and saved retrieval traces can contain quotations; deleting a chat also
removes its context binding, organisation, retrieval traces and task notifications.
Knowledge and conversation contents live in the private DuckDB data directory;
the configuration vault does not encrypt conversation/document storage.

## Memory, folders and prompts

Memory is manually added, editable/deletable and optionally disabled. It is
included only when **Use my memory** is on for the conversation.
No model silently learns or writes memory from chat history. Treat remembered
facts as user data, not permission to invoke a tool or change a security policy.

**All chats** has folders, tags, pins and a filter (menu of a chat, **Folder and tags**).
Prompts support {{variable}} fields; **Use** asks for them and fills the chat or
Room composer without sending it. No template code is evaluated.

## Isolated Python

Switch on **Python sandbox** in Add-ins and choose **Open**.

Python requires Docker and TQ_ARENA_CODE_IMAGE pointing to an existing trusted
local image containing python3. The default is unavailable. The image is never
pulled automatically. A disposable container has no network or host mounts,
read-only root, unprivileged UID, dropped capabilities, no-new-privileges,
256 MiB memory/one CPU/32 processes, bounded tmpfs, 20 seconds and 64 KiB output.
Arena's own Python never executes submitted code. Deployments without Docker can
still use normal chat, RAG and the other features. A real container gate
is required before enabling this on a production host.

## Scheduled prompts

Switch on **Scheduled prompts** in Add-ins and choose **Open**.

Schedules are paused by default. Creation never runs a request. An unlocked
configured vault is required to enable/run a schedule. Recurrence is 5 minutes
to 7 days, with a bounded output budget. Only one schedule runs at a time and it
yields to active chat/Room replies. Provider charges can apply to enabled work.

Each execution saves a normal conversation and a task notification. Pause/stop
cancels current work and disables recurrence. Interrupted work on recovery is
not blindly replayed. A failed execution is recorded; the next normal recurrence
is distinct from a retry. Scheduling works while the Arena process and vault are
available; it is not an external cron service. Scheduled prompts have no tools.

## Local accounts and account security

The owner can create member and viewer accounts in **Settings > Privacy and accounts**, granting
specific model connections, presets and tools and an output-token cap. Tools are
not granted automatically. Each account has a separate private conversation,
knowledge, memory and attachment store. Existing owner history remains in place.
Unknown administrator endpoints are denied to ordinary accounts by default.
Disabling an account revokes its sessions and cancels its in-flight replies.

The same page has two-step sign-in with an authenticator app, one-use recovery codes
and password changes for members. Enrollment requires the current password and a
valid authenticator code. Recovery codes are shown once: save them privately.
A password change requires the old password and second factor when enabled,
and revokes other sessions. The owner master password cannot currently be rotated
through this screen because it also encrypts stored inference credentials.

Passwords use independently salted scrypt. Authenticator seeds are encrypted
using the credential vault; recovery codes are stored as hashes. Failed factor
verification never leaves a usable primary-login session. Security verification
has per-account limits; this is not a substitute for a deployment rate-limiting
proxy. See team-access-design.md for scope and deployment limitations.

When accounts exist, the owner's unlocked service key remains only in process
memory so members can use explicitly granted engines after owner sign-out.
Owner Lock revokes all sessions and clears that key; a restart also clears it.
Members cannot unlock the service with their own passwords. An owner login is
required again. No extra plaintext vault key is persisted.

## Remaining phases and release limits

Do not expose an unconfigured vault or grant untrusted users the owner login.

Cross-account resource sharing, SSO/OIDC, native OpenAPI imports, reusable skill
bundles and versioned extension management remain pending gated phases. Image
editing, scanned-PDF rasterisation and model-invoked isolated Python are also
pending. Current optional Python execution is a manual action on its page.

Image request contract: https://developers.openai.com/api/reference/resources/images/methods/generate
