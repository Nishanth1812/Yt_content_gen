"""Security regressions for least-privilege tool scoping (Phase 1 finding).

The model must never get an implicit scope, a root parameter, access to
secret-shaped filenames, a reparse-point alias, a multiply linked file, or an
unbounded read of a contained file.
"""

import ctypes
import inspect
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from intelligence.tools import safe
from intelligence.tools.registry import tools_for
from intelligence.tools.safe import ToolAccessError, ToolScope

# Local on purpose: the test must fail (not error at import) before the fix.
MAX_READ_BYTES = 1024 * 1024


class ToolScopeSecurityTest(unittest.TestCase):
    def _scope(self) -> ToolScope:
        """An isolated, application-owned scope for one test."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "workspace"
        root.mkdir()
        return ToolScope(root)

    def _tool(
        self, name: str, agent_id: str = "research", scope: ToolScope | None = None
    ):
        return next(
            fn
            for fn in tools_for(agent_id, scope or self._scope())
            if fn.__name__ == name
        )

    def test_tools_for_requires_an_explicit_scope(self):
        """No model-visible tool may be built from an implicit/default root."""
        for agent_id in (
            "research",
            "strategy",
            "script",
            "creative_director",
            "video_editor",
            "qa",
        ):
            with self.subTest(agent_id=agent_id), self.assertRaises(ToolAccessError):
                tools_for(agent_id)
        with self.assertRaises(ToolAccessError):
            tools_for("research", None)
        self.assertFalse(hasattr(ToolScope, "default"))

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".env").write_text("SECRET=do-not-read", encoding="utf-8")
            previous = Path.cwd()
            try:
                os.chdir(tmp)
                with self.assertRaises(ToolAccessError):
                    tools_for("research")
            finally:
                os.chdir(previous)

    def test_no_predictable_fallback_root_helpers_remain(self):
        """The old temp-root fallback and its trust helpers are fully removed."""
        self.assertFalse(hasattr(safe, "_UNSCOPED_ROOT"))
        self.assertFalse(hasattr(safe, "_verified_private_directory"))

    def test_model_facing_tools_never_accept_a_root(self):
        for agent_id, name in (
            ("research", "read_cached_source"),
            ("research", "read_planning_report"),
            ("video_editor", "read_composition"),
            ("video_editor", "write_composition"),
        ):
            with self.subTest(agent_id=agent_id, tool_name=name):
                tool = self._tool(name, agent_id)
                params = inspect.signature(tool).parameters
                self.assertFalse(
                    any("root" in param.lower() for param in params),
                    f"{name} exposes a root parameter",
                )

    def test_absolute_traversal_and_symlink_escapes_remain_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "cache"
            root.mkdir()
            (base / "outside.txt").write_text("outside", encoding="utf-8")
            scope = ToolScope(root)

            for candidate in ("../outside.txt", str(base / "outside.txt")):
                with self.subTest(candidate=candidate), self.assertRaises(ToolAccessError):
                    scope.read_cached_source(candidate)

            link = root / "link.txt"
            try:
                link.symlink_to(base / "outside.txt")
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are unavailable on this platform")
            with self.assertRaises(ToolAccessError):
                scope.read_cached_source("link.txt")

    def test_secret_shaped_files_cannot_be_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scope = ToolScope(root)
            secret_names = (
                ".env",
                ".env.local",
                ".envrc",
                "config.env",
                "dotenv",
                "token.txt",
                "auth_token.json",
                "auth-token.txt",
                "tokens.json",
                "secret.txt",
                "secrets.json",
                ".secrets",
                "secret_key.txt",
                "client_secret.json",
                "api_key.txt",
                "apikey.txt",
                "apikeys.json",
                "api-keys.json",
                "private_key.pem",
                "private-keys.pem",
                "access_key.txt",
                "access-keys.json",
                "id_rsa",
                "id_ed25519",
                "credentials.json",
                "credential.txt",
                "password.txt",
                "passwords.txt",
                "passwd",
                "service-account.json",
                "service_account.txt",
                "serviceaccount.json",
                "service-account-key.json",
                "htpasswd",
                ".netrc",
                ".pgpass",
                ".npmrc",
                ".pypirc",
                "keystore.jks",
                "client.p12",
                "client.pfx",
                "auth.json",
                "server.pem",
                ".docker/config.json",
            )
            for name in secret_names:
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("sensitive", encoding="utf-8")
                with self.subTest(name=name), self.assertRaises(ToolAccessError):
                    scope.read_cached_source(name)

            # Boundary-sensitive names must stay readable (no substring match).
            for name in (
                "notes.txt",
                "keyboard.txt",
                "monkey.txt",
                "environment.txt",
                "key-moments.md",
                "key-points.md",
                "keys-to-success.md",
                "token-economy.md",
            ):
                (root / name).write_text("safe", encoding="utf-8")
                with self.subTest(name=name):
                    self.assertEqual(scope.read_cached_source(name), "safe")

    def test_windows_ads_colon_components_are_rejected(self):
        """An alternate data stream name is refused before any read."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scope = ToolScope(root)
            for candidate in ("notes.txt:secret", "sub:stream/notes.txt", "C:notes.txt"):
                with self.subTest(candidate=candidate):
                    with self.assertRaisesRegex(ToolAccessError, "alternate data stream"):
                        scope.read_cached_source(candidate)
            if os.name != "nt":
                # Make "file missing" an impossible explanation for the rejection.
                (root / "notes.txt:secret").write_text("sensitive", encoding="utf-8")
                with self.assertRaisesRegex(ToolAccessError, "alternate data stream"):
                    scope.read_cached_source("notes.txt:secret")

    def test_reparse_point_components_are_rejected(self):
        """Symlinks and Windows junctions are refused, including nested ones."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "workspace"
            root.mkdir()
            elsewhere = base / "elsewhere"
            elsewhere.mkdir()
            (elsewhere / "notes.txt").write_text("outside", encoding="utf-8")
            scope = ToolScope(root)

            link = root / "linked"
            symlink_checked = False
            try:
                link.symlink_to(elsewhere, target_is_directory=True)
            except (OSError, NotImplementedError):
                pass
            else:
                symlink_checked = True
                with self.assertRaisesRegex(ToolAccessError, "reparse"):
                    scope.read_cached_source("linked/notes.txt")

            junction_checked = False
            if os.name == "nt":
                junction = root / "junction"
                result = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(junction), str(elsewhere)],
                    capture_output=True,
                    text=True,
                )
                if result.returncode == 0:
                    junction_checked = True
                    with self.assertRaisesRegex(ToolAccessError, "reparse"):
                        scope.read_cached_source("junction/notes.txt")
                else:
                    self.skipTest(
                        f"junction creation unavailable: {result.stderr.strip()}"
                    )
            if not (symlink_checked or junction_checked):
                self.skipTest("no symlink or junction creation is available")

    def test_multiply_linked_files_cannot_be_read(self):
        """A hardlink alias cannot smuggle a secret past the canonical-name check."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scope = ToolScope(root)
            original = root / "notes.txt"
            original.write_text("safe", encoding="utf-8")
            try:
                os.link(original, root / "alias.txt")
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"hard links unavailable: {exc}")
            with self.assertRaisesRegex(ToolAccessError, "multiple links"):
                scope.read_cached_source("alias.txt")

            secret = root / ".env"
            secret.write_text("SECRET=do-not-read", encoding="utf-8")
            try:
                os.link(secret, root / "alias2.txt")
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"hard links unavailable: {exc}")
            with self.assertRaisesRegex(ToolAccessError, "multiple links"):
                scope.read_cached_source("alias2.txt")

    def test_oversized_source_read_is_rejected_before_loading(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scope = ToolScope(root)
            (root / "big.txt").write_bytes(b"a" * (MAX_READ_BYTES + 1))
            with self.assertRaises(ToolAccessError):
                scope.read_cached_source("big.txt")

            (root / "small.txt").write_text("ok", encoding="utf-8")
            self.assertEqual(scope.read_cached_source("small.txt"), "ok")
            (root / "at-limit.txt").write_bytes(b"x" * MAX_READ_BYTES)
            self.assertEqual(
                len(scope.read_cached_source("at-limit.txt")), MAX_READ_BYTES
            )

    def test_planning_report_and_composition_reads_are_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "workspace"
            planning = base / "planning"
            root.mkdir()
            planning.mkdir()
            scope = ToolScope(root, planning_root=planning)
            (planning / "large.json").write_bytes(
                b"{" + b" " * safe.MAX_PLANNING_REPORT_BYTES + b"}"
            )
            (root / "large.json").write_bytes(
                b"x" * (safe.MAX_COMPOSITION_BYTES + 1)
            )
            (planning / "at-limit.json").write_bytes(
                b"{}" + b" " * (safe.MAX_PLANNING_REPORT_BYTES - 2)
            )
            (root / "at-limit.json").write_bytes(
                b"x" * safe.MAX_COMPOSITION_BYTES
            )
            with self.assertRaisesRegex(ToolAccessError, "size limit"):
                scope.read_planning_report("large.json")
            with self.assertRaisesRegex(ToolAccessError, "size limit"):
                scope.read_composition("large.json", "v001")
            self.assertEqual(scope.read_planning_report("at-limit.json"), {})
            self.assertEqual(
                len(scope.read_composition("at-limit.json", "v001")),
                safe.MAX_COMPOSITION_BYTES,
            )

    def test_planning_report_rejects_secret_named_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scope = ToolScope(root, planning_root=root)
            (root / ".env").write_text('{"API_KEY":"secret"}', encoding="utf-8")
            with self.assertRaisesRegex(ToolAccessError, "secret-shaped"):
                scope.read_planning_report(".env")

    def test_bounded_read_helper_rejects_non_regular_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ToolAccessError, "regular file"):
                safe._read_bounded_text(Path(tmp), 16, "test")

    def test_secret_composition_target_is_not_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scope = ToolScope(root)
            target = root / ".env"
            target.write_text("SECRET=keep", encoding="utf-8")
            with self.assertRaises(ToolAccessError):
                scope.write_composition(".env", "SECRET=overwrite", "v002")
            self.assertEqual(target.read_text(encoding="utf-8"), "SECRET=keep")

    def _link_or_skip(self, target: Path, link: Path) -> None:
        try:
            link.symlink_to(target, target_is_directory=target.is_dir())
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks are unavailable on this platform: {exc}")

    def test_in_root_secret_symlink_is_not_readable(self):
        """A harmless-looking name cannot alias a secret file inside the root."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scope = ToolScope(root)
            (root / ".env").write_text("SECRET=do-not-read", encoding="utf-8")
            self._link_or_skip(root / ".env", root / "notes.txt")
            self.assertEqual((root / "notes.txt").resolve(), (root / ".env").resolve())
            with self.assertRaises(ToolAccessError):
                scope.read_cached_source("notes.txt")

    def test_dos_short_name_alias_of_secret_is_not_readable(self):
        """An 8.3 alias must not bypass the credential-name filter."""
        if os.name != "nt":
            self.skipTest("DOS 8.3 aliases are a Windows filesystem feature")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scope = ToolScope(root)
            target = root / "credentials.json"
            target.write_text("sensitive", encoding="utf-8")
            buffer = ctypes.create_unicode_buffer(1024)
            written = ctypes.windll.kernel32.GetShortPathNameW(
                str(target), buffer, len(buffer)
            )
            if not written or not buffer.value:
                self.skipTest("filesystem reports no short-name alias support")
            alias = Path(buffer.value).name
            if alias.lower() == target.name.lower():
                self.skipTest("filesystem reports no short-name alias support")
            self.assertEqual((root / alias).resolve(), target.resolve())
            self.assertNotIn("credential", alias.lower())
            with self.assertRaises(ToolAccessError):
                scope.read_cached_source(alias)


if __name__ == "__main__":
    unittest.main()
