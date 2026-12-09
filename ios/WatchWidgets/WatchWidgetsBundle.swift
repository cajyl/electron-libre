import SwiftUI
import WidgetKit

/// Les complications de la montre : le même widget Batterie, dans les formats du cadran.
@main
struct ElectronLibreWatchWidgets: WidgetBundle {
    var body: some Widget {
        BatteryWidget()
    }
}
