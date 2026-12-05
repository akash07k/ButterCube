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
    "settings.gradle",
    "shizuku/service/build.gradle",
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
        self.assertIn("rootProject.name = 'buttercube'",
                      (self.root / "settings.gradle").read_text(encoding="utf-8"))
        self.assertIn('abiFilters "arm64-v8a"', (self.root / FILES[0]).read_text(encoding="utf-8"))
        self.assertNotIn('abiFilters "armeabi-v7a"', (self.root / FILES[0]).read_text(encoding="utf-8"))
        build = (self.root / FILES[1]).read_text(encoding="utf-8")
        self.assertIn('include "arm64-v8a"\n', build)
        self.assertIn("enable = false", build)
        self.assertIn("universalApk = false", build)
        for name in ("addon/build.gradle", "shizuku/service/build.gradle"):
            self.assertIn('ndk { abiFilters "arm64-v8a" }',
                          (self.root / name).read_text(encoding="utf-8"))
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
        self.assertIn('.firstOrNull { it.startsWith("version: ") }', updater)
        self.assertIn('?: build.toString()', updater)
        self.assertIn(">ButterCube</string>",
                      (self.root / FILES[9]).read_text(encoding="utf-8"))
        self.assertIn('gitCommitCount = System.getenv("BUTTERCUBE_BUILD_NUMBER").toInteger()',
                      (self.root / "version.gradle").read_text(encoding="utf-8"))
        self.assertIn('sandflyVersionName = System.getenv("BUTTERCUBE_VERSION_NAME") ?:',
                      (self.root / "version.gradle").read_text(encoding="utf-8"))

    def test_sandfly_migration_does_not_run_for_buttercube(self):
        prepare(self.root)
        importer = (self.root / FILES[-2]).read_text(encoding="utf-8")
        handover = (self.root / FILES[-1]).read_text(encoding="utf-8")
        self.assertIn("context.packageName != AppIdMove.NEW_PACKAGE || !isMainProcess(context)",
                      importer)
        self.assertIn("context.packageName != AppIdMove.NEW_PACKAGE", handover)

    def test_brands_visible_resources_without_changing_identifiers(self):
        target = self.root / "screenreader/src/main/res/values-fr/strings.xml"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            """<?xml version="1.0" encoding="utf-8"?>
<resources xmlns:xliff="urn:oasis:names:tc:xliff:document:1.2">
  <!-- SandFly's name stays in comments. -->
  <string name="SandFly_label">Bienvenue SandFly et SandFly!</string>
  <string name="formatted"><b>SandFly</b> <xliff:g id="SandFly">%1$s</xliff:g></string>
  <string name="link"><![CDATA[<a href="https://example.com/SandFly?a=1&amp;x=SandFly">SandFly</a>]]></string>
  <string name="html"><![CDATA[<span title="1 > SandFly">SandFly</span>]]></string>
  <string name="text_link">SandFly https://example.com/?a=1&amp;x=SandFly</string>
  <string name="ref">@string/SandFly_label</string>
  <string name="technical" translatable="false">SandFly</string>
  <string name="typo_correction_typo_example" translatable="false">SandFly</string>
  <string-array name="choices"><item>SandFly menu</item></string-array>
  <plurals name="items"><item quantity="one">SandFly item</item></plurals>
</resources>
""", encoding="utf-8")
        prepare(self.root)
        text = target.read_text(encoding="utf-8")
        self.assertIn("<!-- SandFly's name stays in comments. -->", text)
        self.assertIn('name="SandFly_label">Bienvenue ButterCube et ButterCube!', text)
        self.assertIn('<b>ButterCube</b> <xliff:g id="SandFly">%1$s</xliff:g>', text)
        self.assertIn('href="https://example.com/SandFly?a=1&amp;x=SandFly">ButterCube</a>', text)
        self.assertIn('<span title="1 > SandFly">ButterCube</span>', text)
        self.assertIn('ButterCube https://example.com/?a=1&amp;x=SandFly', text)
        self.assertIn('name="ref">@string/SandFly_label', text)
        self.assertIn('name="technical" translatable="false">SandFly', text)
        self.assertIn('name="typo_correction_typo_example" translatable="false">ButterCube', text)
        self.assertIn('<item>ButterCube menu</item>', text)
        self.assertIn('<item quantity="one">ButterCube item</item>', text)

    def test_brands_translated_addon_and_other_resource_files(self):
        files = (
            "addon/src/main/res/values-fr/strings.xml",
            "braille/brailledisplay/src/phone/res/values/strings.xml",
        )
        for name in files:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        prepare(self.root)
        for name in files:
            text = (self.root / name).read_text(encoding="utf-8")
            self.assertIn("ButterCube", text, name)

    def test_invalid_resource_fails_before_writing(self):
        original = (self.root / "shared.gradle").read_text(encoding="utf-8")
        target = self.root / "addon/src/main/res/values-fr/strings.xml"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("<resources><string>SandFly", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "strings.xml"):
            prepare(self.root)
        self.assertEqual(original, (self.root / "shared.gradle").read_text(encoding="utf-8"))

    def test_upstream_change_fails_before_writing(self):
        original = (self.root / "shared.gradle").read_text(encoding="utf-8")
        target = self.root / FILES[-1]
        target.write_text("changed upstream", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "expected 1 occurrences"):
            prepare(self.root)
        self.assertEqual(original, (self.root / "shared.gradle").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
