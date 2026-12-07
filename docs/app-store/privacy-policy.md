# App Privacy & Policy Documentation (v1.0.0)

## App Store Connect Privacy Nutrition Label Answers

Both **Omakase Plus** (iOS) and **Omakase Plus TV** (tvOS, including **OmakaseTopShelf**) share the following privacy posture:

- **Does this app collect data from users?** **No.**
  - Omakase Plus connects directly to the user's own self-hosted Omakase Plus server (or runs locally in Demo Mode using Creative Commons Blender Open Movies).
  - Neither JhinxDev nor the client apps operate central telemetry servers, analytics pipelines, advertising SDKs, or third-party tracking libraries.
- **Is data linked to the user's identity?** **No.**
- **Is data used to track the user across apps or websites?** **No** (`NSPrivacyTracking = false`).

## Privacy Manifests (`PrivacyInfo.xcprivacy`)

| Target | `NSPrivacyTracking` | Collected Data Types | Accessed API Categories & Reasons |
| --- | --- | --- | --- |
| `OmakasePlusPhone` (iOS) | `false` | None (`[]`) | `UserDefaults` (`CA92.1`), `FileTimestamp` (`C617.1`) |
| `OmakasePlusTV` (tvOS) | `false` | None (`[]`) | `UserDefaults` (`CA92.1`), `FileTimestamp` (`C617.1`) |
| `OmakaseTopShelf` (tvOS Extension) | `false` | None (`[]`) | None (`[]`) |

## What Stored Data Remains On-Device

1. **Keychain (`kSecAttrAccessibleAfterFirstUnlock`):**
   - Stores device pairing tokens (`LiveLibraryClient.Credential`) for user-connected self-hosted servers only.
   - Demo Mode sessions never write credentials to the Keychain.
   - Disconnecting a profile removes its Keychain entry and requests server-side device unlinking.
2. **UserDefaults & App Group Container (`group.dev.omakase.plus.tv.top-shelf`):**
   - Stores audio/subtitle playback preferences, optional server origin string, and HMAC-verified Top Shelf metadata snapshots (`CA92.1`).
3. **Caches Directory (`TVArtworkCache` / `PhoneArtworkCache`):**
   - Stores downsampled poster and episode thumbnails locally for fast browsing, bounded by cache file timestamps (`C617.1`).

## Public Policy URL Sync

- Canonical Policy URL: `https://omakase-plus.jhinx.dev/privacy`
- Canonical Support URL: `https://omakase-plus.jhinx.dev/support`
- Issue Reports: `https://github.com/JhinxDev/omakase-plus/issues`

Before submitting the v1.0.0 release, ensure the web privacy page in `omakase-plus-docs` (`app/privacy/page.tsx`) uses strict Bring-Your-Own-Media (BYOM) descriptions consistent with this document.
