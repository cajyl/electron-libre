import ActivityKit
import SwiftUI
import WidgetKit

/// Le trajet en direct (10/12/2026) : le %, et une seule ligne, la plus utile pour qui conduit (choisie par le
/// serveur). Écran verrouillé, Dynamic Island ; la petite taille sert à la montre (Smart Stack) et à CarPlay (iOS 26).
///
/// En roulant, la voiture peut se taire longtemps (plus de deux heures, `docs/FAITS.md`) : passé 20 min, tout s'éteint, et l'heure du
/// relevé remplace l'arrivée prévue (24/12/2026).
struct TripLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: TripAttributes.self) { context in
            TripActivityView(context: context)
                .activityBackgroundTint(Color.black.opacity(0.75))
                .activitySystemActionForegroundColor(Look.charge)
                .widgetURL(URL(string: "electronlibre://open?path=/%23/voiture"))
        } dynamicIsland: { context in
            let s = context.state, late = s.late(stale: context.isStale)
            return DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Label("\(Fmt.num(s.soc)) %", systemImage: "car.side.fill")
                        .font(.title2.weight(.semibold)).monospacedDigit()
                        .foregroundStyle(late == nil ? Look.tint(s.soc) : Look.text2)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    if let r = s.rangeKM {
                        Text("\(Fmt.num(r)) km").font(.title3).monospacedDigit().foregroundStyle(Look.text2)
                    }
                }
                DynamicIslandExpandedRegion(.bottom) {
                    VStack(alignment: .leading, spacing: 8) {
                        BatteryCells(soc: s.soc, height: 11, gap: 3, lit: late == nil).opacity(late == nil ? 1 : 0.55)
                        TripLine(state: s, late: late)
                        if let late { Text(late.detail.unbreakable).font(.caption).foregroundStyle(Look.text2).lineLimit(2).privacySensitive() }
                    }
                }
            } compactLeading: {
                IslandCar(soc: s.soc, lit: late == nil).opacity(late == nil ? 1 : 0.6).padding(.leading, 3)
            } compactTrailing: {
                VStack(alignment: .trailing, spacing: 2.5) {
                    Text("\(Fmt.num(s.soc)) %").font(.system(size: 13, weight: .semibold)).monospacedDigit()
                        .foregroundStyle(late == nil ? .white : Look.text2)
                    BatteryCells(soc: s.soc, height: 6, gap: 1, lit: late == nil).opacity(late == nil ? 1 : 0.55).frame(width: 45)
                }
                .padding(.trailing, 3)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel("Batterie \(Fmt.num(s.soc)) %" + (late.map { ", \($0.title.lowercasedFirst)" } ?? ""))
            } minimal: {
                Text(Fmt.num(s.soc)).monospacedDigit().foregroundStyle(late == nil ? Look.tint(s.soc) : Look.text2)
            }
            .widgetURL(URL(string: "electronlibre://open?path=/%23/voiture"))
        }
        .supplementalActivityFamilies([.small])
    }
}

private struct TripActivityView: View {
    @Environment(\.activityFamily) private var family
    let context: ActivityViewContext<TripAttributes>

    var body: some View {
        let s = context.state, late = s.late(stale: context.isStale)
        let number: Color = late == nil ? .white : Look.text2
        switch family {
        case .small:
            // la montre et CarPlay : le %, puis la ligne utile
            VStack(alignment: .leading, spacing: 4) {
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    Image(systemName: "car.side.fill").font(.caption).foregroundStyle(late == nil ? Look.tint(s.soc) : Look.text2)
                    Text("\(Fmt.num(s.soc)) %").font(.title3.weight(.semibold)).monospacedDigit().foregroundStyle(number)
                    Spacer(minLength: 0)
                    if let r = s.rangeKM { Text("\(Fmt.num(r)) km").font(.caption).foregroundStyle(Look.text2) }
                }
                Text(late?.title ?? s.line).font(.caption.weight(.medium)).lineLimit(2).minimumScaleFactor(0.85)
                    .foregroundStyle(late == nil && s.tone == "bad" ? Look.red : .white)
                    .privacySensitive(late == nil)
            }
            .padding(10)
            .foregroundStyle(.white)
        default:
            // iOS coupe à 160 points de haut : le nom et la dernière ligne étaient rognés (24/12/2026). Si la ligne utile en prend deux,
            // le détail se réduit, puis s'en va
            ViewThatFits(in: .vertical) {
                full(s, late, number, detail: 2)
                full(s, late, number, detail: 1)
                full(s, late, number, detail: 0)
            }
            .padding(.horizontal, 16).padding(.vertical, 13)
            .foregroundStyle(.white)
        }
    }

    private func full(_ s: TripAttributes.ContentState, _ late: (title: String, detail: String)?, _ number: Color, detail: Int) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            VStack(alignment: .leading, spacing: 0) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Image(systemName: "car.side.fill").foregroundStyle(late == nil ? Look.tint(s.soc) : Look.text2)
                    Text(context.attributes.name).fontWeight(.semibold).lineLimit(1)
                    Spacer()
                    if let r = s.rangeKM { Text("\(Fmt.num(r)) km").monospacedDigit().foregroundStyle(number) }
                }
                .font(.footnote)
                HStack(alignment: .lastTextBaseline, spacing: 2) {
                    Text(Fmt.num(s.soc)).font(.system(size: 38, weight: .semibold)).monospacedDigit().foregroundStyle(number)
                    Text("%").font(.title3.weight(.semibold)).foregroundStyle(Look.text2)
                    Spacer()
                    if late == nil, let a = s.arriveSOC {
                        VStack(alignment: .trailing, spacing: 0) {
                            Text("à l'arrivée").font(.caption).foregroundStyle(Look.text2)
                            Text("\(Fmt.num(a)) %").font(.title3.weight(.semibold)).monospacedDigit()
                        }
                    }
                }
            }
            BatteryCells(soc: s.soc, height: 13, gap: 3, lit: late == nil).opacity(late == nil ? 1 : 0.55)
            VStack(alignment: .leading, spacing: 3) {
                TripLine(state: s, late: late)
                if detail > 0, let sub = late?.detail ?? s.sub {
                    Text(sub.unbreakable).font(.caption).foregroundStyle(Look.text2).lineLimit(late == nil ? 1 : detail).privacySensitive(late != nil)
                }
            }
        }
    }
}

/// La ligne utile : blanche quand tout va bien, avec un signe quand il faut s'arrêter, rouge quand ça presse. Elle peut nommer un
/// lieu : iOS la masque écran verrouillé si tu l'as choisi dans ses réglages. Chiffres trop vieux : l'heure du relevé la remplace.
private struct TripLine: View {
    let state: TripAttributes.ContentState
    let late: (title: String, detail: String)?
    var body: some View {
        Label {
            Text(late?.title ?? state.line.unbreakable).lineLimit(2).privacySensitive(late == nil)
        } icon: {
            Image(systemName: icon)
        }
        .font(.subheadline.weight(.semibold))
        .foregroundStyle(late == nil && state.tone == "bad" ? Look.red : .white)
    }

    private var icon: String {
        if late != nil { return "clock" }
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
                                eta: .now.addingTimeInterval(2400), updated: .now, measured: .now)
    TripAttributes.ContentState(soc: 71, rangeKM: 286, line: "Arrivée à Chamrousse vers 18 h 40 avec 52 %",
                                sub: "31 km depuis le départ, 19,6 kWh/100", tone: "ok", arriveSOC: 52,
                                eta: .now.addingTimeInterval(2400), updated: .now, measured: .now.addingTimeInterval(-3000))
}
