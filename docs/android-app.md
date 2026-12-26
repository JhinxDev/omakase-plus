# Android TV and Android phone app

One Android app that does on Android TV, Google TV and Android phones what the
Apple TV and iPhone apps do today. This page is the plan. Whoever continues
starts at [Where it stands](#where-it-stands).

## Where it stands

| Step | What it gives | State |
| --- | --- | --- |
| 0. Groundwork | Project, build on GitHub, server knows Android devices, the app interface written down, sign in with a code | Done December 25, 2026. Built and tested on GitHub, never run on a device |
| 1. Home and library | Home shelves, Anime, Movies, TV, title pages, search, pictures | Not started |
| 2. Player | Original files with all audio tracks and subtitles, position saved on the server, Skip Intro, Next Episode | Not started |
| 3. Everything else the Apple apps do | Watchlist, tracking and ratings, For You, Edit Home, several profiles, Demo Mode | Not started |
| 4. TV home screen | Continue Watching on the Android TV home screen | Not started |
| 5. Release | Signed file on GitHub Releases, then Google Play | Not started, needs the owner |

Update this table in the same change that moves a step.

## Where to find things

- `android-source/`: the app. Its README says how to build and test it.
- [Native app interface](native-app-api.md): every request the apps make to the
  server, with fields, limits and errors.
- `contracts/native-app/`: real answers of the server. The server's tests and the
  Android tests read the same files, so a change that breaks an app fails a test.
- `ios-source/` and `tv-source/`: the working apps. When this page and those apps
  disagree about behaviour, the apps are right.
- [Design](../DESIGN.md): colours, type and spacing.

## Decisions

| Decision | Why |
| --- | --- |
| One app for TV and phone, id `dev.omakase.plus.android` | One download, one sign-in code, one place to fix a fault. The id can still change until the first upload to Google Play, never after. |
| Kotlin and Jetpack Compose, with Compose for TV | Google's own way for both screens. It shares the player, the server code and most parts. |
| `:core` knows nothing about Android | Addresses, pairing, answers and playback rules are tested in seconds, also on a computer without the Android tools. |
| Media3 (ExoPlayer) with `engine: "direct"` | It plays the original file, including MKV, several audio tracks and picture subtitles. The server already offers this route. HLS is the fallback. |
| Android 7 (API 24) or newer, made for API 36 | The chosen Compose and DataStore versions need 24. Google Play asks phone apps for 36 and TV apps for 34 since August 31, 2026. |
| HTTPS only | Same rule as the Apple apps and the server. |
| No Google Play services, trackers or crash service | The app also has to run on Fire TV and on devices without Google. |
| Start with Gradle 9.8.1, Android Gradle Plugin 9.4.1, Kotlin 2.5.0 | Newer Gradle and plugin versions are not fully supported by this Kotlin yet. |
| No styled ASS subtitles in the first player | Media3 reads ASS but shows only part of the styling. `libass-android` (MIT) is the candidate for step 2b. Its bundled libraries need a licence check first. |
| No ready-made FFmpeg audio add-on | The prebuilt one from Jellyfin is GPL-3.0. TrueHD and DTS go to the receiver when the device can pass them through, else to the HLS route. |

## What each step has to prove

**1. Home and library**
- Every shelf, title page and season that the Apple TV app shows is there, with the same order and the same words.
- On TV everything can be reached with the arrows, the focus is always visible, Back goes one step back, and nothing important sits in the outer 48dp at the sides and 27dp at the top and bottom.
- On a phone it works at 320dp width and with the largest text size.
- Losing the network, an expired sign-in and an empty library each have their own text and a next action.

**2. Player**
- MKV with HEVC and several audio tracks starts, seeks and changes tracks without going through a converted copy.
- Text, ASS and picture subtitles can be chosen, and the saved language choices are used.
- The position is saved while watching and when leaving. The same title continues in the web app and on Apple TV.
- A title counts as watched at 85 percent, once.
- A lost pass is renewed and playback goes on at the same place, with the rules in [Native app interface](native-app-api.md).
- Skip Intro, Next Episode, media keys and pause on leaving the app work.
- Tested on at least one real TV device with HDR. An emulator cannot show that.

**3. Everything else**
- A list of all features of the Apple apps, each marked as done or left out on purpose.
- Demo Mode with the same Creative Commons films, so that anyone can look at the app without a server.

**4. TV home screen**
- Continue Watching appears on the Android TV home screen and opens the right episode. Start with the Watch Next list (`androidx.tvprovider`). Google's newer Engage SDK needs an application to Google and its approval.

**5. Release**
- See below.

## Known gaps

Found while writing down the interface and in the review. Do these with the step that needs them.

| Gap | Needed for |
| --- | --- |
| A direct file comes without the times for Skip Intro. Only the HLS answers have them. | Step 2 |
| History says "Apple TV" for everything a native app has played, and some error texts do too. | Step 2 |
| A code lives only in the app's memory. If Android closes the app while the browser is open, an approval is lost and the entry stays on the Devices page until it is removed or its 30 days are over. Keep the waiting code in the protected storage. | Step 1 |
| Plex titles and shared libraries have no original file for apps, only HLS or MP4. The app has to play those as well. | Step 2 |
| A default installation has the app interface switched off (`OMAKASE_NATIVE_TV_*`). People need one clear switch and a guide. | Step 5 |

## Tests

- `:core` runs its tests anywhere with a JDK.
- GitHub builds the app on every change to `android-source/` and keeps the debug file for 14 days.
- From step 1: pictures of every screen compared with saved ones (Roborazzi runs without an emulator), and one emulator run with a TV picture on GitHub. The only ready TV pictures for normal computers are Android TV and Google TV with API 36.
- Before each release: one real Android TV device and one real phone.

## What needs the owner

1. **A Google Play account:** 25 US dollars once, with an identity check.
2. **Testers:** a new personal account needs 12 people who stay in a closed test for 14 days in a row before the app can be public.
3. **The signing key:** made once, kept safe by the owner. Losing it means no updates for people who installed the file from GitHub.
4. **A real Android TV device and an Android phone** for the player.
5. **The Android tools on the working computer:** Google's licence has to be accepted by the owner. Until then GitHub builds the app.

None of this blocks steps 1 to 4, except the real devices for the last checks of step 2.

## Release notes for later

- **GitHub Releases first.** An APK can be installed by hand on Android TV and phones. Google is starting to require a verified developer for such files too: since September 30, 2026 in Brazil, Indonesia, Singapore and Thailand, worldwide in 2027. TVs are not part of the first phase. Register the app before it reaches other countries.
- **Google Play** wants an app bundle, a banner of 320x180 for TV, and a way for its reviewers to use the app at any time. Plan both Demo Mode and a small demo server with a code that does not expire. Other apps for people's own servers, such as Jellyfin and Findroid, are on Google Play.
- **Fire TV:** the same file runs on Fire OS. Amazon's newer Vega devices do not run Android apps.
- **16 KB memory pages:** needed as soon as the app contains native code, for example for ASS subtitles. TV apps with native code also need a 32-bit and a 64-bit version.

## Sources

Checked on December 25, 2026. Check them again before a release, these rules change every year.

- [Target API levels](https://support.google.com/googleplay/android-developer/answer/11926878)
- [Closed test for new personal accounts](https://support.google.com/googleplay/android-developer/answer/14151465)
- [Developer verification](https://developer.android.com/developer-verification) and its [questions](https://developer.android.com/developer-verification/guides/faq)
- [TV app quality](https://developer.android.com/docs/quality-guidelines/tv-app-quality)
- [Access for reviewers](https://support.google.com/googleplay/android-developer/answer/15748846)
- [Media3 formats](https://developer.android.com/media/media3/exoplayer/supported-formats)
- [Kotlin, Gradle and plugin versions that fit together](https://kotlinlang.org/docs/gradle-configure-project.html)
- [16 KB pages](https://developer.android.com/guide/practices/page-sizes) and [64-bit on TV](https://android-developers.googleblog.com/2025/08/64-bit-app-compatibility-for-google-tv-android-tv.html)
- [Watch Next](https://developer.android.com/training/tv/discovery/watch-next-add-programs) and [Engage SDK](https://developer.android.com/guide/playcore/engage/faq)
- [Fire TV and Android TV differences](https://developer.amazon.com/docs/fire-tv/differences-from-android-tv-development.html)
