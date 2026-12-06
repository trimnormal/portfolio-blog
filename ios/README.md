# Family Apps for iOS

A native iPhone app for the family apps: kitchen inventory, shopping list, and the household
assistant (typed chat, up to 5 photos per message with proposal cards, and voice). It calls the
same API as the web pages under `/app/*`. See [`docs/api.md`](../docs/api.md).

- `FamilyKit/`: Swift package with everything that doesn't need UIKit: API client, models,
  sign-in handoff, photo re-encoding (drops EXIF/GPS), voice protocol, mic resampling and
  playback, and the screens' models. `swift test` runs on a Mac without Xcode.
- `FamilyApps/`: the SwiftUI app (tabs: Kitchen, Shopping, Assistant, Account).
- `project.yml`: [XcodeGen](https://github.com/yonaskolb/XcodeGen) spec. The `.xcodeproj` is
  generated and gitignored.

## Sign-in

The app opens `/api/auth/native/login` in an `ASWebAuthenticationSession` (passkey or email code
on `auth.<domain>`). The callback hands back a 60 s token through `familyapps://`, and the app
redeems it with its own PKCE verifier for the usual 14-day session token, which is kept in the
Keychain. Details: [ADR 0016](../docs/adr/0016-native-app-sign-in-handoff.md).

## Build and install (free provisioning)

1. Install Xcode, then `brew install xcodegen`.
2. `cp ios/Local.xcconfig.example ios/Local.xcconfig` and fill in your Personal Team ID and a
   unique bundle prefix. It's gitignored; never commit it.
3. `cd ios && xcodegen && open FamilyApps.xcodeproj`
4. Plug in the iPhone, pick it as the run destination, and Run. The first time, trust the
   developer profile on the phone: Settings › General › VPN & Device Management.

Free provisioning limits: **the app stops launching after 7 days** (run it from Xcode again to
renew), at most 3 devices, and no push notifications or associated domains.

## Tests

```sh
cd ios/FamilyKit && swift test     # models, PKCE, requests, multipart, PCM, voice protocol, photos
```

CI (`.github/workflows/ios.yml`) also builds the app for the simulator, unsigned.
