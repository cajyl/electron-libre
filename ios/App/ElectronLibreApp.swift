import SwiftUI

@main
struct ElectronLibreApp: App {
    @State private var store = Store()
    @Environment(\.scenePhase) private var phase

    init() {
        PhoneLink.shared.start()  // tôt : la montre peut réveiller l'appli pour une commande
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .faceLock()  // Face ID pour ouvrir l'appli, si réglé dans Plus
                .environment(store)
                .preferredColorScheme(.dark)
                .tint(Look.charge)
                .task { await store.refresh(); await store.prefetch() }
                .onOpenURL { url in store.askPair(url) }  // le QR code vu par l'appareil photo : confirmé avant tout
                .onChange(of: phase) { _, p in
                    // au retour dans l'appli : la voiture d'abord, puis les autres onglets en arrière-plan
                    if p == .active { Task { await store.refresh(); await store.prefetch() } }
                }
        }
    }
}
