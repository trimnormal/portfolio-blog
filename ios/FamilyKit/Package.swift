// swift-tools-version: 5.10
// Everything in the iOS app that doesn't need UIKit: API client, models, sign-in handoff,
// photo re-encoding, voice protocol and audio. Builds and tests on macOS with `swift test`.
import PackageDescription

let package = Package(
    name: "FamilyKit",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [.library(name: "FamilyKit", targets: ["FamilyKit"])],
    targets: [
        .target(name: "FamilyKit"),
        .testTarget(name: "FamilyKitTests", dependencies: ["FamilyKit"]),
    ]
)
