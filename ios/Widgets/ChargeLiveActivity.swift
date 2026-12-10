import ActivityKit
import SwiftUI
import WidgetKit

/// La charge en direct : écran verrouillé, Dynamic Island (et CarPlay sur iOS 26).
struct ChargeLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: ChargeAttributes.self) { context in
            LockScreen(context: context)
                .activityBackgroundTint(Color.black.opacity(0.75))
                .activitySystemActionForegroundColor(Look.charge)
        } dynamicIsland: { context in
            let s = context.state
            return DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Label("\(Fmt.num(s.soc)) %", systemImage: "bolt.fill")
                        .font(.title2.weight(.semibold)).monospacedDigit()
                        .foregroundStyle(Look.charge).glow()
                }
                DynamicIslandExpandedRegion(.trailing) {
                    if let p = s.powerKW {
                        Text("\(Fmt.num(p, 1)) kW").font(.title3).monospacedDigit().foregroundStyle(Look.text2)
                    }
                }
                DynamicIslandExpandedRegion(.bottom) {
                    VStack(alignment: .leading, spacing: 8) {
                        LightLine(soc: s.soc, height: 4)
                        Footline(state: s, station: context.attributes.station)
                    }
                }
            } compactLeading: {
                Image(systemName: "bolt.fill").foregroundStyle(Look.charge).glow()
            } compactTrailing: {
                Text("\(Fmt.num(s.soc)) %").monospacedDigit().foregroundStyle(Look.charge)
            } minimal: {
                Text(Fmt.num(s.soc)).monospacedDigit().foregroundStyle(Look.charge)
            }
        }
        .supplementalActivityFamilies([.small])  // la montre (Smart Stack) et CarPlay (iOS 26)
    }
}

private struct LockScreen: View {
    @Environment(\.activityFamily) private var family
    let context: ActivityViewContext<ChargeAttributes>
    var body: some View {
        let s = context.state
        if family == .small {
            VStack(alignment: .leading, spacing: 4) {
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    Image(systemName: context.attributes.dc ? "bolt.fill" : "powerplug.fill").font(.caption)
                        .foregroundStyle(Look.charge)
                    Text("\(Fmt.num(s.soc)) %").font(.title3.weight(.semibold)).monospacedDigit()
                    Spacer(minLength: 0)
                    if let p = s.powerKW { Text("\(Fmt.num(p, 1)) kW").font(.caption).foregroundStyle(Look.text2) }
                }
                Footline(state: s, station: context.attributes.station)
            }
            .padding(10)
            .foregroundStyle(.white)
        } else {
            full(s).padding(16)
        }
    }

    private func full(_ s: ChargeAttributes.ContentState) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                Image(systemName: context.attributes.dc ? "bolt.fill" : "powerplug.fill").foregroundStyle(Look.charge).glow()
                Text(context.attributes.station).font(.subheadline.weight(.semibold)).lineLimit(1)
                Spacer()
                if let p = s.powerKW { Text("\(Fmt.num(p, 1)) kW").font(.subheadline).monospacedDigit() }
            }
            HStack(alignment: .firstTextBaseline, spacing: 2) {
                Text(Fmt.num(s.soc)).font(.system(size: 40, weight: .semibold)).monospacedDigit()
                Text("%").font(.title3.weight(.semibold)).foregroundStyle(Look.text2)
                Spacer()
                if let t = s.target, let eta = s.etaTarget, eta > .now {
                    VStack(alignment: .trailing, spacing: 0) {
                        Text("\(t) % dans").font(.caption).foregroundStyle(Look.text2)
                        Text(timerInterval: Date.now...eta, countsDown: true).font(.title3).monospacedDigit()
                            .multilineTextAlignment(.trailing)
                    }
                }
            }
            LightLine(soc: s.soc, height: 5)
            Footline(state: s, station: nil)
        }
        .foregroundStyle(.white)
    }
}

private struct Footline: View {
    let state: ChargeAttributes.ContentState
    let station: String?
    var body: some View {
        HStack {
            if let u = state.unplugBy {
                Label {
                    Text("Débrancher avant \(u, style: .time)")
                } icon: { Image(systemName: "clock") }
                .foregroundStyle(.white)
            } else if let t = state.target, let e = state.etaTarget {
                Text("\(t) % vers \(e, style: .time)")
            } else if let station {
                Text(station)
            }
            Spacer()
        }
        .font(.caption.weight(.medium))
    }
}

#Preview("Charge", as: .content, using: ChargeAttributes(station: "Parking du Marché", dc: true)) {
    ChargeLiveActivity()
} contentStates: {
    ChargeAttributes.ContentState(soc: 64, target: 80, etaTarget: .now.addingTimeInterval(1500),
                                  unplugBy: .now.addingTimeInterval(2400), powerKW: 21.5)
}
