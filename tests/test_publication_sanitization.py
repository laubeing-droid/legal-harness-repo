from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "tools/verify/verify-publication-sanitization.py"
SPEC = importlib.util.spec_from_file_location("publication_sanitization", MODULE_PATH)
assert SPEC and SPEC.loader
publication_sanitization = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = publication_sanitization
SPEC.loader.exec_module(publication_sanitization)


class PublicationSanitizationTests(unittest.TestCase):
    def write(self, root: Path, relative: str, text: str) -> None:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_schema_fields_placeholders_and_invalid_fixtures_are_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            relative = "rules/example.json"
            self.write(
                root,
                relative,
                '{"api_key":"<HOST_SECRET>","contact":"qa@example.invalid"}\n',
            )
            self.assertEqual(
                publication_sanitization.scan_publication(root, [relative]),
                [],
            )

    def test_retired_path_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            relative = "scripts/hook-pre-agent.py"
            self.write(root, relative, "pass\n")
            findings = publication_sanitization.scan_publication(root, [relative])
            self.assertEqual({finding.kind for finding in findings}, {"forbidden_publication_path"})

    def test_private_values_are_classified_without_echoing_them(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            relative = "notes.txt"
            separator = chr(92)
            personal_path = separator.join(("C" + chr(58), "Users", "sample", "private.txt"))
            private_address = "192" + ".168.20.5"
            secret_key = "api" + "_key"
            secret_value = "live_" + "credential_123456"
            key_header = "-" * 5 + "BEGIN " + "PRIVATE KEY" + "-" * 5
            self.write(
                root,
                relative,
                "\n".join(
                    (
                        personal_path,
                        private_address,
                        f'{secret_key}="{secret_value}"',
                        key_header,
                    )
                ),
            )
            findings = publication_sanitization.scan_publication(root, [relative])
            self.assertEqual(
                {finding.kind for finding in findings},
                {
                    "personal_absolute_path",
                    "private_network_topology",
                    "plaintext_secret_assignment",
                    "private_key",
                },
            )

    def test_identifier_inside_sha256_is_not_personal_data(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            relative = "manifest.json"
            digest = "abcdef1381234567912345678901234567890123456789012345678901234567"
            self.write(root, relative, '{"sha256":"' + digest + '"}\n')
            self.assertEqual(
                publication_sanitization.scan_publication(root, [relative]),
                [],
            )

    def test_identifier_inside_git_object_id_is_not_personal_data(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            relative = "coverage.json"
            self.write(root, relative, '{"source_blob":"d32fa8dac24a88592a00f6ba14461173319b954b"}\n')
            self.assertEqual(publication_sanitization.scan_publication(root, [relative]), [])

    def test_unknown_binary_is_never_unconditionally_exempt(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            relative = "artifacts/legacy.db"
            path = root / relative
            path.parent.mkdir(parents=True)
            path.write_bytes(b"SQLite format 3\x00private")
            findings = publication_sanitization.scan_publication(root, [relative])
            self.assertEqual({finding.kind for finding in findings}, {"unexpected_binary"})

    def test_every_secret_candidate_on_one_line_is_examined(self) -> None:
        secret_field = "pass" + "word"
        secret_value = "real_" + "credential_123456"
        assignment_line = f'{{"api_key":"<HOST_SECRET>","{secret_field}":"{secret_value}"}}'
        assignment_findings = publication_sanitization.scan_line(
            "rules/example.json", 1, assignment_line,
        )
        self.assertIn(
            "plaintext_secret_assignment",
            {finding.kind for finding in assignment_findings},
        )

        credential_line = (
            "postgres://user:placeholder@example.invalid/db "
            + "postgres://user:"
            + secret_value
            + "@prod.invalid/db"
        )
        credential_findings = publication_sanitization.scan_line(
            "rules/example.json", 1, credential_line,
        )
        self.assertIn("credential_uri", {finding.kind for finding in credential_findings})

    def test_parenthesized_secret_is_not_a_placeholder(self) -> None:
        secret_field = "pass" + "word"
        secret_value = "real(pass)" + "credential_123456"
        findings = publication_sanitization.scan_line(
            "rules/example.json", 1, f'{secret_field}="{secret_value}"',
        )
        self.assertIn("plaintext_secret_assignment", {finding.kind for finding in findings})

    def test_private_key_variants_and_unc_paths_are_blocked(self) -> None:
        headers = [
            "-" * 5 + "BEGIN " + prefix + "PRIVATE KEY" + "-" * 5
            for prefix in ("", "RSA ", "EC ", "DSA ", "OPENSSH ")
        ]
        for header in headers:
            with self.subTest(header=header):
                findings = publication_sanitization.scan_line("notes.txt", 1, header)
                self.assertIn("private_key", {finding.kind for finding in findings})

        separator = chr(92)
        unc_path = separator * 2 + separator.join(("server", "share", "matter.docx"))
        extended_unc_path = separator * 2 + separator.join(("?", "UNC", "server", "share", "matter.docx"))
        for value in (unc_path, extended_unc_path):
            with self.subTest(path=value):
                findings = publication_sanitization.scan_line("notes.txt", 1, value)
                self.assertIn("personal_absolute_path", {finding.kind for finding in findings})

        named_pipe = separator * 2 + "." + separator + "pipe" + separator + "LegalHarnessHostBroker"
        findings = publication_sanitization.scan_line("rules/example.json", 1, named_pipe)
        self.assertNotIn("personal_absolute_path", {finding.kind for finding in findings})
        drive_path = separator.join(("C" + chr(58), "Users", "sample", "matter.docx"))
        for mixed_value in (named_pipe + " " + unc_path, named_pipe + " " + drive_path):
            with self.subTest(mixed_value=mixed_value):
                findings = publication_sanitization.scan_line("notes.txt", 1, mixed_value)
                self.assertIn("personal_absolute_path", {finding.kind for finding in findings})


if __name__ == "__main__":
    unittest.main()
