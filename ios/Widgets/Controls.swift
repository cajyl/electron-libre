import AppIntents
import SwiftUI
import WidgetKit

/// Les commandes du Centre de contrôle, de l'écran verrouillé et du bouton Action (10/12/2026). Chacun ajoute celles
/// qu'il veut (rien n'apparaît tout seul) ; la clim et les feux demandent un iPhone déverrouillé.

struct BatteryControl: ControlWidget {
    var body: some ControlWidgetConfiguration {
        StaticControlConfiguration(kind: "controle.batterie", provider: BatteryValue()) { soc in
            ControlWidgetButton(action: OpenCarIntent()) {
                Label(soc >= 0 ? "\(soc) %" : "Batterie", systemImage: "bolt.car")
            }
        }
        .displayName("Batterie de la voiture")
        .description("Le % de la voiture ; un toucher ouvre l'appli.")
    }
}

/// Le % affiché sur la commande : celui du serveur, sinon le dernier reçu.
struct BatteryValue: ControlValueProvider {
    var previewValue: Int { 62 }

    func currentValue() async throws -> Int {
        let g = (try? await API().glance()) ?? Server.cached
        return g?.car.soc.map { Int($0.rounded()) } ?? -1
    }
}

struct ClimateControl: ControlWidget {
    var body: some ControlWidgetConfiguration {
        StaticControlConfiguration(kind: "controle.clim") {
            ControlWidgetButton(action: StartClimateIntent()) {
                Label("Clim", systemImage: "fan")
            }
        }
        .displayName("Lancer la clim")
        .description("Chauffe ou rafraîchit la voiture à la température réglée sur ton serveur.")
    }
}

struct LightsControl: ControlWidget {
    var body: some ControlWidgetConfiguration {
        StaticControlConfiguration(kind: "controle.feux") {
            ControlWidgetButton(action: FlashLightsIntent()) {
                Label("Feux", systemImage: "light.beacon.max")
            }
        }
        .displayName("Retrouver la voiture")
        .description("Fait clignoter les feux, sans klaxonner.")
    }
}

/// Le jeton des widgets (iOS 26) : le serveur s'en sert pour dire « le % a changé », iOS relit alors le résumé.
struct WidgetPush: WidgetPushHandler {
    func pushTokenDidChange(_ pushInfo: WidgetPushInfo, widgets: [WidgetInfo]) {
        let hex = pushInfo.token.hex
        Server.shared.set(hex, forKey: PushEnv.widgetsTokenKey)
        Task {
            _ = try? await API().registerPush(["bundle": PushEnv.appBundle, "env": PushEnv.current, "widgets_token": hex])
        }
    }
}
