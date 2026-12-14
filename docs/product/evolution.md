# Atlas personal intelligence evolution

## Audit and decisions

Baseline: 38a3bde. Clean main checkout. Python stdlib HTTP server, SQLite conversations,
profile-scoped structured memory plus private Markdown vaults, OpenAI-compatible
Ollama/LM Studio/MLX and hosted adapters. Existing vanilla frontend has terminals,
files, Git, browser tabs, Hugging Face, MCP and agents. Preserve it at `/workspace`.
No React application, request authentication or cloud database existed at baseline.
Global profile selection is a local convenience, not authentication.

Build Personal and Memory in strict TypeScript/React using the existing esbuild
pipeline. Do not replace Python or introduce a second app server. The new personal
API uses authenticated request identities, independent conversations and explicit
memory saves. It never invokes the privileged agent loop or reads legacy vaults.
Legacy Workspace stays a trusted, loopback-only capability, gated by explicit local
browser approval. New accounts never inherit the legacy default profile.

Identity, provider configuration, account identity, retrieved context and tool
permissions remain separate. Local accounts use salted scrypt passwords and opaque
revocable sessions. Remote use requires HTTPS; provider keys stay on the server.
No public desktop pairing or cloud service is silently provisioned.

## Acceptance checks

- Two independent accounts cannot read or mutate each other's conversations,
  memories, context records or attachments, including guessed identifiers.
- Authenticated Personal cannot call Workspace endpoints or select another profile.
- Memory supports types, ownership, timestamps, source, confirmation, activity,
  project grouping, export, deletion and bounded retrieval. Contradictions are
  flagged for review rather than silently overwriting a fact.
- Context Lens shows only context actually sent to inference; deleted/disabled
  memories disappear from future retrieval and saved context snapshots.
- Temporary conversations never enter persistent storage.
- Streaming, cancellation, unavailable providers, drafts, responsive navigation,
  accessible dialogs, themes and reduced motion are verified locally.
- Build/typecheck and Python suite pass; visual checks at 375/390/768/1024/1440/1920.

## Boundaries

Same-server cross-device continuity is supported; independent server replication,
public desktop pairing, cloud backup and provider billing reconciliation require
additional infrastructure. Existing Workspace is a single-operator local interface,
not a hosted multi-user terminal service. Performance and inference claims require
observed evidence and will be recorded in verification.md.
