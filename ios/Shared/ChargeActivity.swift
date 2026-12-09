#if os(iOS)
import ActivityKit
import Foundation

/// L'activité en direct d'une charge : écran verrouillé, Dynamic Island, et CarPlay sur iOS 26.
struct ChargeAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        var soc: Double
        var target: Int?
        var etaTarget: Date?
        var unplugBy: Date?
        var powerKW: Double?
    }

    var station: String
    var dc: Bool
}
#endif
