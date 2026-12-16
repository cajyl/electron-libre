import SwiftUI

@main
struct ElectronLibreApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate  // jeton d'Apple, réveil discret
    @State private var store = Store.shared
    @Environment(\.scenePhase) private var phase

    init() {
        PhoneLink.shared.start()  // tôt : la montre peut réveiller l'appli pour une commande
        Server.keepKeyOnThisDevice()
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .faceLock()  // Face ID pour ouvrir l'appli, si réglé dans Plus
                .environment(store)
                .preferredColorScheme(.dark)
                .tint(Look.accent)
                .task { await store.refresh(); await store.prefetch(); await Push.shared.sync() }
                .onOpenURL { url in store.askPair(url) }  // le QR code vu par l'appareil photo : confirmé avant tout
                .onChange(of: phase) { _, p in
                    // au retour dans l'appli : la voiture d'abord, puis les autres onglets en arrière-plan
                    if p == .active { Task { await store.refresh(); await store.prefetch() } }
                    if p == .background { Store.scheduleBackgroundRefresh() }
                }
        }
        // le relevé en arrière-plan : la pastille de l'icône et les widgets suivent la voiture sans ouvrir l'appli
        .backgroundTask(.appRefresh(Store.backgroundTaskID)) {
            Store.scheduleBackgroundRefresh()
            await store.refresh()
        }
    }
}
