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
        completion(Timeline(entries: [GlanceEntry(date: .now, glance: Server.cached)], policy: .after(.now.addingTimeInterval(30 * 60))))
        #else
        Task {
            var entry: GlanceEntry
            do {
                entry = GlanceEntry(date: .now, glance: try await API().glance())
            } catch {
                entry = GlanceEntry(date: .now, glance: Server.cached, stale: true)
            }
            // en charge, le % bouge vite : WidgetKit garde la main sur la cadence réelle (budget quotidien)
            let charging = entry.glance?.car.charging == true
            let next = Date.now.addingTimeInterval(charging ? 5 * 60 : 20 * 60)
            completion(Timeline(entries: [entry], policy: .after(next)))
        }
        #endif
    }
}

struct BatteryWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "batterie", provider: GlanceProvider()) { entry in
            BatteryWidgetView(entry: entry)
                .containerBackground(for: .widget) { WidgetBackground(charging: entry.glance?.car.charging == true) }
        }
        .configurationDisplayName("Batterie")
        .description("Le % de la voiture, l'autonomie et ce qui compte maintenant.")
        #if os(watchOS)
        .supportedFamilies([.accessoryCircular, .accessoryRectangular, .accessoryInline, .accessoryCorner])
        #else
        .supportedFamilies([.systemSmall, .systemMedium, .accessoryCircular, .accessoryRectangular, .accessoryInline])
        #endif
    }
}

private struct WidgetBackground: View {
    let charging: Bool
    var body: some View {
        ZStack {
            Color.black
            RadialGradient(colors: [Look.charge.opacity(charging ? 0.35 : 0.12), .clear],
                           center: .init(x: 0.5, y: 1.1), startRadius: 0, endRadius: 160)
        }
    }
}

struct BatteryWidgetView: View {
    @Environment(\.widgetFamily) private var family
    let entry: GlanceEntry

    var body: some View {
        if let g = entry.glance {
            switch family {
            case .accessoryCircular: Circular(g: g)
            case .accessoryRectangular: Rectangular(g: g)
            case .accessoryInline: Text(inline(g))
            #if os(watchOS)
            case .accessoryCorner:
                Text("\(Fmt.num(g.car.soc))%").monospacedDigit()
                    .widgetLabel { Gauge(value: (g.car.soc ?? 0) / 100) { EmptyView() }.tint(Look.charge) }
            default: Circular(g: g)
            #else
            // fond toujours noir : écriture claire quel que soit le mode de l'iPhone
            case .systemMedium: Medium(g: g, stale: entry.stale).foregroundStyle(.white).environment(\.colorScheme, .dark)
            default: Small(g: g, stale: entry.stale).foregroundStyle(.white).environment(\.colorScheme, .dark)
            #endif
            }
        } else {
            VStack(alignment: .leading, spacing: 4) {
                Image(systemName: "bolt.car")
                Text("Ouvre Électron sur l'iPhone.").font(.caption)
            }
            .foregroundStyle(Look.text2)
        }
    }

    private func inline(_ g: Glance) -> String {
        let s = "\(Fmt.num(g.car.soc)) %, \(Fmt.num(g.car.range_km)) km"
        return g.car.charging == true ? "⚡ " + s : s
    }
}

private struct Small: View {
    let g: Glance
    let stale: Bool
    var showStatus = true
    var body: some View {
        let (line, color) = Status.line(g)
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Image(systemName: g.car.charging == true ? "bolt.fill" : "car.side")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(g.car.charging == true ? Look.charge : Look.text2)
                Spacer()
                if stale { Image(systemName: "wifi.slash").font(.caption2).foregroundStyle(Look.text3) }
            }
            Spacer(minLength: 0)
            HStack(alignment: .firstTextBaseline, spacing: 2) {
                Text(Fmt.num(g.car.soc)).font(.system(size: 44, weight: .thin)).monospacedDigit().tracking(-1)
                Text("%").font(.system(size: 18, weight: .light)).foregroundStyle(Look.text2)
            }
            .minimumScaleFactor(0.7)
            LightLine(soc: g.car.soc, height: 4)
            Text("\(Fmt.num(g.car.range_km)) km").font(.caption.weight(.medium)).monospacedDigit()
            if showStatus { Text(line).font(.caption2).foregroundStyle(color).lineLimit(2) }
        }
    }
}

private struct Medium: View {
    let g: Glance
    let stale: Bool
    var body: some View {
        let (line, color) = Status.line(g)
        HStack(spacing: 16) {
            Small(g: g, stale: stale, showStatus: false).frame(maxWidth: 130)
            VStack(alignment: .leading, spacing: 8) {
                Text(line).font(.subheadline.weight(.semibold)).foregroundStyle(color).lineLimit(2)
                if let d = g.brief.detail, g.charge == nil {
                    Text(d).font(.caption).foregroundStyle(Look.text2).lineLimit(3)
                }
                Spacer(minLength: 0)
                if let f = g.favorite {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(f.name).font(.caption.weight(.medium)).lineLimit(1)
                        Text(f.free > 0 ? "\(f.free) libre\(f.free > 1 ? "s" : "") sur \(f.total)" : "Aucune libre")
                            .font(.caption2).foregroundStyle(f.free > 0 ? Look.charge : Look.text2)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

private struct Circular: View {
    let g: Glance
    var body: some View {
        Gauge(value: (g.car.soc ?? 0) / 100) {
            Image(systemName: g.car.charging == true ? "bolt.fill" : "car.fill")
        } currentValueLabel: {
            Text(Fmt.num(g.car.soc)).monospacedDigit()
        }
        .gaugeStyle(.accessoryCircularCapacity)
        .widgetAccentable()
    }
}

private struct Rectangular: View {
    let g: Glance
    var body: some View {
        let (line, _) = Status.line(g)
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 4) {
                Image(systemName: g.car.charging == true ? "bolt.fill" : "car.fill").widgetAccentable()
                Text("\(Fmt.num(g.car.soc)) %").font(.headline).monospacedDigit()
                Text("\(Fmt.num(g.car.range_km)) km").font(.caption).foregroundStyle(.secondary)
            }
            Gauge(value: (g.car.soc ?? 0) / 100) { EmptyView() }
                .gaugeStyle(.accessoryLinearCapacity)
                .widgetAccentable()
            Text(line).font(.caption2).lineLimit(1)
        }
    }
}

#if os(iOS)
#Preview(as: .systemSmall) { BatteryWidget() } timeline: { GlanceEntry(date: .now, glance: .sample) }
#Preview(as: .systemMedium) { BatteryWidget() } timeline: { GlanceEntry(date: .now, glance: .sample) }
#endif
