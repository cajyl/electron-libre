import AppIntents

/// Les phrases que Siri comprend sans réglage (10/12/2026) ; elles apparaissent aussi dans l'appli Raccourcis et se
/// posent sur le bouton Action. Chaque phrase contient le nom de l'appli : c'est la règle d'Apple.
struct ElectronShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: BatteryIntent(),
                    phrases: ["Batterie de la voiture avec \(.applicationName)", "\(.applicationName) batterie",
                              "Combien de batterie dans la voiture avec \(.applicationName)"],
                    shortTitle: "Batterie", systemImageName: "bolt.car")
        AppShortcut(intent: ChargeCheckIntent(),
                    phrases: ["Est-ce que ça charge avec \(.applicationName)", "\(.applicationName) est-ce que ça charge",
                              "Est-ce que la voiture charge avec \(.applicationName)"],
                    shortTitle: "Ça charge ?", systemImageName: "bolt.badge.checkmark")
        AppShortcut(intent: StartClimateIntent(),
                    phrases: ["Chauffe la voiture avec \(.applicationName)", "Lance la clim avec \(.applicationName)"],
                    shortTitle: "Lancer la clim", systemImageName: "fan")
        AppShortcut(intent: StopClimateIntent(),
                    phrases: ["Arrête la clim avec \(.applicationName)"],
                    shortTitle: "Arrêter la clim", systemImageName: "stop.circle")
        AppShortcut(intent: FlashLightsIntent(),
                    phrases: ["Retrouve la voiture avec \(.applicationName)",
                              "Fais clignoter la voiture avec \(.applicationName)"],
                    shortTitle: "Retrouver la voiture", systemImageName: "light.beacon.max")
        AppShortcut(intent: CarAwakeIntent(),
                    phrases: ["Je prends la voiture avec \(.applicationName)"],
                    shortTitle: "Je prends la voiture", systemImageName: "car.side")
    }
}
