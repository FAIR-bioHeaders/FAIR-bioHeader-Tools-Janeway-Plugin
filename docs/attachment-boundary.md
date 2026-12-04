# Host-owned attachment boundary (local slice)

This repository's local Janeway slice used to assume that `source_path` was
always server-controlled. That assumption was **not enforced**: a submission
value carried a filesystem path, and the plugin opened it. This document
describes the boundary that replaced the assumption, and the integration gate
that remains.

## The rule

A submission value never names a filesystem location. A connected file, a
detached metadata document and a context file are addressed by an opaque
**storage reference**. The host-owned store resolves the reference server-side
to bytes inside a server-controlled root.

| Submission field | Meaning |
| --- | --- |
| `attachment_owner` | The server-generated namespace token of the submission's attachments. It is produced by the store, never by a form value. |
| `source_attachment_ref` | The reference of the connected file. |
| `metadata_attachment_ref` | The reference of the detached metadata document. |
| `context_attachment_ref` | The reference of the context file. |

The byte identity (`sha256`, size) is captured **from the store** when the
submission is created, not from the submission values, so a submission cannot
claim bytes it did not attach. The resolved path is never rendered and never
returned to a client.

The submission model keeps no path for a local connected file: it stores the
reference and the identity. One path column remains, `source_path`, and it
holds only the host-managed capture locator of an *externally selected* file
(the #16 slice): the plugin writes it when it captures the selected bytes, and
no submission value can set it. The local connected-file route never reads
it.

## The store contract

`src/fair_bioheaders_janeway/routes/storage.py` defines the seam a host
implements:

```python
class AttachmentStore(abc.ABC):
    def new_owner(self) -> str: ...
    def register(self, *, owner, reference, actor_id, upload_path,
                 filename=None, media_type="") -> Attachment: ...
    def resolve(self, *, owner, reference,
                expected_sha256=None, expected_size_bytes=None) -> Attachment: ...
```

- `register` is the **host's ingestion step**: it takes the bytes the host
  received (an uploaded file) and records them under a reference. The plugin
  never calls it with a value from a form.
- `resolve` is the **plugin's only way to reach those bytes**. It is
  server-side and it is the only place where a path exists.
- `new_owner` mints the namespace token. It is a random server value, so no
  submission value can choose the namespace it reads from.

The bundled `LocalAttachmentStore` is a filesystem adapter for the local slice:
it keeps attachments under `FHJ_ATTACHMENT_ROOT`, one directory per owner, and
records the registration (filename, media type, registering account, digest,
size) in a per-namespace manifest. The manifest lives in its own `.store`
sub-directory, and its name is refused as an attachment reference, so a
reference can never reach it (including through a case variant on a
case-insensitive filesystem). Two references that differ only in case are
refused as well, because they would share one file there. A deployment plugs
its own adapter in with `FHJ_ATTACHMENT_STORE` (a dotted path to a callable
returning a store).

The registering account is required: an attachment without one could not be
authorized later, so the store refuses to record it.

| Setting | Meaning |
| --- | --- |
| `FHJ_ATTACHMENT_ROOT` | Root directory of the bundled local adapter. If it is unset, no local attachment is available and the connected-file route fails closed with an accurate message. |
| `FHJ_ATTACHMENT_STORE` | Dotted path to a host store factory. Takes precedence over the local adapter. |
| `FHJ_ATTACHMENT_MAX_BYTES` | Maximum size of one ingested attachment (default 64 MiB). |

## What the boundary enforces

| Threat | Enforcement | Test |
| --- | --- | --- |
| Path traversal (`../../etc/passwd`, `..`, nested paths) | A reference is a single path component with a conservative character set; separators, traversal segments, absolute paths, NUL bytes and hidden names cannot satisfy it. | `test_traversal_reference_is_refused`, `test_absolute_path_reference_is_refused`, `test_reference_charset_is_enforced_by_the_store` |
| Absolute-path injection | Same charset rule; a reference is never used as a path. | `test_absolute_path_reference_is_refused` |
| Escaping symlinks | The namespace directory and the attachment file must not be symlinks, and the resolved real path must stay inside the namespace after symlink resolution. | `test_symlinked_attachment_is_refused`, `test_symlinked_namespace_is_refused` |
| Cross-submission access | Every resolution is scoped to the submission's owner namespace, and the registration records the host identity of the submission, so a reference used for a different submission is refused. | `test_cross_submission_reference_is_refused`, `test_another_submission_cannot_use_the_namespace` |
| Unauthorized attachment access | The account that ingested an attachment may attach it; any other account needs the verification-management permission, which the host maps to its editorial roles. | `test_attachment_of_another_account_is_refused`, `test_manager_may_attach_another_accounts_attachment` |
| A replaced attachment keeping stale verification or approval | The submission stays bound to the bytes it captured. Replacing the stored bytes makes the store refuse the captured identity, the dispatch record `stale`, the approval `fail` and the badge invalidated. | `test_replaced_attachment_is_stale_and_blocks_approval`, `test_replaced_attachment_is_refused_by_the_store` |
| Missing files and storage failures reported accurately | A missing attachment, a refused reference, an unavailable store and an unreadable file are distinct, recorded states with plain messages; no path is disclosed and no traceback reaches the client. | `test_missing_attachment_is_reported_accurately`, `test_unavailable_store_is_reported_accurately` |
| The manifest being reachable as an attachment | The manifest lives in its own `.store` sub-directory and its name (case-insensitively) is refused as a reference. | `test_manifest_name_is_refused_as_a_reference` |
| A case-colliding reference serving another attachment's bytes | Two references that differ only in case are refused at registration. | `test_case_colliding_reference_is_refused` |
| An attachment without a registering account | The store refuses to record one, and the authorization fails closed without a registering account or an actor identity. | `test_attachment_without_a_registering_account_is_refused` |
| A server path reaching a record, a message or a page | The paths are removed from the recorded worker result and from every message bound to a record; the page never renders one. | `test_recorded_verification_result_carries_no_server_path`, `test_unreadable_attachment_reports_no_server_path`, `test_rendered_page_discloses_no_server_path`, `test_refused_reference_message_discloses_no_path` |
| A replacement moving the submission out of its namespace | The submission's namespace is immutable; a replacement belongs to the namespace the submission already owns, so its other attachments stay resolvable. | `test_namespace_is_immutable_and_media_type_follows_the_store` |
| Disabling a route preserving existing attachments | Disabling a route marks the submission, it does not delete the submission or its attachment, and the attachment still resolves. | `test_route_disabled_preserves_existing_attachments` |
| A lost registration from concurrent ingestion | The manifest read-modify-write is serialized per namespace with a lock file. | `LocalAttachmentStore.register` |
| A verification that cannot infer the carrier format | The worker receives a staged copy that keeps the suffix the host recorded, so the shared report can infer the format; the store path never leaves the server. | `test_extensionless_reference_still_verifies` |
| A legacy row keeping evidence for a dropped locator | The migration invalidates the verification, approval, table/download and badge evidence of a row whose path locator it drops. | `test_the_migration_invalidates_the_evidence_of_a_legacy_row` |

The bytes themselves are preserved: the store copies the host's bytes into the
store and serves exactly those bytes back.

## The remaining integration gate

This is a **local adapter with a documented contract**, not a production
storage integration.

- A Janeway deployment must provide the store: the plugin's own adapter keeps
  bytes on the local filesystem, which is appropriate for the local slice and
  for the CI demo, but a deployment's file storage, retention, access control
  and backup policy belong to the host.
- The plugin still requires the host to supply the object and revision identity
  of an attachment (`source_object_id`, `source_revision_id`) and to map the
  plugin's permission codenames to its roles.
- The external-data route (#16, owned by Veronica) is **not** implemented here.
  The #16 slice that landed on `main` captures the selected bytes into a
  host-managed capture directory and keeps that locator in `source_path`; it
  is host-written and host-controlled, not a submission value. Folding that
  capture into the attachment store as well would give both routes one
  boundary; that is a follow-up for the #16 owner, not a change made here.
- Nothing here is evidence of production compatibility, Q3b acceptance, a
  release or a deployment.

Agent: MiniMax M3.1 Flash (minimax-m3.1-flash, opencode-go) | Family: MiniMax
