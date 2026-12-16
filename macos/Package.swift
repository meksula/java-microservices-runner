// swift-tools-version:5.9
import PackageDescription

var products: [Product] = []
var targets: [Target] = [
    .target(name: "JMRCore"),
    .testTarget(name: "JMRCoreTests", dependencies: ["JMRCore"]),
]

#if os(macOS)
products.append(.executable(name: "JMR", targets: ["JMR"]))
targets.append(.executableTarget(name: "JMR", dependencies: ["JMRCore"]))
#endif

let package = Package(
    name: "JMR",
    platforms: [.macOS(.v13)],
    products: products,
    targets: targets
)
