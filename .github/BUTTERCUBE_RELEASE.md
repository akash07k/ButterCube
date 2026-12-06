# ButterCube releases for maintainers

This guide is for ButterCube maintainers. The workflow uses ButterCube's app IDs and GitHub
repository. It is not a generic release workflow for forks.

The workflow checks SandFly every hour. Edit the cron expression in
`.github/workflows/buttercube.yml` to change the interval. GitHub can delay or skip a scheduled run.

The workflow keeps `upstream` as a fast-forward-only copy of SandFly's `master` branch. It merges
that commit into `main` and pushes the result without a pull request. It stops on merge conflicts,
diverged `upstream`, or a concurrent change to `main`. It builds the merged `main` commit.
Build-only changes set the app ID, add-on ID, signing configuration, and visible Android resource
text. They are not committed.

The Play app ID is `io.github.akash07k.buttercube`. The add-on ID is
`io.github.akash07k.buttercube.addon`. The build replaces `SandFly` with `ButterCube` in
translatable resource values and selected non-translatable labels. It preserves identifiers and
links. Text outside Android resources can still say SandFly. The private SandFly AI module is not
included.

## Signing and security

An app-signing key signs APKs that users install. An upload key signs the bundle sent to Google
Play. The Play app and the add-on must use the same app-signing key.

Create and back up both keys before the first release. In Play Console, provide your own
app-signing key when you set up Play App Signing. Do not let Google generate a different
app-signing key. The add-on cannot use a key that only Google holds. Keep the keys private.

The workflow stores a copy of the app-signing key in GitHub Actions secrets. A stolen key can
allow another party to sign apps as ButterCube. The workflow runs new upstream code automatically,
and that code can access the signing keys and the workflow's repository token. Only use this
workflow if you trust upstream changes with those credentials. Limit access to the repository and
its Actions configuration.

## GitHub configuration

1. Enable Actions for the fork.
2. Allow the workflow token to write repository contents.
3. Create a GitHub Actions environment named `buttercube-release`.
4. Restrict its deployment branches to `main`.
5. Add these environment secrets to `buttercube-release`:

   | Secret | Value |
   | --- | --- |
   | `BUTTERCUBE_APP_KEYSTORE_BASE64` | Base64-encoded app-signing keystore |
   | `BUTTERCUBE_APP_STORE_PASSWORD` | App-signing keystore password |
   | `BUTTERCUBE_APP_KEY_ALIAS` | App-signing key alias |
   | `BUTTERCUBE_APP_KEY_PASSWORD` | App-signing key password |
   | `BUTTERCUBE_UPLOAD_KEYSTORE_BASE64` | Base64-encoded upload keystore |
   | `BUTTERCUBE_UPLOAD_STORE_PASSWORD` | Upload keystore password |
   | `BUTTERCUBE_UPLOAD_KEY_ALIAS` | Upload key alias |
   | `BUTTERCUBE_UPLOAD_KEY_PASSWORD` | Upload key password |
   | `BUTTERCUBE_SYNC_TOKEN` | Repository-scoped token with Contents and Workflows write access |
   | `GOOGLE_PLAY_SERVICE_ACCOUNT_JSON` | Google Play service account JSON key |

6. Add the environment variable `BUTTERCUBE_APP_CERT_SHA256`. Set it to the SHA-256 fingerprint
   of the app-signing certificate. Colons are optional.
7. Commit and push the release configuration to `main`.

The sync token needs Workflows write access because upstream commits can change workflow files.
The default `GITHUB_TOKEN` does not grant that access. The token can change repository workflows,
so keep it private and restrict it to this repository. Branch rules must permit the token to push
to `upstream` and `main`. A rule that requires a pull request blocks this workflow.

The merge reaches `main` before the build and its tests run. A failed build blocks publication but
does not undo the merge. The workflow trusts upstream code and workflows automatically. A malicious
upstream change merged into `main` can access the release secrets.

The environment branch restriction prevents workflows on `upstream` from using the release
secrets. Keep all release secrets in this environment, not in repository-wide secrets.

