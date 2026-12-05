#!/usr/bin/env python3
"""Apply ButterCube's build-only changes to an upstream checkout."""

import argparse
import re
from bisect import bisect_right
from pathlib import Path
from xml.parsers import expat


APP_ID = "io.github.akash07k.buttercube"
UPSTREAM_ID = "io.github.aaron_gh.sandfly"

VISIBLE_NONTRANSLATABLE = {
    "sandfly_title",
    "typo_correction_typo_example",
    "ai_provider_sandfly_pro",
}
PROTECTED_XML = re.compile(
    rb'<!--[\s\S]*?-->|<!\[CDATA\[|\]\]>|<(?:"[^"]*"|\'[^\']*\'|[^\'">])*>'
    rb'|https?://[^\s<>"\']+|[@?][\w.:/+-]+'
)


def brand_resource(data: bytes) -> bytes:
    if b"SandFly" not in data:
        return data

    protected = [(match.start(), match.end()) for match in PROTECTED_XML.finditer(data)]
    starts = [start for start, _ in protected]
    parser = expat.ParserCreate()
    stack: list[tuple[str, dict[str, str]]] = []
    positions: list[int] = []

    def start(name: str, attrs: dict[str, str]) -> None:
        stack.append((name, attrs))

    def end(name: str) -> None:
        stack.pop()

    def text(value: str) -> None:
        if "SandFly" not in value or len(stack) < 2 or stack[0][0] != "resources":
            return
        kind, attrs = stack[1]
        if kind not in ("string", "string-array", "plurals"):
            return
        if attrs.get("translatable") == "false" and attrs.get("name") not in VISIBLE_NONTRANSLATABLE:
            return
        encoded = value.encode("utf-8")
        start_index = parser.CurrentByteIndex
        if data[start_index:start_index + len(encoded)] != encoded:
            raise ValueError("Cannot safely locate resource text in XML")
        for match in re.finditer(b"SandFly", encoded):
            position = start_index + match.start()
            protected_index = bisect_right(starts, position) - 1
            if protected_index < 0 or position >= protected[protected_index][1]:
                positions.append(position)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = text
    parser.Parse(data, True)

    output: list[bytes] = []
    previous = 0
    for position in positions:
        output.extend((data[previous:position], b"ButterCube"))
        previous = position + len(b"SandFly")
    output.append(data[previous:])
    return b"".join(output)


def prepare(root: Path) -> None:
    changes: dict[Path, str] = {}

    def replace(path: str, old: str, new: str, count: int = 1) -> None:
        file = root / path
        text = changes[file] if file in changes else file.read_text(encoding="utf-8")
        found = text.count(old)
        if found != count:
            raise ValueError(f"{path}: expected {count} occurrences of {old!r}, found {found}")
        changes[file] = text.replace(old, new)

    replace("settings.gradle", "rootProject.name = 'sandfly'", "rootProject.name = 'buttercube'")
    replace("shared.gradle", f'sandflyApplicationId = "{UPSTREAM_ID}"',
            f'sandflyApplicationId = "{APP_ID}"')
    replace("shared.gradle", 'abiFilters "armeabi-v7a", "arm64-v8a", "x86_64"',
            'abiFilters "arm64-v8a"')
    replace("build.gradle", 'include "arm64-v8a", "armeabi-v7a", "x86_64"',
            'include "arm64-v8a"')
    replace("build.gradle", "            enable = true", "            enable = false")
    replace("build.gradle", "universalApk = true", "universalApk = false")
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
    replace("version.gradle",
            'sandflyVersionName = sandflyVersion + (providers.gradleProperty("sandfly.release").getOrElse("false") == "true" ? "" : "-dev")',
            'sandflyVersionName = System.getenv("BUTTERCUBE_VERSION_NAME") ?: '
            '(sandflyVersion + (providers.gradleProperty("sandfly.release").getOrElse("false") == "true" ? "" : "-dev"))')

    replace("addon/build.gradle", f'applicationId = "{UPSTREAM_ID}.addon"',
            f'applicationId = "{APP_ID}.addon"')
    for path in ("addon/build.gradle", "shizuku/service/build.gradle"):
        replace(path, "        minSdk = 26",
                '        minSdk = 26\n        ndk { abiFilters "arm64-v8a" }')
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
            'val version = release.optString("body").lineSequence()\n'
            '        .firstOrNull { it.startsWith("version: ") }?.removePrefix("version: ")\n'
            '        ?.takeIf { it.isNotBlank() } ?: build.toString()')
    replace("screenreader/src/main/java/io/github/aaron_gh/sandfly/screenreader/migration/SettingsImporter.kt",
            "context.packageName == AppIdMove.OLD_PACKAGE || !isMainProcess(context)",
            "context.packageName != AppIdMove.NEW_PACKAGE || !isMainProcess(context)")
    replace("screenreader/src/main/java/io/github/aaron_gh/sandfly/screenreader/migration/AppIdHandOver.kt",
            "context.packageName == AppIdMove.OLD_PACKAGE",
            "context.packageName != AppIdMove.NEW_PACKAGE")
    replace("screenreader/src/main/res/values/strings.xml",
            '<string name="sandfly_title" translatable="false">SandFly</string>',
            '<string name="sandfly_title" translatable="false">ButterCube</string>')
    resource_changes: dict[Path, bytes] = {}
    for file in root.glob("**/src/*/res/values*/*.xml"):
        data = changes[file].encode("utf-8") if file in changes else file.read_bytes()
        try:
            branded = brand_resource(data)
        except (expat.ExpatError, ValueError) as error:
            raise ValueError(f"{file}: {error}") from error
        if branded != data:
            resource_changes[file] = branded

    for file, text in changes.items():
        if file not in resource_changes:
            file.write_text(text, encoding="utf-8", newline="\n")
    for file, data in resource_changes.items():
        file.write_bytes(data)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream_checkout", type=Path)
    args = parser.parse_args()
    prepare(args.upstream_checkout)


if __name__ == "__main__":
    main()
