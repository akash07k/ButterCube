import shutil
import tempfile
import unittest
from pathlib import Path

from prepare import APP_ID, prepare


ROOT = Path(__file__).resolve().parents[2]
FILES = (
    "shared.gradle",
    "build.gradle",
    "addon/build.gradle",
    "shizuku/api/src/main/java/io/github/aaron_gh/sandfly/addon/AddonContract.kt",
    "src/play/AndroidManifest.xml",
    "screenreader/src/play/AndroidManifest.xml",
    "addon/src/main/AndroidManifest.xml",
    "addon/src/main/java/io/github/aaron_gh/sandfly/addon/AddonActivity.kt",
    "addon/src/main/java/io/github/aaron_gh/sandfly/addon/AddonUpdater.kt",
    "screenreader/src/main/res/values/strings.xml",
    "addon/src/main/res/values/strings.xml",
    "version.gradle",
    "screenreader/src/main/java/io/github/aaron_gh/sandfly/screenreader/migration/SettingsImporter.kt",
    "screenreader/src/main/java/io/github/aaron_gh/sandfly/screenreader/migration/AppIdHandOver.kt",
)


class PrepareTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in FILES:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)

    def test_build_ids_and_signing_are_consistent(self):
        prepare(self.root)
        self.assertIn(f'sandflyApplicationId = "{APP_ID}"',
                      (self.root / FILES[0]).read_text(encoding="utf-8"))
        contract = (self.root / FILES[3]).read_text(encoding="utf-8")
        self.assertIn(f'const val PACKAGE = "{APP_ID}.addon"', contract)
        self.assertIn(f'const val PERMISSION = "{APP_ID}.permission.ADDON"', contract)
        self.assertIn(f'const val ACTION_BIND = "{APP_ID}.addon.BIND"', contract)
        self.assertIn(f'applicationId = "{APP_ID}.addon"',
                      (self.root / FILES[2]).read_text(encoding="utf-8"))
        self.assertIn("BUTTERCUBE_UPLOAD_KEYSTORE",
                      (self.root / FILES[1]).read_text(encoding="utf-8"))
        self.assertIn("BUTTERCUBE_APP_KEY_ALIAS",
                      (self.root / FILES[2]).read_text(encoding="utf-8"))
        for name in FILES[4:7]:
            self.assertIn(APP_ID, (self.root / name).read_text(encoding="utf-8"))
        updater = (self.root / FILES[8]).read_text(encoding="utf-8")
        self.assertIn('"buttercube-addon"', updater)
        self.assertIn('"$APK_NAME-${VERSION_BASE + build}.apk"', updater)
        self.assertIn('val version = build.toString()', updater)
        self.assertIn(">ButterCube</string>",
                      (self.root / FILES[9]).read_text(encoding="utf-8"))
        self.assertIn('gitCommitCount = System.getenv("BUTTERCUBE_BUILD_NUMBER").toInteger()',
                      (self.root / "version.gradle").read_text(encoding="utf-8"))

    def test_sandfly_migration_does_not_run_for_buttercube(self):
        prepare(self.root)
        importer = (self.root / FILES[-2]).read_text(encoding="utf-8")
        handover = (self.root / FILES[-1]).read_text(encoding="utf-8")
        self.assertIn("context.packageName != AppIdMove.NEW_PACKAGE || !isMainProcess(context)",
                      importer)
        self.assertIn("context.packageName != AppIdMove.NEW_PACKAGE", handover)

    def test_upstream_change_fails_before_writing(self):
        original = (self.root / "shared.gradle").read_text(encoding="utf-8")
        target = self.root / "addon/src/main/res/values/strings.xml"
        target.write_text("changed upstream", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "expected 8 occurrences"):
            prepare(self.root)
        self.assertEqual(original, (self.root / "shared.gradle").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
