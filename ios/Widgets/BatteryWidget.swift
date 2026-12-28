import SwiftUI
import WidgetKit

struct GlanceEntry: TimelineEntry {
    let date: Date
    let glance: Glance?
    var stale = false
}

/// Demande le résumé au serveur ; à défaut, le dernier reçu par l'appli ou un widget.
struct GlanceProvider: TimelineProvider {
    func placeholder(in context: Context) -> GlanceEntry { GlanceEntry(date: .now, glance: .sample) }

    func getSnapshot(in context: Context, completion: @escaping (GlanceEntry) -> Void) {
        completion(GlanceEntry(date: .now, glance: context.isPreview ? (Server.cached ?? .sample) : Server.cached))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<GlanceEntry>) -> Void) {
        #if os(watchOS)
        // la montre n'est pas sur Tailscale : elle affiche le dernier résumé que l'iPhone lui a donné
        completion(Timeline(entries: Self.entries(GlanceEntry(date: .now, glance: Server.cached)), policy: .after(.now.addingTimeInterval(30 * 60))))
        #else
        Task {
            var entry: GlanceEntry
            do {
                // l'appli vient de relever et réveille tous les widgets : pas besoin de redemander la même chose au serveur
                var g = Server.fresh
                if g == nil { g = try await API().glance() }
                entry = GlanceEntry(date: .now, glance: g)
            } catch {
                entry = GlanceEntry(date: .now, glance: Server.cached, stale: true)
            }
            // en charge, le % bouge vite : WidgetKit garde la main sur la cadence réelle (budget quotidien)
            let charging = entry.glance?.car.charging == true
            let next = Date.now.addingTimeInterval(charging ? 5 * 60 : 20 * 60)
            completion(Timeline(entries: Self.entries(entry), policy: .after(next)))
        }
        #endif
    }

    /// iOS rafraîchit quand il veut : en charge, une seconde entrée est prête pour le moment où l'information sera trop
    /// vieille, et le widget cesse alors de dire « ça charge » tout seul.
    private static func entries(_ e: GlanceEntry) -> [GlanceEntry] {
        guard let g = e.glance, g.phase(at: e.date) == .charging, let sent = Fmt.date(g.updated_at) else { return [e] }
        return [e, GlanceEntry(date: max(e.date, sent).addingTimeInterval(Glance.chargeStaleAfter + 60), glance: g, stale: true)]
    }
}

struct BatteryWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "batterie", provider: GlanceProvider()) { entry in
            BatteryWidgetView(entry: entry)
                .containerBackground(for: .widget) { WidgetBackground(charging: entry.glance?.phase(at: entry.date) == .charging) }
                .widgetURL(URL(string: "electronlibre://open?path=/%23/voiture"))  // sa voiture, pas le garage
        }
        .configurationDisplayName("Batterie")
        .description("Le % de la voiture, l'autonomie et ce qui compte maintenant.")
        #if os(watchOS)
        .supportedFamilies([.accessoryCircular, .accessoryRectangular, .accessoryInline, .accessoryCorner])
        #else
        .supportedFamilies([.systemSmall, .systemMedium, .accessoryCircular, .accessoryRectangular, .accessoryInline])
        .pushHandler(WidgetPush.self)  // le serveur dit « le % a changé » (iOS 26, notifications d'Apple)
        #endif
    }
}

/// Le fond des widgets d'Apple en mode sombre : noir uni, sans lueur (10/12/2026). Pendant une charge, il est cerné de
/// lumière : ce qu'Augustin voulait pour l'icône (22/12/2026), qu'iOS ne laisse pas changer toute seule.
struct WidgetBackground: View {
    let charging: Bool
    var body: some View {
        Color.black.overlay {
            if charging {
                ContainerRelativeShape()
                    .strokeBorder(LinearGradient(colors: [Look.chargeIce, Look.charge, Look.chargeDeep, Look.charge], startPoint: .topLeading, endPoint: .bottomTrailing),
                                  lineWidth: 4)
            }
        }
    }
}

struct BatteryWidgetView: View {
    @Environment(\.widgetFamily) private var family
    let entry: GlanceEntry

    var body: some View {
        if let g = entry.glance {
            switch family {
            case .accessoryCircular: Circular(g: g, date: entry.date)
            case .accessoryRectangular: Rectangular(g: g, date: entry.date)
            case .accessoryInline: Text(inline(g))
            #if os(watchOS)
            case .accessoryCorner:
                Text("\(Fmt.num(g.car.soc))%").monospacedDigit()
                    .widgetLabel { Gauge(value: (g.car.soc ?? 0) / 100) { EmptyView() }.tint(Look.charge) }
            default: Circular(g: g, date: entry.date)
            #else
            // fond toujours noir : écriture claire quel que soit le mode de l'iPhone
            case .systemMedium: Medium(g: g, stale: entry.stale, date: entry.date).foregroundStyle(.white).environment(\.colorScheme, .dark)
            default: Small(g: g, stale: entry.stale, date: entry.date).foregroundStyle(.white).environment(\.colorScheme, .dark)
            #endif
            }
        } else {
            VStack(alignment: .leading, spacing: 6) {
                Image(systemName: "bolt.car")
                #if os(watchOS)
                Text("Ouvre Électron libre sur l'iPhone.").font(.caption)
                #else
                Text("Ouvre Électron libre pour relier ta voiture.").font(.caption)
                #endif
            }
            // même fond noir que le reste du widget : écriture claire aussi quand l'iPhone est en mode clair
            .foregroundStyle(.white)
            .environment(\.colorScheme, .dark)
        }
    }

