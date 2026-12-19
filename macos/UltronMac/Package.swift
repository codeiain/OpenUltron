// swift-tools-version:5.10
import PackageDescription

let package = Package(
    name: "UltronMac",
    platforms: [.macOS(.v14)],
    targets: [
        .target(name: "UltronCore"),
        .executableTarget(name: "UltronMac", dependencies: ["UltronCore"]),
        .testTarget(name: "UltronCoreTests", dependencies: ["UltronCore"]),
    ]
)
