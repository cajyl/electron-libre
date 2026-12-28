#if os(iOS)
import AppIntents
import SwiftUI
import WidgetKit

/// « Mes bornes » sans ouvrir l'appli (22/12/2026 : « d'une simple vue ») : libre, occupée ou douteuse, par type de prise.
/// Le bouton redemande l'état tout de suite ; sinon iOS le relit de temps en temps (il décide de la cadence). L'heure affichée est
/// celle où l'état a été vu, jamais celle de l'affichage ; au-delà d'une demi-heure, les pastilles s'éteignent (24/12/2026).
struct StationsEntry: TimelineEntry {
    let date: Date
    let favorites: Glance.Favorites?
    var seen: Date?
    var stale = false

    var old: Bool { seen.map { date.timeIntervalSince($0) > Glance.Favorites.staleAfter } ?? (favorites != nil) }

    /// « vu à 14 h 23 », « état inconnu depuis hier 23 h 14 »
    var status: String {
        guard let seen else { return "état inconnu" }
        return old ? "état inconnu depuis \(Fmt.since(seen, at: date))" : "vu \(Fmt.moment(seen, at: date))"
    }
}

struct StationsProvider: TimelineProvider {
    func placeholder(in context: Context) -> StationsEntry { StationsEntry(date: .now, favorites: Glance.demoFavorites, seen: .now) }

    func getSnapshot(in context: Context, completion: @escaping (StationsEntry) -> Void) {
        if let g = Server.cached, g.favorites != nil { return completion(Self.entry(g)) }
        completion(StationsEntry(date: .now, favorites: context.isPreview ? Glance.demoFavorites : nil, seen: .now))
    }

    private static func entry(_ g: Glance?, stale: Bool = false) -> StationsEntry {
        StationsEntry(date: .now, favorites: g?.favorites, seen: g?.stationsSeen, stale: stale)
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<StationsEntry>) -> Void) {
        Task {
            // l'appli vient de relever : son résumé suffit s'il est récent, sauf si tu as touché le bouton (l'état en direct fait
            // retélécharger la base nationale au serveur, 10 Mo)
            let asked = RefreshStationsIntent.taken()
            var entry: StationsEntry
            if !asked, let g = Server.fresh, let seen = g.stationsSeen, seen.timeIntervalSinceNow > -15 * 60 { entry = Self.entry(g) } else {
                do {
                    let f = try await API().favoritesLive()
                    entry = StationsEntry(date: .now, favorites: f, seen: f.seen(nil))
                } catch { entry = Self.entry(Server.cached, stale: true) }
            }
            // iOS relit quand il veut : une seconde entrée est prête pour le moment où l'état sera trop vieux
            var entries = [entry]
            if !entry.old, let seen = entry.seen {
                var later = entry
                later = StationsEntry(date: seen.addingTimeInterval(Glance.Favorites.staleAfter + 1), favorites: later.favorites, seen: seen, stale: later.stale)
                entries.append(later)
            }
            completion(Timeline(entries: entries, policy: .after(.now.addingTimeInterval(30 * 60))))
        }
    }
}

/// Le bouton du widget : iOS relit le widget après l'action, et sa lecture redemande l'état au serveur.
struct RefreshStationsIntent: AppIntent {
    static let title: LocalizedStringResource = "Rafraîchir mes bornes"
    static let isDiscoverable = false
    private static let key = "bornesDemandees"

    func perform() async throws -> some IntentResult {
        Server.shared.set(true, forKey: Self.key)
        return .result()
    }

    /// Le bouton vient d'être touché (une seule fois vrai).
    static func taken() -> Bool {
        defer { Server.shared.removeObject(forKey: key) }
        return Server.shared.bool(forKey: key)
    }
}

struct StationsWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "bornes", provider: StationsProvider()) { entry in
            StationsWidgetView(entry: entry)
                .containerBackground(for: .widget) { Color.black }
                .widgetURL(URL(string: "electronlibre://open?path=/%23/bornes"))
        }
        .configurationDisplayName("Mes bornes")
        .description("Tes bornes favorites : libre, occupée ou à vérifier, avec leur puissance.")
        .supportedFamilies([.systemMedium, .systemLarge])
    }
}

private struct StationsWidgetView: View {
    @Environment(\.widgetFamily) private var family
    let entry: StationsEntry

    var body: some View {
        let favs = (entry.favorites?.stations ?? []).filter { $0.plugs?.isEmpty == false }
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Text("Mes bornes").font(.footnote.weight(.semibold))
                Spacer()
                if entry.stale { Image(systemName: "wifi.slash").font(.caption2).foregroundStyle(Look.text2).accessibilityLabel("Serveur injoignable") }
                if !favs.isEmpty { Text(entry.status).font(.caption2).foregroundStyle(Look.text2).lineLimit(1).minimumScaleFactor(0.8) }
                Button(intent: RefreshStationsIntent()) {
                    Image(systemName: "arrow.clockwise").font(.caption.weight(.semibold)).frame(width: 28, height: 24).contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Rafraîchir")
            }
            if favs.isEmpty {
                Text("Choisis tes bornes favorites depuis la fiche d'une borne, dans l'appli.").font(.caption).foregroundStyle(Look.text2)
            }
            ForEach(favs.prefix(family == .systemLarge ? 4 : 2)) { f in
                let mark: PlugMark = entry.old ? .sans_etat : .of(f.plugs ?? [])
                HStack(spacing: 10) {
                    PlugBadge(mark: mark, size: 32)
                    VStack(alignment: .leading, spacing: 2) {
                        HStack {
                            Text(f.name).font(.footnote.weight(.semibold)).lineLimit(1)
                                .foregroundStyle(mark.off || entry.old ? Look.text2 : .white)
                            Spacer(minLength: 6)
                            if let d = f.distance_km { Text(d < 1 ? "\(Fmt.num(d * 1000)) m" : "\(Fmt.num(d, 1)) km").font(.caption2).foregroundStyle(Look.text2) }
                        }
                        PlugLine(plugs: Array((f.plugs ?? []).prefix(2)), font: .caption, closed: entry.old)
                    }
                }
            }
            Spacer(minLength: 0)
        }
        .foregroundStyle(.white)
        .environment(\.colorScheme, .dark)
    }
}

#Preview(as: .systemMedium) { StationsWidget() } timeline: {
    StationsEntry(date: .now, favorites: Glance.demoFavorites, seen: .now)
    StationsEntry(date: .now, favorites: Glance.demoFavorites, seen: .now.addingTimeInterval(-9 * 3600), stale: true)
}
#endif
