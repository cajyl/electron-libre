import ActivityKit
import SwiftUI
import WidgetKit

/// Le trajet en direct (10/12/2026) : le %, et une seule ligne, la plus utile pour qui conduit (choisie par le
/// serveur). Écran verrouillé, Dynamic Island ; la petite taille sert à la montre (Smart Stack) et à CarPlay (iOS 26).
struct TripLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: TripAttributes.self) { context in
            TripActivityView(context: context)
                .activityBackgroundTint(Color.black.opacity(0.75))
                .activitySystemActionForegroundColor(Look.charge)
        } dynamicIsland: { context in
            let s = context.state
            return DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Label("\(Fmt.num(s.soc)) %", systemImage: "car.side.fill")
                        .font(.title2.weight(.semibold)).monospacedDigit()
                        .foregroundStyle(Look.tint(s.soc)).glow()
                }
                DynamicIslandExpandedRegion(.trailing) {
                    if let r = s.rangeKM {
                        Text("\(Fmt.num(r)) km").font(.title3).monospacedDigit().foregroundStyle(Look.text2)
                    }
                }
                DynamicIslandExpandedRegion(.bottom) {
                    VStack(alignment: .leading, spacing: 8) {
                        LightLine(soc: s.soc, height: 4)
                        TripLine(state: s)
                    }
                }
            } compactLeading: {
                Image(systemName: "car.side.fill").foregroundStyle(Look.tint(s.soc)).glow()
            } compactTrailing: {
                Text("\(Fmt.num(s.soc)) %").monospacedDigit().foregroundStyle(Look.tint(s.soc))
            } minimal: {
                Text(Fmt.num(s.soc)).monospacedDigit().foregroundStyle(Look.tint(s.soc))
            }
        }
        .supplementalActivityFamilies([.small])
    }
}

private struct TripActivityView: View {
    @Environment(\.activityFamily) private var family
    let context: ActivityViewContext<TripAttributes>

    var body: some View {
        let s = context.state
        switch family {
        case .small:
            // la montre et CarPlay : le %, puis la ligne utile
            VStack(alignment: .leading, spacing: 4) {
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    Image(systemName: "car.side.fill").font(.caption).foregroundStyle(Look.tint(s.soc))
                    Text("\(Fmt.num(s.soc)) %").font(.title3.weight(.semibold)).monospacedDigit()
                    Spacer(minLength: 0)
                    if let r = s.rangeKM { Text("\(Fmt.num(r)) km").font(.caption).foregroundStyle(Look.text2) }
                }
                Text(s.line).font(.caption.weight(.medium)).lineLimit(2).minimumScaleFactor(0.85)
                    .foregroundStyle(s.tone == "bad" ? Look.red : .white)
            }
            .padding(10)
            .foregroundStyle(.white)
        default:
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .firstTextBaseline) {
                    Image(systemName: "car.side.fill").foregroundStyle(Look.tint(s.soc)).glow()
                    Text(context.attributes.name).font(.subheadline.weight(.semibold)).lineLimit(1)
                    Spacer()
                    if let r = s.rangeKM { Text("\(Fmt.num(r)) km").font(.subheadline).monospacedDigit() }
                }
                HStack(alignment: .firstTextBaseline, spacing: 2) {
                    Text(Fmt.num(s.soc)).font(.system(size: 40, weight: .semibold)).monospacedDigit()
                    Text("%").font(.title3.weight(.semibold)).foregroundStyle(Look.text2)
                    Spacer()
                    if let a = s.arriveSOC {
                        VStack(alignment: .trailing, spacing: 0) {
                            Text("à l'arrivée").font(.caption).foregroundStyle(Look.text2)
                            Text("\(Fmt.num(a)) %").font(.title3.weight(.semibold)).monospacedDigit()
                        }
                    }
                }
                LightLine(soc: s.soc, height: 5)
                TripLine(state: s)
                if let sub = s.sub {
                    Text(sub.unbreakable).font(.caption).foregroundStyle(Look.text2).lineLimit(1)
                }
            }
            .padding(16)
            .foregroundStyle(.white)
        }
    }
}

/// La ligne utile : blanche quand tout va bien, avec un signe quand il faut s'arrêter, rouge quand ça presse.
private struct TripLine: View {
    let state: TripAttributes.ContentState
    var body: some View {
        Label {
            Text(state.line.unbreakable).lineLimit(2)
        } icon: {
            Image(systemName: icon)
        }
        .font(.subheadline.weight(.semibold))
        .foregroundStyle(state.tone == "bad" ? Look.red : .white)
    }

    private var icon: String {
        switch state.tone {
        case "bad": return "exclamationmark.triangle.fill"
        case "warn": return "bolt.circle"
        default: return state.arriveSOC != nil ? "flag.checkered" : "location.north.line"
        }
    }
}

#Preview("Trajet", as: .content, using: TripAttributes(name: "R5 E-Tech", startSOC: 78)) {
    TripLiveActivity()
} contentStates: {
    TripAttributes.ContentState(soc: 71, rangeKM: 286, line: "Arrivée à Chamrousse vers 18 h 40 avec 52 %",
                                sub: "31 km depuis le départ, 19,6 kWh/100", tone: "ok", arriveSOC: 52,
                                eta: .now.addingTimeInterval(2400), updated: .now)
}
