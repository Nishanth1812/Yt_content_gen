# ClipNova Ingestion Scaffold Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a safe, authorization-gated ClipNova ingestion scaffold that accepts licensed local clips now and exposes stable interfaces for a future authorized provider.

**Architecture:** Keep ClipNova isolated under `pipeline/clipnova`. Immutable models and manifest validation form the rights boundary; providers only return validated source records; the staging service performs hashing, deduplication, and atomic copies. The existing Shorts pipeline remains the default path, while `--mode clipnova` runs the ingestion scaffold.

**Tech Stack:** Python 3.11+, dataclasses, pathlib, JSON, hashlib, unittest, existing argparse CLI.

## Global Constraints

- Do not fetch or scrape unverified third-party streamer URLs.
- Accept local files only when manifest rights metadata contains an allowed status, proof reference, attribution, and non-expired rights.
- Never construct shell commands from manifest values.
- Do not modify or delete source media.
- Preserve the existing default Shorts mode and dirty unrelated worktree changes.
- Network and provider tests must be fully offline.

---

### Task 1: Add ClipNova contracts and manifest validation

**Files:**
- Create: `pipeline/clipnova/__init__.py`
- Create: `pipeline/clipnova/models.py`
- Create: `pipeline/clipnova/manifest.py`
- Create: `tests/test_clipnova_manifest.py`

**Interfaces:**
- `ClipRights(status: str, license_name: str, proof_reference: str, attribution: str, expires_at: date | None)`.
- `ClipSource(clip_id: str, local_path: Path, creator: str, source_url: str, rights: ClipRights, game: str, title: str, tags: tuple[str, ...])`.
- `ManifestLoadResult(sources: tuple[ClipSource, ...], errors: tuple[str, ...])`.
- `load_manifest(path: Path, now: date | None = None) -> ManifestLoadResult`.

- [ ] **Step 1: Write failing tests** for a valid entry, missing rights proof, expired rights, duplicate IDs, unsupported extension, and invalid JSON root.
- [ ] **Step 2: Run the focused tests** with `python -m unittest tests.test_clipnova_manifest -v`; expect import failures before implementation.
- [ ] **Step 3: Implement typed dataclasses** with normalized strings, immutable tuples, and JSON date parsing.
- [ ] **Step 4: Implement `load_manifest`** so every invalid clip becomes an error and valid clips remain usable; reject an invalid top-level document with `ManifestError`.
- [ ] **Step 5: Re-run focused tests** and verify all validation cases pass.

### Task 2: Add provider interfaces and safe local provider

**Files:**
- Create: `pipeline/clipnova/providers/__init__.py`
- Create: `pipeline/clipnova/providers/base.py`
- Create: `pipeline/clipnova/providers/local.py`
- Create: `pipeline/clipnova/providers/authorized.py`
- Create: `tests/test_clipnova_providers.py`

**Interfaces:**
- `ClipProvider` protocol with `provider_name: str` and `iter_sources() -> Iterable[ClipSource]`.
- `LocalClipProvider(sources: Sequence[ClipSource], allowed_roots: Sequence[Path] = ())`.
- `AuthorizedProviderPlaceholder(provider_name: str = "authorized")`.
- `ProviderConfigurationError` for deliberately disabled provider behavior.

- [ ] **Step 1: Write tests** for local file acceptance, missing file rejection, path escape rejection when roots are configured, and the disabled provider's explicit error.
- [ ] **Step 2: Run focused provider tests** and verify they fail because the modules do not exist.
- [ ] **Step 3: Implement the protocol and local provider** without any network or subprocess calls.
- [ ] **Step 4: Implement the placeholder adapter** that raises `ProviderConfigurationError` explaining that authorized credentials/provider integration are required.
- [ ] **Step 5: Re-run focused provider tests** and verify they pass offline.

### Task 3: Add safe staging, hashing, and ingestion reports

**Files:**
- Create: `pipeline/clipnova/retrieval.py`
- Create: `pipeline/clipnova/runner.py`
- Create: `tests/test_clipnova_retrieval.py`

**Interfaces:**
- `StagedClip(clip: ClipSource, path: Path, sha256: str, bytes_copied: int, status: str)`.
- `ClipIngestionReport(accepted: tuple[StagedClip, ...], rejected: tuple[dict, ...], skipped: tuple[dict, ...])`.
- `stage_clip(source: ClipSource, destination_dir: Path, allowed_roots: Sequence[Path] = ()) -> StagedClip`.
- `run_ingestion(provider: ClipProvider, destination_dir: Path, allowed_roots: Sequence[Path] = ()) -> ClipIngestionReport`.
- `write_report(report: ClipIngestionReport, path: Path) -> None`.

- [ ] **Step 1: Write tests** for checksum creation, repeat staging deduplication, temporary-file cleanup after copy failure, and per-source rejection reporting.
- [ ] **Step 2: Run focused retrieval tests** and verify they fail.
- [ ] **Step 3: Implement bounded local staging** with a same-directory temporary file, `shutil.copyfileobj`, checksum verification, and `os.replace` promotion.
- [ ] **Step 4: Implement report serialization** with relative output paths where possible and no secrets.
- [ ] **Step 5: Re-run retrieval tests** and verify accepted/skipped/rejected behavior.

### Task 4: Wire ClipNova mode and directory layout into the CLI

**Files:**
- Modify: `run_pipeline.py:202-212` to add `--mode`, `--manifest`, and `--clipnova-input-root`.
- Modify: `core/config.py` to add stable ClipNova directory properties under `Content/ClipNova`.
- Create: `tests/test_clipnova_cli.py`

**Interfaces:**
- `run_clipnova(manifest_path: Path, content_root: Path, input_root: Path | None = None) -> int` in `run_pipeline.py`.
- CLI default remains `--mode shorts`; `--mode clipnova` requires `--manifest`.

- [ ] **Step 1: Write tests** for default Shorts argument behavior, missing ClipNova manifest error, and successful local ingestion setup with a temporary content root.
- [ ] **Step 2: Implement config directory properties** for `Incoming`, `Manifest`, `Working`, `Final Videos`, and `Rejected`.
- [ ] **Step 3: Implement `run_clipnova`** to load the manifest, use `LocalClipProvider`, stage accepted files, write `ingestion_report.json`, and return non-zero when no clips are accepted.
- [ ] **Step 4: Route `main()`** to ClipNova before the eight-stage Shorts flow and keep the existing flow untouched for the default mode.
- [ ] **Step 5: Run CLI tests** and verify both modes parse correctly.

### Task 5: Add sample manifest, documentation, and verification

**Files:**
- Create: `Content/ClipNova/Manifest/clips.example.json` only if the directory is inside the repository; otherwise create `examples/clipnova_manifest.json`.
- Modify: `README.md` with ClipNova setup and command examples.
- Create: `tests/test_clipnova_smoke.py`.

- [ ] **Step 1: Add an example manifest** using placeholder local paths and clearly marked authorization metadata; it must not point to real streamer content.
- [ ] **Step 2: Document the local workflow**, rejected-clip behavior, future provider boundary, and output report.
- [ ] **Step 3: Add a smoke test** that runs the complete offline ingestion path with a temporary sample file.
- [ ] **Step 4: Run `git diff --check` and the focused ClipNova test suite**.
- [ ] **Step 5: Review the diff** to confirm no secrets, network downloader, URL fetch, shell command, or unrelated edits were introduced.
