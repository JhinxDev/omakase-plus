# App Store Review Notes (v1.0.0)

Thank you for reviewing **Omakase Plus** (iOS) and **Omakase Plus TV** (tvOS).

## 1. Testing Without a Server: Built-In Demo Mode (Guideline 2.1)

Omakase Plus is a client for self-hosted Omakase Plus media servers. Because reviewers may not have a self-hosted server running locally, both apps include a complete, no-login **Demo Mode** accessible from the first screen:

1. Launch **Omakase Plus** (iOS) or **Omakase Plus TV** (Apple TV).
2. On the onboarding screen, select **Try Demo**.
3. The app immediately opens a self-contained sample library populated with **Creative Commons Blender Open Movies** (Big Buck Bunny, Tears of Steel, Sintel, and Elephants Dream) streamed over verified public HTTPS URLs (`https://test-streams.mux.dev/...`, `https://demo.unified-streaming.com/...`, `https://download.blender.org/...`).

What you can test in Demo Mode:
- Browse the **Home** hero spotlight, customize shelf layout (**Edit Home**), and hide or restore Continue Watching items.
- Navigate **Anime**, **Movies**, **TV Shows**, and **For You / Discover** shelves.
- Open multi-episode series (for example, *Big Buck Bunny* -> *Tears of Steel* -> *Sintel Showcase*), view episode details, test **Add to Watchlist**, **Mark Watched**, and **Rate**.
- Play streams in the native Apple player, test **Skip Intro**, **Next Episode**, audio/subtitle preferences in Settings, and Top Shelf integration on Apple TV.
- Select **Demo · Connect Server** in the top bar (or inside Settings) at any time to return to the server connection screen.

Demo credentials or private server URLs are not required to review all user flows.

## 2. Bring-Your-Own-Media (BYOM) Compliance (Guideline 5.2)

- Omakase Plus is strictly a personal library client. It includes no built-in media piracy, peer-to-peer file-sharing, or third-party file-acquisition workflows.
- Public App Store builds embed no hardcoded or default server URL (`OMAKASE_SERVER_ORIGIN` is empty and enforced at archive time). Users explicitly enter their own self-hosted HTTPS server address or scan a pairing QR code shown on Apple TV.
- Only Creative Commons Blender Open Movies are bundled as sample demonstration streams in Demo Mode.

## 3. Privacy & API Declarations

- **Tracking:** Disabled (`NSPrivacyTracking = false`). No third-party analytics, crash-reporting SDKs, or ad frameworks are included.
- **Required Reason APIs:**
  - `NSPrivacyAccessedAPICategoryUserDefaults` (`CA92.1`): Used exclusively to persist playback preferences (audio/subtitle defaults), non-sensitive server origin preference, and Apple TV Top Shelf shelf metadata within the app and its App Group extension.
  - `NSPrivacyAccessedAPICategoryFileTimestamp` (`C617.1`): Used exclusively by the local artwork disk cache (`TVArtworkCache` / `PhoneArtworkCache`) in `.cachesDirectory` to enforce cache eviction size and freshness limits.
- **OmakaseTopShelf (`dev.omakase.plus.tv.TopShelf`):** Uses `NSPrivacyAccessedAPITypes = []` and reads only the shared App Group snapshot written by the host app.
- **Local Network Usage (`NSLocalNetworkUsageDescription`):** Requested only if a user chooses to connect to a self-hosted Omakase Plus server on their own local network.
