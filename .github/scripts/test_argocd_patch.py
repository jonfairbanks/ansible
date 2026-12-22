import unittest

from argocd_patch import select_patch


class PatchSelection(unittest.TestCase):
    def test_numeric_order_and_stable_releases(self):
        tags = ["v3.4.10", "v3.4.9", "v3.4.11-rc1", "v3.4.12+build", "v3.5.0", "v4.4.11"]
        self.assertEqual(select_patch("v3.4.2", tags), "v3.4.10")

    def test_no_downgrade_or_duplicate(self):
        for tags in ([], ["v3.4.1"], ["v3.4.2"], ["v3.40.3"]):
            self.assertEqual(select_patch("v3.4.2", tags), "v3.4.2")

    def test_follow_manually_updated_line(self):
        self.assertEqual(select_patch("v4.0.0", ["v3.4.20", "v4.0.1"]), "v4.0.1")
