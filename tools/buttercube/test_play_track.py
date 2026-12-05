import unittest
from pathlib import Path

from play_track import upload_needed


def release(code, status="completed"):
    return {"versionCodes": [str(code)], "status": status}


class PlayTrackTest(unittest.TestCase):
    def test_workflow_checks_and_uploads_to_closed_track(self):
        workflow = (Path(__file__).resolve().parents[2] / ".github" / "workflows" /
                    "buttercube.yml").read_text(encoding="utf-8")
        self.assertIn("PLAY_TRACK: alpha", workflow)
        self.assertIn('$api/$edit/tracks/$PLAY_TRACK"', workflow)
        self.assertIn("track: ${{ env.PLAY_TRACK }}", workflow)

    def test_new_and_existing_version(self):
        self.assertTrue(upload_needed({"releases": [release(100)]}, 101))
        with self.assertRaisesRegex(ValueError, "already exists"):
            upload_needed({"releases": [release(101)]}, 101)

    def test_newer_version_cannot_be_hidden_by_matching_release(self):
        track = {"releases": [release(101), release(102)]}
        with self.assertRaisesRegex(ValueError, "newer"):
            upload_needed(track, 101)

    def test_draft_does_not_count_as_published(self):
        with self.assertRaisesRegex(ValueError, "already exists"):
            upload_needed({"releases": [release(101, "draft")]}, 101)


if __name__ == "__main__":
    unittest.main()
