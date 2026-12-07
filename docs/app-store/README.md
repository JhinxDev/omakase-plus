# Omakase Plus Apple App Store Release Kit

This directory contains the release runbook, App Store listing copy, App Review notes, and App Privacy documentation for public v1.0.0 App Store submissions of **Omakase Plus** (iOS: `dev.omakase.plus.ios`) and **Omakase Plus TV** (tvOS: `dev.omakase.plus.tv` + `dev.omakase.plus.tv.TopShelf`).

## Release Kit Contents

- [App Store Listing Metadata](app-store-listing.md): Title, subtitle, keywords, description, solo-developer release note, and screenshot tour.
- [App Review Notes](app-review-notes.md): Guideline 2.1 Demo Mode instructions, Guideline 5.2 Bring-Your-Own-Media (BYOM) overview, and privacy manifest summary.
- [App Privacy & Policy Notes](privacy-policy.md): Privacy Nutrition Label answers matching `PrivacyInfo.xcprivacy` across iOS, Apple TV, and Top Shelf.

## Release Verification Checklist

1. **Version and Build Numbers**
   - iOS (`ios-source/OmakasePlusPhone.xcodeproj/project.pbxproj`): `OMAKASE_IOS_MARKETING_VERSION = 1.0.0`, `OMAKASE_IOS_BUILD_NUMBER = 1` (bump build number on every upload).
   - tvOS (`tv-source/OmakaseQualification.xcodeproj/project.pbxproj`): `OMAKASE_TV_MARKETING_VERSION = 1.0.0`, `OMAKASE_TV_BUILD_NUMBER = 58` (bump build number on every upload).
2. **Strict BYOM Compliance (Guideline 5.2)**
   - Public builds leave `OMAKASE_SERVER_ORIGIN` unset/empty. Both `scripts/deploy-appstore-ios.sh` and `scripts/deploy-appstore-tvos.sh` abort if `OMAKASE_SERVER_ORIGIN` is non-empty or embedded in the archived `Info.plist`.
   - No request, downloader, or automated media-acquisition UI is present in the public App Store targets.
   - `OmakasePlusTV` excludes `TVVLCKit.framework`, `baseline.mp4`, and `track-check.mp4`, and keeps `NetworkLibraryScreen` gated behind `#if DEBUG`.
   - `OmakasePlusPhone` keeps `PrototypeShell` gated behind `#if DEBUG`.
3. **Demo Mode (Guideline 2.1)**
   - First-launch onboarding on both iOS and Apple TV offers **Try Demo** powered by `DemoCatalogProvider` in `QualificationCore` (Creative Commons Blender Open Movies over verified HTTPS streams).
4. **Privacy Manifests & Assets**
   - `ios-source/OmakasePlusPhone/PrivacyInfo.xcprivacy` (`CA92.1` UserDefaults, `C617.1` FileTimestamp).
   - `tv-source/OmakasePlusTV/PrivacyInfo.xcprivacy` (`CA92.1` UserDefaults, `C617.1` FileTimestamp).
   - `tv-source/OmakaseTopShelf/PrivacyInfo.xcprivacy` (empty `NSPrivacyAccessedAPITypes`).
   - tvOS opaque `.brandassets` layers (`Midnight` and Top Shelf banners) use RGB PNG encoding without extraneous alpha channels.
5. **External Documentation Sync**
   - Before submitting to App Store Review, ensure the hosted page at `https://omakase-plus.jhinx.dev/privacy` (in `omakase-plus-docs`) matches the BYOM wording in [privacy-policy.md](privacy-policy.md).

## Running the Release Pipeline

### Dry-Run Signed IPA Export (CI)

Dispatch `.github/workflows/apple-appstore.yml` on GitHub Actions (`macos-15`, Xcode 26.3):

- `platform`: `all` (`ios`, `tvos`, or `all`)
- `mode`: `export-only`
- Inspect the uploaded `appstore-receipt.json` artifacts and signed `.ipa` files.

### Upload to App Store Connect (CI)

Dispatch `.github/workflows/apple-appstore.yml` with:

- `platform`: `all`
- `mode`: `upload`
- Optional `ios_build_number` / `tvos_build_number` overrides if re-uploading for the same `1.0.0` version.

### Local macOS Invocation

```bash
export APPLE_TEAM_ID="..."
export ASC_KEY_ID="..."
export ASC_ISSUER_ID="..."
export ASC_KEY_PATH="/path/to/AuthKey_XXXX.p8"

bash scripts/deploy-appstore-ios.sh --output /tmp/omakase-ios-appstore --export-only
bash scripts/deploy-appstore-tvos.sh --output /tmp/omakase-tvos-appstore --export-only
```
