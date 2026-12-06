#!/usr/bin/env python3
"""Build locally signed ButterCube artifacts without modifying the checkout."""

import getpass
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

from prepare import APP_ID, prepare
from release import MAX_VERSION_CODE, VERSION_BASE


ROOT = Path(__file__).resolve().parents[2]


def version_code(text: str) -> int:
    if not re.fullmatch(r"[0-9]+", text):
        raise ValueError("Version code must be a whole number.")
    code = int(text)
    if not VERSION_BASE < code <= MAX_VERSION_CODE:
        raise ValueError(f"Version code must be between {VERSION_BASE + 1} and {MAX_VERSION_CODE}.")
    return code


def prompt_version(root: Path) -> tuple:
    while True:
        try:
            code = version_code(input(f"Version code ({VERSION_BASE + 1}-{MAX_VERSION_CODE}): ").strip())
        except ValueError as error:
            print(error)
            continue
        destination = root / "build" / "buttercube-local" / str(code)
        if destination.exists():
            print(f"Output directory already exists: {destination}. Choose another version code.")
            continue
        return code, destination


def snapshot(root: Path, destination: Path) -> None:
    result = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=True, stdout=subprocess.PIPE,
    )
    for name in set(result.stdout.split(b"\0")) - {b""}:
        relative = Path(os.fsdecode(name))
        if relative.parts[0].lower() == "signingkeys" or "__pycache__" in relative.parts:
            continue
        source = root / relative
        if not source.exists():
            continue
        if source.is_symlink() or not source.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"Cannot copy a source symlink outside the checkout: {relative}")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)

    commit = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True,
        stdout=subprocess.PIPE, text=True,
    ).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Cannot determine the current Git commit.")
    version = destination / "version.gradle"
    text = version.read_text(encoding="utf-8")
    old = "def commitHash = gitOutput(['rev-parse', 'HEAD'])"
    if text.count(old) != 1:
        raise ValueError("Cannot safely preserve the Git commit in version.gradle.")
    version.write_text(text.replace(old, f"def commitHash = '{commit}'"), encoding="utf-8", newline="\n")


def signing_environment(base: dict, key: Path, alias: str, password: str, code: int) -> dict:
    return {
        **base,
        "SANDFLY_KEYSTORE": str(key),
        "SANDFLY_KEY_PASSWORD": password,
        "BUTTERCUBE_APP_KEY_ALIAS": alias,
        "BUTTERCUBE_APP_KEY_PASSWORD": password,
        "BUTTERCUBE_UPLOAD_KEYSTORE": str(key),
        "BUTTERCUBE_UPLOAD_STORE_PASSWORD": password,
        "BUTTERCUBE_UPLOAD_KEY_ALIAS": alias,
        "BUTTERCUBE_UPLOAD_KEY_PASSWORD": password,
        "BUTTERCUBE_BUILD_NUMBER": str(code - VERSION_BASE),
    }


def run_gradle(root: Path, base: dict, app: tuple, upload: tuple, code: int) -> None:
    java = str(Path(base["JAVA_HOME"]) / "bin" / "java.exe")
    wrapper = str(root / "gradle" / "wrapper" / "gradle-wrapper.jar")
    for key, tasks in (
        (upload, [":bundlePhonePlayDebug"]),
        (app, [":assemblePhonePlayDebug", ":addon:assembleDebug"]),
    ):
        env = signing_environment(base, *key, code)
        subprocess.run([java, "-Xmx64m", "-Xms64m", "-Dorg.gradle.appname=gradlew",
                        "-jar", wrapper, *tasks, "--no-daemon", "--console=plain"],
                       cwd=root, env=env, check=True)


def certificate(keytool: Path, key: Path, alias: str, password: str, env: dict) -> str:
    result = subprocess.run(
        [str(keytool), "-exportcert", "-keystore", str(key), "-alias", alias,
         "-storepass:env", "BUTTERCUBE_CERT_PASSWORD"],
        env={**env, "BUTTERCUBE_CERT_PASSWORD": password}, check=True, stdout=subprocess.PIPE,
    )
    if not result.stdout:
        raise ValueError(f"No certificate found for alias {alias}.")
    return hashlib.sha256(result.stdout).hexdigest()


def one_file(directory: Path, pattern: str) -> Path:
    files = list(directory.glob(pattern))
    if len(files) != 1:
        raise ValueError(f"Expected exactly one {pattern} in {directory}, found {len(files)}.")
    return files[0]