Create the Google Play service account before adding its JSON key. See the
[Google Play Developer API setup guide](https://developers.google.com/android-publisher/getting_started).
The bootstrap build does not use this key.

On Windows PowerShell, this command adds a keystore secret without printing its contents:

```powershell
[Convert]::ToBase64String([IO.File]::ReadAllBytes('C:\path\to\app-signing.jks')) | gh secret set BUTTERCUBE_APP_KEYSTORE_BASE64 --env buttercube-release
```

Use the same command with the upload keystore path and `BUTTERCUBE_UPLOAD_KEYSTORE_BASE64` for
the upload key. Run `keytool -list -v -keystore C:\path\to\app-signing.jks` to find the
app-signing certificate's SHA-256 fingerprint.

## Local Windows build

Put `app-signing.p12` and `upload.p12` in `SigningKeys\`, then run
`.\build-buttercube.bat` from PowerShell. It needs Git, Python 3.10 or newer, JDK 25, and the Android SDK and
build tools. Set `JAVA_HOME` and `ANDROID_HOME` if they are not in the usual Android Studio
locations. The launcher can also find a Python installed with `uv`.

Enter a version code from `100000001` to `2100000000` and the two key aliases when prompted.
Keystore passwords are entered
without echo and are passed to the build in its environment, not saved in the checkout. The
PKCS12 key passwords must match their respective keystore passwords.

The script builds from a temporary copy of tracked and non-ignored untracked files, including
local edits. It excludes `SigningKeys\` and ignored files such as `local.properties`, build
outputs, and the private `sandfly-ai` module. It does not change the checkout. The app APK and
add-on use the app-signing key; the Play bundle uses the upload key. Their signatures and APK
package IDs are checked before the results are copied to `build\buttercube-local\<version code>\`.
Existing output directories are not overwritten.

Choose a unique Play version code and make sure it does not collide with a workflow build.
A locally uploaded version newer than the workflow's next version also blocks that workflow's
upload until its version exceeds the local one. The script does not check Play or reserve a
version code.

## First Play release

The Google Play Developer API cannot create an app. The first bundle must be uploaded through
Play Console.

1. Create the Play Console app with ID `io.github.akash07k.buttercube`.
2. Configure Play App Signing with your own app-signing key.
3. Run **Sync and publish ButterCube** on `main` with `bootstrap` selected.
4. Download the bundle from the workflow artifact.
5. Upload the bundle to the internal testing track in Play Console.
6. Complete the required app content and accessibility declarations.
7. Release the bundle to internal testing.
8. Make sure that Play Console shows the same app-signing certificate fingerprint as
   `BUTTERCUBE_APP_CERT_SHA256`.
9. Enable the Google Play Developer API and grant the service account access to this app.
10. Run the workflow again without `bootstrap`.

Google Play can require additional account verification, testing, and review. A successful upload
does not guarantee that the release is available immediately.

## Later releases

Each run fast-forwards `upstream` when SandFly has new commits, then merges it into `main`. The
workflow refuses to overwrite a diverged branch. It builds a signed bundle and add-on from `main`,
uploads the bundle to internal testing, and publishes the add-on APK in the `buttercube-addon`
GitHub release.

The release notes record the upstream and `main` commits. Any new `main` commit triggers a new
build, even when SandFly has no new commits. A separate draft GitHub release named
`buttercube-version-counter` reserves the next version code before each build. Do not edit,
publish, or delete this draft. Failed builds and bootstrap builds also reserve their codes.

The workflow chooses one more than the highest reserved code, previous add-on code, and current
Play bundle or APK code. Normal builds require Play API access before building; bootstrap builds
do not check Play. A manual upload after the check can collide: the workflow stops rather than
assuming that a matching Play version is its own. Play may retain previously used codes that its
current-bundles API does not expose. If Play rejects a code, retry the workflow; the next attempt
reserves a new one. Do not upload old bootstrap artifacts after newer versions have been released.
If upstream changes the build layout, update the build overrides before retrying.

Do not rerun workflow runs created before the sequential allocator was deployed. They use the
old allocation formula and could collide with newer releases. To roll back the allocator, use a
new run and ensure its version exceeds all previously reserved and uploaded codes.

The add-on checks the ButterCube GitHub release for updates and shows the build number. Each APK
has its version code in its name. The workflow uploads the new APK, then removes older versioned
APKs before changing the release notes. It keeps the new APK and the previous one. If cleanup
fails, the next run retries it without changing the current download. Users must install the
add-on separately. The app and add-on must have matching app-signing certificates on the device.
