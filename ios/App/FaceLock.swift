import LocalAuthentication
import SwiftUI

/// Face ID pour ouvrir l'appli (réglage de Plus) : elle lance la clim et fait klaxonner, elle se protège d'un iPhone
/// laissé déverrouillé. Le code de l'iPhone sert de secours, on ne peut pas s'enfermer dehors (8/12/2026).
struct FaceLock: ViewModifier {
    @Environment(Store.self) private var store
    @AppStorage("faceid") private var enabled = false
    @Environment(\.scenePhase) private var phase
    @State private var locked = UserDefaults.standard.bool(forKey: "faceid")
    /// La question ne se pose qu'à l'ouverture : refermée par « Plus tard », elle rend l'appli active, et se reposait aussitôt
    /// (24/12/2026). Ensuite, c'est le bouton « Déverrouiller ».
    @State private var away = true

    func body(content: Content) -> some View {
        content
            .onChange(of: phase, initial: true) { _, p in
                if p == .background { away = true; if enabled { locked = true } }
                if p == .active, away { away = false; if locked, enabled { unlock() } }
            }
            .onChange(of: locked && enabled, initial: true) { _, v in
                store.locked = v
                // le verrou est une fenêtre à part, au-dessus de tout : une feuille ou une question restée ouverte
                // (clim, klaxon, réglages du serveur) ne passe pas devant (relecture de sécurité du 8/12/2026)
                if v { LockWindow.shared.show { unlock() } } else { LockWindow.shared.hide() }
            }
    }

    private func unlock() {
        let ctx = LAContext()
        ctx.localizedCancelTitle = "Plus tard"
        ctx.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: "Ouvrir Électron libre") { ok, _ in
            Task { @MainActor in if ok { locked = false } }
        }
    }

    /// Le réglage n'est proposé que si l'iPhone sait authentifier (Face ID, Touch ID ou code).
    static var available: Bool { LAContext().canEvaluatePolicy(.deviceOwnerAuthentication, error: nil) }
}

/// La fenêtre du verrou, au niveau des alertes et au-dessus : rien de l'appli ne la recouvre, et c'est elle que
/// montre l'écran des applis ouvertes.
@MainActor
final class LockWindow {
    static let shared = LockWindow()
    private var window: UIWindow?

    func show(unlock: @escaping () -> Void) {
        guard window == nil,
              let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first
        else { return }
        let w = UIWindow(windowScene: scene)
        w.windowLevel = .alert + 1
        let host = UIHostingController(rootView: LockScreen(unlock: unlock))
        host.view.backgroundColor = .black
        w.rootViewController = host
        w.makeKeyAndVisible()
        window = w
    }

    func hide() {
        guard let w = window else { return }
        window = nil
        UIView.animate(withDuration: 0.25, animations: { w.alpha = 0 }, completion: { _ in
            w.isHidden = true
            w.windowScene?.windows.first(where: { $0.windowLevel == .normal && !$0.isHidden })?.makeKey()  // l'appli reprend la main
        })
    }
}

private struct LockScreen: View {
    let unlock: () -> Void
    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            VStack(spacing: 18) {
                Image(systemName: "bolt.car").font(.system(size: 48, weight: .thin)).foregroundStyle(Look.energyGlyph)
                Text("Électron libre").font(.title2.weight(.semibold))
                Button("Déverrouiller", action: unlock).buttonStyle(GlowButton()).frame(maxWidth: 240)
            }
        }
    }
}

extension View {
    func faceLock() -> some View { modifier(FaceLock()) }
}
