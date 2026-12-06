#!/usr/bin/env python3
"""Build locally signed ButterCube artifacts without modifying the checkout."""

import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import warnings
from contextlib import contextmanager
from filecmp import cmp
from pathlib import Path

from prepare import APP_ID, prepare
from release import MAX_VERSION_CODE, VERSION_BASE
from verify_abis import verify_arm64


ROOT = Path(__file__).resolve().parents[2]


def cache_directory(root: Path) -> Path:
    identity = os.path.normcase(str(root.resolve())).encode("utf-8")
    return Path(tempfile.gettempdir()) / f"buttercube-cache-{hashlib.sha256(identity).hexdigest()[:16]}"


@contextmanager
def locked_cache(cache: Path):
    cache.mkdir(parents=True, exist_ok=True)
    if cache.is_symlink():
        raise ValueError(f"Build cache cannot be a symbolic link: {cache}")
    if (cache / "lock").is_symlink():
        raise ValueError(f"Build cache lock cannot be a symbolic link: {cache / 'lock'}")
    with (cache / "lock").open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise ValueError(f"Another build is using {cache}.") from error
        else:
            import fcntl
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ValueError(f"Another build is using {cache}.") from error
        try:
            yield
        finally:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def sync_snapshot(source: Path, cache: Path, changed: set[str] | None = None,
                  adopt: bool = False) -> Path:
    work = cache / "project"
    if work.is_symlink():
        raise ValueError(f"Build workspace cannot be a symbolic link: {work}")
    manifest = cache / "source-files.json"
    if manifest.is_symlink() or (cache / "source-files.tmp").is_symlink():
        raise ValueError(f"Build cache manifest cannot be a symbolic link: {manifest}")
    if work.exists() and not manifest.is_file():
        raise ValueError(f"Build cache has no source manifest: {work}")
    previous = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else []
    if not isinstance(previous, list) or not all(isinstance(item, str) for item in previous):
        raise ValueError(f"Invalid build cache manifest: {manifest}")
    current = {str(path.relative_to(source)) for path in source.rglob("*") if path.is_file()}
    for name in set(previous) | current:
        relative = Path(name)
        if (relative.is_absolute() or not relative.parts or
                any(part in (".", "..") for part in relative.parts) or
                not (work / relative).resolve().is_relative_to(work.resolve())):
            raise ValueError(f"Invalid build cache path: {name}")

    def save(names: set[str]) -> None:
        temp = cache / "source-files.tmp"
        temp.write_text(json.dumps(sorted(names)), encoding="utf-8")
        temp.replace(manifest)

    save(set(previous) | current)
    if adopt and not work.exists():
        source.replace(work)
        save(current)
        return work
    work.mkdir(exist_ok=True)
    for name in set(previous) - current:
        target = work / name
        if target.is_symlink():
            raise ValueError(f"Build cache source cannot be a symbolic link: {target}")
        if target.exists():
            target.unlink()
    for name in current:
        original, target = source / name, work / name
        if target.is_symlink():
            raise ValueError(f"Build cache source cannot be a symbolic link: {target}")
        if changed is not None and name not in changed and target.is_file():
            continue
        if not target.is_file() or not cmp(original, target, shallow=False):
            target.parent.mkdir(parents=True, exist_ok=True)
            old_mtime = target.stat().st_mtime_ns if target.is_file() else None
            shutil.copy2(original, target)
            stat = target.stat()
            if old_mtime is not None and stat.st_mtime_ns == old_mtime:
                # Gradle's file hash cache also uses size and modification time.
                os.utime(target, ns=(stat.st_atime_ns, old_mtime + 1_000_000_000))
    save(current)
    return work


