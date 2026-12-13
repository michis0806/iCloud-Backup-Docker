import unittest

from pyicloud_release import prepare_release


PREVIOUS_RELEASE = "## [1.2.9] - 2026-01-01\n\n- Previous release.\n"
CHANGELOG = "# Changelog\n\n## [Unreleased]\n\n" + PREVIOUS_RELEASE


class PrepareReleaseTests(unittest.TestCase):
    def test_increments_patch_and_adds_release_entry(self):
        tag, changelog = prepare_release(CHANGELOG, "v1.2.9", "2026.11.3", "2026-12-06")

        self.assertEqual(tag, "v1.2.10")
        self.assertTrue(changelog.startswith("# Changelog\n\n## [Unreleased]\n\n## [1.2.10] - 2026-12-06\n"))
        self.assertIn("### Changed\n- Updated pyicloud to **2026.11.3**. [Changes in pyicloud]", changelog)
        self.assertTrue(changelog.endswith(PREVIOUS_RELEASE))

    def test_preserves_and_promotes_unreleased_entries(self):
        pending = "### Fixed\n- Pending fix.\n\n### Changed\n- Pending change.\n\n"
        source = CHANGELOG.replace(PREVIOUS_RELEASE, pending + PREVIOUS_RELEASE)

        _, changelog = prepare_release(source, "v1.2.9", "2026.11.3", "2026-12-06")

        self.assertEqual(changelog.count("## [Unreleased]"), 1)
        self.assertEqual(changelog.count("### Changed"), 1)
        self.assertIn("### Fixed\n- Pending fix.", changelog)
        self.assertIn("- Pending change.", changelog)

    def test_rejects_nonstable_tag(self):
        for tag in ("1.2.9", "v1.2", "v1.2.9-rc.1"):
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError, "stable version tag"):
                prepare_release(CHANGELOG, tag, "2026.11.3", "2026-12-06")

    def test_rejects_duplicate_release(self):
        source = CHANGELOG.replace("1.2.9", "1.2.10")
        with self.assertRaisesRegex(ValueError, "already contains 1.2.10"):
            prepare_release(source, "v1.2.9", "2026.11.3", "2026-12-06")

    def test_requires_unreleased_section_and_previous_release(self):
        for source in (PREVIOUS_RELEASE, "# Changelog\n\n## [Unreleased]\n"):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "Unreleased section"):
                prepare_release(source, "v1.2.9", "2026.11.3", "2026-12-06")