def output(command: list, env: dict) -> str:
    return subprocess.run(command, env=env, check=True, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8").stdout


def verify_artifacts(root: Path, env: dict, tools: Path, jdk: Path,
                     app_cert: str, upload_cert: str, code: int) -> tuple:
    bundle = one_file(root / "build" / "outputs" / "bundle" / "phonePlayDebug", "*.aab")
    app = one_file(root / "build" / "outputs" / "apk" / "phonePlay" / "debug", "*.apk")
    addon = one_file(root / "addon" / "build" / "outputs" / "apk" / "debug", "*.apk")
    for apk, package in ((app, APP_ID), (addon, APP_ID + ".addon")):
        verified = output([str(jdk / "java.exe"), "-jar", str(tools / "lib" / "apksigner.jar"),
                           "verify", "--print-certs", str(apk)], env)
        digests = re.findall(r"certificate SHA-256 digest:\s*([0-9a-fA-F]+)", verified)
        if len(digests) != 1 or digests[0].lower() != app_cert:
            raise ValueError(f"APK signing certificate does not match the app-signing key: {apk}")
        badging = output([str(tools / "aapt.exe"), "dump", "badging", str(apk)], env)
        if f"package: name='{package}' versionCode='{code}'" not in badging:
            raise ValueError(f"APK package or version code is incorrect: {apk}")
        if apk == app and "application-label:'ButterCube'" not in badging:
            raise ValueError("App label is not ButterCube.")
    verified = output([str(jdk / "jarsigner.exe"), "-verify", str(bundle)], env)
    if "jar verified." not in verified:
        raise ValueError("Bundle signature verification failed.")
    certs = output([str(jdk / "keytool.exe"), "-printcert", "-jarfile", str(bundle)], env)
    digests = re.findall(r"SHA256:\s*([0-9a-fA-F:]+)", certs)
    if len(digests) != 1 or digests[0].replace(":", "").lower() != upload_cert:
        raise ValueError("Bundle signing certificate does not match the upload key.")
    return app, bundle, addon


def main() -> None:
    java_home = Path(os.environ.get("JAVA_HOME") or r"C:\Program Files\Android\Android Studio\jbr")
    sdk = Path(os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
               or Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk")
    jdk = java_home / "bin"
    for tool in (jdk / "java.exe", jdk / "keytool.exe", jdk / "jarsigner.exe"):
        if not tool.is_file():
            raise ValueError(f"Missing {tool}; set JAVA_HOME to a JDK.")
    candidates = [p for p in (sdk / "build-tools").glob("*")
                  if (p / "lib" / "apksigner.jar").is_file() and (p / "aapt.exe").is_file()]
    if not candidates:
        raise ValueError(f"Android build tools not found in {sdk}; set ANDROID_HOME.")
    tools = max(candidates, key=lambda p: tuple(int(n) for n in re.findall(r"\d+", p.name)))
    keys = [ROOT / "SigningKeys" / name for name in ("app-signing.p12", "upload.p12")]
    for key in keys:
        if not key.is_file():
            raise ValueError(f"Missing signing keystore: {key}")
    env = {**os.environ, "JAVA_HOME": str(java_home), "ANDROID_HOME": str(sdk), "ANDROID_SDK_ROOT": str(sdk),
           "JAVA_TOOL_OPTIONS": (os.environ.get("JAVA_TOOL_OPTIONS", "") +
                                 " -Duser.language=en -Duser.country=US").strip()}
    print("A Play upload needs a new version code that does not collide with CI.")
    code, destination = prompt_version(ROOT)
    app_alias = input("App-signing alias [buttercube-app]: ").strip() or "buttercube-app"
    upload_alias = input("Upload alias [buttercube-upload]: ").strip() or "buttercube-upload"
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        app_password = getpass.getpass("App-signing keystore password: ")
        upload_password = getpass.getpass("Upload keystore password: ")
    if not app_password or not upload_password:
        raise ValueError("Keystore passwords cannot be empty.")
    app = (keys[0], app_alias, app_password)
    upload = (keys[1], upload_alias, upload_password)
    app_cert = certificate(jdk / "keytool.exe", *app, env)
    upload_cert = certificate(jdk / "keytool.exe", *upload, env)
    with tempfile.TemporaryDirectory(prefix="buttercube-build-") as temp:
        work = Path(temp)
        print("Copying the working tree to a temporary directory...", flush=True)
        snapshot(ROOT, work)
        prepare(work)
        run_gradle(work, env, app, upload, code)
        artifacts = verify_artifacts(work, env, tools, jdk, app_cert, upload_cert, code)
        destination.mkdir(parents=True, exist_ok=False)
        for source, name in zip(artifacts, ("buttercube.apk", "buttercube.aab", "buttercube-addon.apk")):
            shutil.copyfile(source, destination / name)
    print(f"Built and verified artifacts in {destination}")


if __name__ == "__main__":
    try:
        main()
    except EOFError:
        print("Build cancelled: no input.", file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError, subprocess.CalledProcessError, getpass.GetPassWarning) as error:
        print(f"Build failed: {error}", file=sys.stderr)
        sys.exit(1)
