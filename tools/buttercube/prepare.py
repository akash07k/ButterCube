#!/usr/bin/env python3
"""Apply ButterCube's build-only changes to an upstream checkout."""

import argparse
from pathlib import Path


APP_ID = "io.github.akash07k.buttercube"
UPSTREAM_ID = "io.github.aaron_gh.sandfly"


def prepare(root: Path) -> None:
    changes: dict[Path, str] = {}

    def replace(path: str, old: str, new: str, count: int = 1) -> None:
        file = root / path
        text = changes[file] if file in changes else file.read_text(encoding="utf-8")
        found = text.count(old)
        if found != count:
            raise ValueError(f"{path}: expected {count} occurrences of {old!r}, found {found}")
        changes[file] = text.replace(old, new)

    replace("shared.gradle", f'sandflyApplicationId = "{UPSTREAM_ID}"',
            f'sandflyApplicationId = "{APP_ID}"')
    replace("build.gradle", "storeFile = sandflyKeystore",
            'storeFile = file(System.getenv("BUTTERCUBE_UPLOAD_KEYSTORE"))')
    replace("build.gradle", "storePassword = sandflyKeyPassword",
            'storePassword = System.getenv("BUTTERCUBE_UPLOAD_STORE_PASSWORD")')
    replace("build.gradle", 'keyAlias = "sandfly"',
            'keyAlias = System.getenv("BUTTERCUBE_UPLOAD_KEY_ALIAS")')
    replace("build.gradle", "keyPassword = sandflyKeyPassword",
            'keyPassword = System.getenv("BUTTERCUBE_UPLOAD_KEY_PASSWORD")')
    replace("version.gradle",
            "gitCommitCount = commitCount.isInteger() ? Math.max(commitCount.toInteger(), 1) : 1",
            'gitCommitCount = System.getenv("BUTTERCUBE_BUILD_NUMBER").toInteger()')

    replace("addon/build.gradle", f'applicationId = "{UPSTREAM_ID}.addon"',
            f'applicationId = "{APP_ID}.addon"')
    replace("addon/build.gradle", 'keyAlias = "sandfly"',
            'keyAlias = System.getenv("BUTTERCUBE_APP_KEY_ALIAS")')
    replace("addon/build.gradle", "keyPassword = rootProject.sandflyKeyPassword",
            'keyPassword = System.getenv("BUTTERCUBE_APP_KEY_PASSWORD")')

    contract = "shizuku/api/src/main/java/io/github/aaron_gh/sandfly/addon/AddonContract.kt"
    for name, suffix in (("PACKAGE", ".addon"), ("PERMISSION", ".permission.ADDON"),
                         ("ACTION_BIND", ".addon.BIND")):
        replace(contract, f'const val {name} = "{UPSTREAM_ID}{suffix}"',
                f'const val {name} = "{APP_ID}{suffix}"')

    replace("src/play/AndroidManifest.xml", f'android:name="{UPSTREAM_ID}.addon"',
            f'android:name="{APP_ID}.addon"')
    replace("screenreader/src/play/AndroidManifest.xml", f'{UPSTREAM_ID}.permission.ADDON',
            f'{APP_ID}.permission.ADDON', count=2)
    replace("addon/src/main/AndroidManifest.xml", f'android:name="{UPSTREAM_ID}"',
            f'android:name="{APP_ID}"')
    replace("addon/src/main/AndroidManifest.xml", f'{UPSTREAM_ID}.permission.ADDON',
            f'{APP_ID}.permission.ADDON', count=2)
    replace("addon/src/main/AndroidManifest.xml", f'{UPSTREAM_ID}.addon.BIND',
            f'{APP_ID}.addon.BIND')
    replace("addon/src/main/java/io/github/aaron_gh/sandfly/addon/AddonActivity.kt",
            f'const val SANDFLY = "{UPSTREAM_ID}"', f'const val SANDFLY = "{APP_ID}"')
    updater = "addon/src/main/java/io/github/aaron_gh/sandfly/addon/AddonUpdater.kt"
    replace(updater, "https://api.github.com/repos/aaron-gh/SandFly/releases/latest",
            "https://api.github.com/repos/akash07k/ButterCube/releases/tags/buttercube-addon")
    replace(updater, '"sandfly-addon.apk"', '"buttercube-addon"')
    replace(updater, 'asset.optString("name") != APK_NAME',
            'asset.optString("name") != "$APK_NAME-${VERSION_BASE + build}.apk"')
    replace(updater,
            'val version = release.optString("tag_name").removePrefix("v").ifEmpty { build.toString() }',
            'val version = build.toString()')
    replace("screenreader/src/main/java/io/github/aaron_gh/sandfly/screenreader/migration/SettingsImporter.kt",
            "context.packageName == AppIdMove.OLD_PACKAGE || !isMainProcess(context)",
            "context.packageName != AppIdMove.NEW_PACKAGE || !isMainProcess(context)")
    replace("screenreader/src/main/java/io/github/aaron_gh/sandfly/screenreader/migration/AppIdHandOver.kt",
            "context.packageName == AppIdMove.OLD_PACKAGE",
            "context.packageName != AppIdMove.NEW_PACKAGE")
    replace("screenreader/src/main/res/values/strings.xml",
            '<string name="sandfly_title" translatable="false">SandFly</string>',
            '<string name="sandfly_title" translatable="false">ButterCube</string>')
    replace("addon/src/main/res/values/strings.xml", "SandFly", "ButterCube", count=8)

    for file, text in changes.items():
        file.write_text(text, encoding="utf-8", newline="\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream_checkout", type=Path)
    args = parser.parse_args()
    prepare(args.upstream_checkout)


if __name__ == "__main__":
    main()
