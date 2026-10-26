# ClipNova Ingestion Scaffold Design

## Goal

Add a ClipNova mode that is ready for authorized gaming-clip ingestion without enabling retrieval of unverified third-party streamer footage. The mode must accept manually supplied or licensed files today and leave a stable provider interface for a future authorized API adapter.

## Boundaries

- Local files are accepted only when their manifest entry contains creator, source, license/permission, and attribution information.
- A missing, expired, or explicitly denied authorization record rejects the asset before media processing.
- The scaffold does not scrape pages, bypass access controls, resolve protected stream URLs, or download from arbitrary user-provided URLs.
- The future provider adapter receives the same validated request contract and must be explicitly enabled with an authorization-aware configuration.
- Existing PlotFlicks Shorts behavior remains unchanged unless `--mode clipnova` is selected.

## Architecture

`pipeline/clipnova/models.py` contains immutable data contracts. `manifest.py` parses and validates JSON. `providers/base.py` defines the provider boundary; `providers/local.py` implements the currently supported local source; `providers/authorized.py` is an explicit disabled adapter that raises a useful configuration error. `retrieval.py` handles safe staging, hashing, deduplication, and atomic promotion. `runner.py` coordinates ingestion and produces a machine-readable result for later editing stages.

The manifest is the rights boundary. It is loaded before any copy or download operation, and each asset must pass validation. Media is copied into a run-specific working directory using `pathlib` and a temporary file, then promoted atomically after checksum verification. No shell command is constructed from manifest data.

## Manifest contract

```json
{
  "version": 1,
  "clips": [
    {
      "clip_id": "creator-event-001",
      "local_path": "C:/licensed-clips/creator-event-001.mp4",
      "creator": "Creator name",
      "source_url": "https://example.com/original",
      "rights": {
        "status": "licensed",
        "license": "written_permission",
        "proof_reference": "permission-2026-001",
        "attribution": "Creator name",
        "expires_at": "2027-01-01"
      },
      "game": "Example Game",
      "title": " clutch finish",
      "tags": ["clutch", "reaction"]
    }
  ]
}
```

`rights.status` must be `licensed`, `owned`, or `authorized`. `proof_reference` and `attribution` are required. Expired rights are rejected. URLs are metadata only in the current implementation and are never fetched by the local provider.

## Data flow

1. CLI selects `clipnova` and resolves `Content/ClipNova` directories.
2. Manifest loader validates schema, paths, rights, file extensions, and duplicate clip IDs.
3. Local provider verifies each path is a regular file under an allowed configured input root or an explicitly supplied absolute file.
4. Retrieval service hashes the source, skips an identical staged asset, and atomically copies a new asset to `Working/<clip_id>.<suffix>`.
5. Runner writes an ingestion report containing accepted, skipped, and rejected records. Rejected records never enter downstream editing.
6. Later ClipNova highlight detection, captions, audio, and rendering can consume the accepted `ClipAsset` records without changing ingestion contracts.

## Error handling

- User-correctable manifest errors are reported per clip and summarized without a traceback.
- Missing files, unsupported extensions, path escapes, expired rights, duplicate IDs, and invalid statuses are rejected deterministically.
- A provider that is not enabled raises `ProviderConfigurationError` with the missing configuration name.
- Partial copies are removed on failure; the source is never modified.
- The CLI exits non-zero only when the manifest cannot be loaded or when no clips are accepted.

## Testing

Unit tests cover manifest validation, rights expiry, path checks, local staging, checksum deduplication, atomic failure cleanup, disabled provider behavior, and CLI argument parsing. Tests use temporary directories and never contact a network or a real creator service.

## Future authorized adapter

The future adapter will implement `ClipProvider` and be selected by a provider name. It must verify the configured account/token, restrict hosts to an explicit allowlist, persist the provider's authorization evidence into the manifest, enforce download byte/time limits, and use the same staging service. Adding it must not weaken the manifest gate or change the local provider.