def prepared_workspace(source: Path, cache: Path, adopt: bool = False,
                       fingerprints: dict[str, str] | None = None) -> Path:
    if fingerprints is None:
        fingerprints = {}
        for path in source.rglob("*"):
            if path.is_file():
                digest = hashlib.sha256()
                with path.open("rb") as file:
                    while chunk := file.read(1024 * 1024):
                        digest.update(chunk)
                fingerprints[str(path.relative_to(source))] = digest.hexdigest()
    marker = cache / "prepared-input.json"
    temporary = cache / "prepared-input.tmp"
    if marker.is_symlink() or temporary.is_symlink():
        raise ValueError(f"Build cache fingerprint cannot be a symbolic link: {marker}")
    work = cache / "project"
    record = json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else None
    if record is not None and (not isinstance(record, dict)
            or not isinstance(record.get("files"), dict)
            or not all(isinstance(k, str) and isinstance(v, str)
                       for k, v in record["files"].items())
            or not isinstance(record.get("python"), str)):
        raise ValueError(f"Invalid build cache fingerprint: {marker}")
    old = record["files"] if record else {}
    tool = str(Path("tools") / "buttercube" / "prepare.py")
    same_preparer = (record is not None and record["python"] == sys.version
                     and old.get(tool) == fingerprints.get(tool) and tool in fingerprints)
    if (same_preparer and old == fingerprints
            and work.is_dir() and not work.is_symlink()
            and (cache / "source-files.json").is_file()
            and not (cache / "source-files.json").is_symlink()):
        previous = json.loads((cache / "source-files.json").read_text(encoding="utf-8"))
        if (isinstance(previous, list) and all(
                isinstance(name, str) and Path(name).parts
                and not Path(name).is_absolute()
                and ".." not in Path(name).parts
                and (work / name).resolve().is_relative_to(work.resolve())
                and (work / name).is_file() and not (work / name).is_symlink()
                for name in previous)):
            return work
    changed = ({name for name, value in fingerprints.items() if old.get(name) != value}
               if same_preparer else None)
    marker.unlink(missing_ok=True)
    prepare(source)
    work = sync_snapshot(source, cache, changed, adopt=adopt)
    temporary.write_text(json.dumps({"python": sys.version, "files": fingerprints}), encoding="utf-8")
    temporary.replace(marker)
    return work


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


def snapshot(root: Path, destination: Path) -> dict[str, str]:
    result = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=True, stdout=subprocess.PIPE,
    )
    fingerprints = {}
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
        digest = hashlib.sha256()
        with source.open("rb") as original, target.open("wb") as copy:
            while chunk := original.read(1024 * 1024):
                copy.write(chunk)
                digest.update(chunk)
        shutil.copystat(source, target)
        fingerprints[str(relative)] = digest.hexdigest()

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
    text = text.replace(old, f"def commitHash = '{commit}'")
    version.write_text(text, encoding="utf-8", newline="\n")
    fingerprints[str(Path("version.gradle"))] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return fingerprints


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
    app = one_file(root / "build" / "outputs" / "apk" / "phonePlay" / "debug",
                   "*-phone-play-debug.apk")
    addon = one_file(root / "addon" / "build" / "outputs" / "apk" / "debug", "*.apk")
    verify_arm64(bundle, bundle=True)
    verify_arm64(app)
    verify_arm64(addon)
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
    cache = cache_directory(ROOT)
    print(f"Using incremental build workspace: {cache}", flush=True)
    with locked_cache(cache), tempfile.TemporaryDirectory(prefix="buttercube-source-") as temp:
        source = Path(temp)
        print("Preparing an isolated copy of the working tree...", flush=True)
        fingerprints = snapshot(ROOT, source)
        work = prepared_workspace(source, cache, adopt=True, fingerprints=fingerprints)
        run_gradle(work, env, app, upload, code)
        artifacts = verify_artifacts(work, env, tools, jdk, app_cert, upload_cert, code)
        destination.mkdir(parents=True, exist_ok=False)
        for artifact, name in zip(artifacts, ("buttercube.apk", "buttercube.aab", "buttercube-addon.apk")):
            shutil.copyfile(artifact, destination / name)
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