    private func inline(_ g: Glance) -> String {
        let s = "\(Fmt.num(g.car.soc)) %, \(Fmt.num(g.car.range_km)) km"
        // sur une ligne de texte, un pictogramme par état : ⚡ seulement quand le courant passe
        switch g.phase(at: entry.date) {
        case .charging: return "⚡ " + (g.charge?.speedText.map { "\(Fmt.num(g.car.soc)) %, \($0)" } ?? s)
        case .stopped: return "\(Fmt.num(g.car.soc)) %, ne charge pas"
        case .silent: return "\(Fmt.num(g.car.soc)) %, sans nouvelle"
        default: return s
        }
    }
}

private struct Small: View {
    let g: Glance
    let stale: Bool
    let date: Date
    var showStatus = true
    private var phase: ChargePhase? { g.phase(at: date) }
    var body: some View {
        let (line, color) = Status.line(g, at: date)
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Image(systemName: phase?.symbol ?? "car.side")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(phase?.light ?? AnyShapeStyle(Look.text2))
                if phase == .charging || phase == .stopped, let v = g.charge?.speedText {
                    Text(v).font(.caption.weight(.semibold)).monospacedDigit()
                        .foregroundStyle(g.charge?.stuck == true || g.charge?.speed_tone == "bad" ? Look.red : .white)
                }
                Spacer()
                if stale { Image(systemName: "wifi.slash").font(.caption2).foregroundStyle(Look.text2).accessibilityLabel("Serveur injoignable") }
            }
            Spacer(minLength: 0)
            HStack(alignment: .firstTextBaseline, spacing: 2) {
                Text(Fmt.num(g.car.soc)).font(.system(size: 44, weight: .thin)).monospacedDigit().tracking(-1)
                Text("%").font(.system(size: 18, weight: .light)).foregroundStyle(Look.text2)
            }
            .minimumScaleFactor(0.7)
            LightLine(soc: g.car.soc, height: 4)
            Text("\(Fmt.num(g.car.range_km)) km").font(.caption.weight(.medium)).monospacedDigit()
            if showStatus { Text(line).font(.caption2).foregroundStyle(color).lineLimit(2).minimumScaleFactor(0.75) }
        }
    }
}

private struct Medium: View {
    let g: Glance
    let stale: Bool
    let date: Date
    var body: some View {
        let (line, color) = Status.line(g, at: date)
        HStack(spacing: 16) {
            Small(g: g, stale: stale, date: date, showStatus: false).frame(maxWidth: 130)
            VStack(alignment: .leading, spacing: 8) {
                Text(line).font(.subheadline.weight(.semibold)).foregroundStyle(color).lineLimit(2)
                if let d = g.brief.detail, g.charge == nil {
                    Text(d).font(.caption).foregroundStyle(Look.text2).lineLimit(3)
                }
                Spacer(minLength: 0)
                if let f = g.favorites?.stations.first, let p = f.plugs, !p.isEmpty {
                    let old = g.stationsSeen.map { date.timeIntervalSince($0) > Glance.Favorites.staleAfter } == true
                    HStack(spacing: 8) {
                        PlugBadge(mark: old ? .sans_etat : .of(p), size: 28)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(f.name).font(.caption.weight(.medium)).lineLimit(1)
                            PlugLine(plugs: Array(p.prefix(2)), font: .caption2, closed: old)
                        }
                    }
                } else if let f = g.favorite {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(f.name).font(.caption.weight(.medium)).lineLimit(1)
                        Text(f.free > 0 ? "\(f.free) libre\(f.free > 1 ? "s" : "") sur \(f.total)" : "Aucune libre")
                            .font(.caption2).foregroundStyle(f.free > 0 ? .white : Look.text2)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

private struct Circular: View {
    let g: Glance
    let date: Date
    var body: some View {
        Gauge(value: (g.car.soc ?? 0) / 100) {
            Image(systemName: g.phase(at: date)?.symbol ?? "car.fill")
        } currentValueLabel: {
            Text(Fmt.num(g.car.soc)).monospacedDigit()
        }
        .gaugeStyle(.accessoryCircularCapacity)
        .widgetAccentable()
    }
}

private struct Rectangular: View {
    let g: Glance
    let date: Date
    var body: some View {
        let (line, _) = Status.line(g, at: date)
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 4) {
                Image(systemName: g.phase(at: date)?.symbol ?? "car.fill").widgetAccentable()
                Text("\(Fmt.num(g.car.soc)) %").font(.headline).monospacedDigit()
                Text("\(Fmt.num(g.car.range_km)) km").font(.caption).foregroundStyle(.secondary)
            }
            Gauge(value: (g.car.soc ?? 0) / 100) { EmptyView() }
                .gaugeStyle(.accessoryLinearCapacity)
                .widgetAccentable()
            // sans charge, cette ligne peut nommer un lieu (« Recharge avant Valmont ») : iOS la masque écran verrouillé si tu l'as
            // choisi dans ses réglages
            Text(line).font(.caption2).lineLimit(1).privacySensitive(g.charge == nil)
        }
    }
}

#if os(iOS)
#Preview(as: .systemSmall) { BatteryWidget() } timeline: { GlanceEntry(date: .now, glance: .sample) }
#Preview(as: .systemMedium) { BatteryWidget() } timeline: { GlanceEntry(date: .now, glance: .sample) }
#endif
