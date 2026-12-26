# Omakase Plus for Android

One app for Android TV, Google TV, Android phones and tablets. So far it does the first
step: enter your server address, approve a pairing code, see who is signed in, sign out.
There are no library screens and no player yet. The plan is in
[docs/android-app.md](../docs/android-app.md).

## Build and test

Run these in this folder, with JDK 17 or newer (`gradlew.bat` on Windows).

Without an Android SDK, only `:core` is included and Gradle says so:

```sh
./gradlew :core:test
```

With an SDK (set `ANDROID_HOME`, or `sdk.dir` in `local.properties`):

```sh
./gradlew :core:test lintDebug testDebugUnitTest assembleDebug
```

The debug APK is written to `app/build/outputs/apk/debug/`. GitHub runs the same commands
(`.github/workflows/android.yml`) and keeps the APK for 14 days. Nothing is signed for release.

## Modules

| Module | Holds |
| --- | --- |
| `:core` | Plain Kotlin, no Android: address rules, the server calls and answers, pairing, the session, token encryption, the QR code, the design values |
| `:ui-tv` | TV screens (Compose for TV), used with a remote |
| `:ui-phone` | Phone screens (Material 3), edge to edge |
| `:app` | Manifest, `TvActivity` and `PhoneActivity`, the Keystore key, saved sign-in, the sentences for each notice |

Versions are in `gradle/libs.versions.toml`.

## Rules

- The server interface is [docs/native-app-api.md](../docs/native-app-api.md). Where it and the
  Apple apps differ, the apps are right.
- `:core` tests read `contracts/native-app/` in place. Do not copy those files here.
  Unknown fields in an answer must never break the app.
- HTTPS only, no redirects. No network security exception.
- The sign-in token is encrypted with an Android Keystore key, is never logged and is not
  backed up.
- No analytics, crash service, trackers, Google Play services or dependency injection library.
- Look and words follow [DESIGN.md](../DESIGN.md): no monospace fonts, plain short English in
  `strings.xml`. Resources in `ui-tv` start with `tv_`, in `ui-phone` with `phone_`.
- Every waiting, error, expired and offline state says what happened and what to do next.
