# NoAltTap

A Windows music control overlay for YouTube Music, YouTube, Spotify, and Apple Music.

## Version 1.2.7

- Fixed the Chrome DevTools WebSocket connection used by playback controls and track metadata; it now uses Python's standard library instead of a missing third-party package.
- The shared browser bridge supports YouTube Music, YouTube, Spotify, and Apple Music.
- The app keeps its own Chrome profile. Sign in once in that profile; Chrome can reuse the saved session on later launches. No password is stored by NoAltTap.
- Playlist discovery and media-session elapsed-time fallback remain enabled.
- Connection and sign-in indicators show green for confirmed success and red when unavailable or disconnected; yellow is reserved for an in-progress check.
- Native player apps receive Windows media-key controls where the app supports them. Track title and duration are currently read from connected browser tabs. Windows reserves native-app session metadata for packaged apps with the `globalMediaControl` capability; this portable EXE does not request that capability.
- Previous/next track controls use visible, enabled player buttons before falling back to Windows media keys. Alt+N multi-tap recognition allows 800 ms between taps.
- Album artwork now falls back to visible service-specific cover images when the browser media session does not provide artwork.
- Replaced the size slider with a bottom-right handle that directly resizes the frameless window as you drag. The window dimensions are saved and restored on the next launch.
- Redesigned the overlay with an editorial album-cover look: warm pale-gray paper tones, strong black typography, restrained controls, and the exact NoAltTap wordmark.

## Download and run

Download `NoAltTap.exe` from the [latest GitHub release](https://github.com/1220yoochan-collab/NoAltTap/releases/latest) and run it. Python is not required.

## Controls

- Choose YouTube Music, YouTube, Spotify, or Apple Music from the service row.
- Click **로그인** to open that service in the app's controlled Chrome profile. The status changes between checking, logged in, and not logged in based on the service page.
- Use play/pause, previous/next, seeking, volume, and the playlist drawer from the overlay.
- The horizontal player bar reads the active browser tab's track title, artist, album art, elapsed time, and total length.
- Drag the diagonal grip at the bottom-right corner to resize the overlay. The window size is saved automatically.
- `Alt+N`: once toggles playback, twice within 800 ms skips to the next track, three times goes to the previous track.
- Only one NoAltTap app instance runs at a time. Chrome requests are serialized so the 0.9-second status polling cannot flood the debugging connection.

## Browser connection

NoAltTap opens a dedicated Chrome profile so Google, Spotify, and Apple sign-in can use their normal browser flows. Chrome's automatically assigned local debugging port is read from its profile and reused after app restarts. If an older Chrome process has the original profile locked without debugging enabled, NoAltTap starts an isolated controlled profile instead; sign in once in that profile. Chrome keeps that profile's session cookies, so later launches can reuse the login while the session remains valid. NoAltTap does not save passwords or copy cookies from your normal Chrome profile. The horizontal player bar reads track and time metadata from the connected service tab.

## Automatic updates

NoAltTap checks the public GitHub releases feed when it starts. It verifies the downloaded EXE against the release's SHA-256 asset and applies the update after the app closes. Start the same shortcut again to use the update.
