import SwiftUI

@main
struct OmakasePlusPhoneApp: App {
#if DEBUG
    private let syntheticPrototype = ProcessInfo.processInfo.arguments.contains("-OmakaseSyntheticPrototype")
#endif

    var body: some Scene {
        WindowGroup {
            Group {
#if DEBUG
                if syntheticPrototype {
                    PrototypeLibrary()
                        .tint(.purple)
                } else {
                    PhoneRootView()
                        .tint(.appAccent)
                }
#else
                PhoneRootView()
                    .tint(.appAccent)
#endif
            }
            .preferredColorScheme(.dark)
            // An iPhone app does not need scroll bars; hide them in every ScrollView and List.
            .scrollIndicators(.hidden)
        }
    }
}
