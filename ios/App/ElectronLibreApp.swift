import SwiftUI

@main
struct ElectronLibreApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate  // jeton d'Apple, réveil discret
    @State private var store = Store.shared
    @Environment(\.scenePhase) private var phase

    init() {
        PhoneLink.shared.start()  // tôt : la montre peut réveiller l'appli pour une commande
        Server.keepKeyOnThisDevice()
        Server.nameKeyHome()
        Net.wipeOldCache()
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .faceLock()  // Face ID pour ouvrir l'appli, si réglé dans Plus
                .environment(store)
                .preferredColorScheme(.dark)
                .tint(Look.accent)
                .task { await store.refresh(); await store.prefetch(); await Push.shared.sync(); await Push.shared.checkAlerts() }
                .onOpenURL { url in store.open(url) }  // une notification, ou le QR code vu par l'appareil photo
                .onChange(of: phase) { _, p in
                    // au retour dans l'appli : la voiture d'abord, puis les autres onglets en arrière-plan
                    if p == .active { store.tick(); Task { await store.refresh(); await store.prefetch(); await Push.shared.checkAlerts() } }
                    if p == .background { Store.scheduleBackgroundRefresh() }
                }
                .task(id: phase) { await follow() }
        }
        // le relevé en arrière-plan : la pastille de l'icône et les widgets suivent la voiture sans ouvrir l'appli
        .backgroundTask(.appRefresh(Store.backgroundTaskID)) {
            Store.scheduleBackgroundRefresh()
            await store.refresh()
        }
    }

    /// Écran ouvert, la voiture se relève toute seule : chaque minute comme l'appli web, deux fois plus souvent en charge. Une
    /// voiture débranchée restait « En charge » tant qu'on ne quittait pas l'appli (24/12/2026).
    private func follow() async {
        while phase == .active {
            // serveur injoignable : on réessaie plus vite, c'est là qu'on regarde l'écran
            try? await Task.sleep(for: .seconds(store.error != nil ? 20 : store.glance?.charging == true ? 30 : 60))
            guard !Task.isCancelled else { return }
            // la démonstration d'une activité périmée se joue sans relève
            if Server.isDemo, ["demoCharge", "demoTrajet"].contains(where: { Server.shared.string(forKey: $0) == "perime" }) { continue }
            await store.refresh()
        }
    }
}
