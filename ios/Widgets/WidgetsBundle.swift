import SwiftUI
import WidgetKit

@main
struct ElectronLibreWidgets: WidgetBundle {
    var body: some Widget {
        BatteryWidget()
        ChargeLiveActivity()
        TripLiveActivity()
        BatteryControl()
        ClimateControl()
        LightsControl()
    }
}
