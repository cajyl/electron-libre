import SwiftUI
import WidgetKit

@main
struct ElectronLibreWidgets: WidgetBundle {
    init() { Net.wipeOldCache() }  // les versions d'avant y laissaient des réponses du serveur en clair
    var body: some Widget {
        BatteryWidget()
        StationsWidget()
        ChargeLiveActivity()
        TripLiveActivity()
        BatteryControl()
        ClimateControl()
        LightsControl()
    }
}
