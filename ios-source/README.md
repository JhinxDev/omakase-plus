# Omakase Plus for iPhone

Native SwiftUI iPhone companion (`iOS 17+`, bundle ID `dev.omakase.plus.ios`, marketing version `1.0.0`) built on the shared [`QualificationCore`](../tv-source/QualificationCore) Swift package alongside the Apple TV app.

## Features

- **Built-in Demo Mode:** Instant **Try Demo** entry from onboarding (`LiveLibraryClient.demo()` / `DemoCatalogProvider`) with sample Creative Commons Open Movies, multi-episode playback, Skip Intro, and Next Episode, plus a **Demo Mode** bar with **Connect Server**.
- **Persistent pairing & invite linking:** Connects to your self-hosted Omakase Plus server via one-time 8-character pairing code (`POST /device?kind=iphone`) or `#library-...` invitation link. Credentials live in the iOS Keychain with `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`, retry gracefully if prewarmed while locked, confirm `401` responses against `/profile` before removing a saved profile, and slide device + web-session expiry forward on active use via `GET /device`.
- **Home & Edit Home:** Displays the shared Home banner and shelves, plus an **Edit Home** sheet (`PhoneHomeEditor`) and shelf context menu (`Hide this shelf`) synced per profile with the web app and Apple TV via `POST /home/layout`.
- **Library, Discover & Watchlist:** Browse Anime, Movies, and TV Shows, search recommendations, save titles to your Watchlist, and track watch status and ratings.
- **Native Playback:** `AVPlayerViewController` with Picture-in-Picture, AirPlay, Now Playing `externalMetadata`, secondary-audio interruption handling, configured audio/subtitle track defaults, Skip Intro, Next Episode, Media Info, and server-synced resume checkpoints.
- **Privacy Manifest (`PrivacyInfo.xcprivacy`):** Declares `NSPrivacyTracking = false`, no collected data, `CA92.1` (`UserDefaults`), and `C617.1` (cache file timestamps).
- **Offline qualification shell (`DEBUG` only):** Passing `-OmakaseSyntheticPrototype` in `Debug` launches `PrototypeLibrary` (`dev.omakase.plus.iosprototype`) backed by `baseline.mp4` for deterministic Simulator UI testing; `PrototypeShell.swift` and `baseline.mp4` are excluded from `Release` builds.

## Local & CI Qualification

On a macOS host with Xcode (`26.3+`) and an iOS Simulator runtime:

```sh
bash scripts/qualify-ios.sh /absolute/path/to/new-ios-evidence
```

The [iOS simulator workflow](../.github/workflows/ios-simulator.yml) runs `QualificationCore` unit tests and `OmakasePlusPhoneUITests` (`PrototypeJourneyTests`) on PRs touching `ios-source/**` or `tv-source/QualificationCore/**`. On Windows/Linux, `cd tv-source/QualificationCore && swift test` verifies the shared Swift package directly.
