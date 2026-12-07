# App Store Listing Metadata (v1.0.0)

## App Identity

- **iOS App Name:** Omakase Plus
- **iOS Bundle ID:** `dev.omakase.plus.ios`
- **tvOS App Name:** Omakase Plus TV
- **tvOS Bundle ID:** `dev.omakase.plus.tv`
- **Version:** `1.0.0`
- **Category:** Entertainment (Primary), Utilities (Secondary)
- **Age Rating:** 4+ (Made for personal self-hosted media libraries; built-in Demo Mode uses Creative Commons Blender Open Movies)
- **Copyright:** 2026 JhinxDev

## Subtitle (30 chars max)

- **iOS:** Personal Media Library Player
- **tvOS:** Living-Room Media Player

## Promotional Text (170 chars max)

Watch your self-hosted Omakase Plus media library on iPhone and Apple TV with native Apple playback, Top Shelf integration, and built-in Demo Mode.

## Description

Omakase Plus is a clean, high-contrast client for your self-hosted Omakase Plus media server. Connect your own server over HTTPS to browse your personal library, resume playback across devices, manage your watchlist, and stream directly through Apple's native video player.

Key Features:

- **Personal Library Browsing:** Explore Movies, TV Shows, and Series organized with rich artwork, episode grids, and localized audio and subtitle preferences.
- **Native Playback Experience:** Built on AVFoundation for responsive seeking, chapter navigation, skip-intro controls, and Next Episode transitions.
- **Personalized Home Shelves:** Customize row order and spotlight focus directly from your Apple TV or iPhone.
- **Discovery & Watchlist:** Browse personalized catalog suggestions, filter by collection or watched state, and track titles on your Watchlist.
- **Apple TV Top Shelf:** Jump straight back into Continue Watching or saved titles from the Apple TV Home Screen.
- **Demo Mode Included:** No server configured yet? Select Try Demo on launch to explore the full interface and stream Creative Commons Blender Open Movies immediately.

Bring Your Own Server:
Omakase Plus is a client application only. It does not bundle, host, search, or provide copyrighted third-party media streams. Connect your own self-hosted Omakase Plus server, or use Demo Mode for built-in Creative Commons sample films.

Early Public Release · Solo-Developed:
Omakase Plus v1.0.0 is an early public release built and maintained by a solo developer. If you run into an issue or want to share feedback, please open a report at https://github.com/JhinxDev/omakase-plus/issues.

## Keywords (100 chars max)

media player,self hosted,personal library,home theater,apple tv,watchlist,video player,streaming,hls

## Support & Marketing URLs

- **Support URL:** `https://omakase-plus.jhinx.dev/support`
- **Privacy Policy URL:** `https://omakase-plus.jhinx.dev/privacy`
- **Marketing / Issues URL:** `https://github.com/JhinxDev/omakase-plus/issues`

## Screenshot Tour (Generated via Simulator Capture)

Capture clean screenshots on Xcode Simulator using `scripts/capture-apple-simulators.sh` (which drives `ShowcaseCaptureTests` and `PhoneShowcaseCaptureTests`):

1. **Onboarding & Demo CTA:** Clean dark Obsidian launch screen showing **Set up / Connect Server** alongside **Try Demo**.
2. **Home Hero & Shelves:** Cinematic spotlight backdrop with Continue Watching and curated shelves.
3. **Movies & Series Library:** Poster grid with status badges, resume progress bars, and season/episode drill-down.
4. **Native Player & Info Overlay:** Full-screen AVPlayer controls, Skip Intro / Next Episode, and technical stream details.
5. **Discover & Watchlist:** Personalized catalog shelves with **Add to Watchlist** and status tracking.
