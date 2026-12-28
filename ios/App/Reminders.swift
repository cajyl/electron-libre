import Charts
import SwiftUI

// Les rappels sans quitter l'appli (22/12/2026) : débrancher, reporter un rappel reçu, et les liens des notifications.

/// Ce qu'ouvre le bouton d'une notification : `electronlibre://open?path=<chemin de l'appli web>`. Un lien ne fait
/// qu'ouvrir un écran, jamais une action : n'importe quelle page web peut en fabriquer un.
enum AppLink: Identifiable, Equatable {
    case tab(AppTab), month(String), parking, reminder(String)

    var id: String { "\(self)" }
    /// S'ouvre en feuille, par-dessus l'onglet où l'on est.
    var sheet: Bool {
        switch self { case .parking, .reminder: return true; default: return false }
    }

    /// La voiture nommée par un lien du serveur (« /rappel?key=...&voiture=2 »).
    static func car(_ path: String) -> Int? {
        URLComponents(string: "https://app" + path)?.queryItems?.first { $0.name == "voiture" }?.value.flatMap(Int.init)
    }
    /// Celle d'un lien complet : dans son chemin, ou à côté (un message de l'appli).
    static func car(_ url: URL) -> Int? {
        let q = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems
        return q?.first { $0.name == "path" }?.value.flatMap(car) ?? q?.first { $0.name == "voiture" }?.value.flatMap(Int.init)
    }

    static func parse(_ url: URL) -> AppLink? {
        guard url.scheme?.lowercased() == "electronlibre", url.host?.lowercased() == "open",
              let path = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems?.first(where: { $0.name == "path" })?.value,
              path.hasPrefix("/"), let c = URLComponents(string: "https://app" + path) else { return nil }
        let q = { (n: String) in c.queryItems?.first { $0.name == n }?.value }
        if c.path == "/rappel" {
            guard let key = q("key"), !key.isEmpty, key.count < 200 else { return nil }
            return key.hasPrefix("parking:") ? .parking : .reminder(key)
        }
        let page = (c.fragment ?? "").split(separator: "/").map(String.init)
        if page.first == "bilan", let m = q("m"), m.wholeMatch(of: /\d{4}-\d{2}/) != nil { return .month(m) }
        if page == ["plus", "stationnement"] { return .parking }
        return .tab(page.first.flatMap(AppTab.init(rawValue:)) ?? .voiture)
    }
}

/// « Viens la débrancher » : à quel %, dans combien de temps, à quelle heure, ou pas du tout.
struct UnplugReminder: View {
    let c: Glance.Charge
    @Environment(Store.self) private var store
    @State private var ms: Milestones?
    @State private var picking = false
    @State private var error: String?
    @State private var busy = false

    var body: some View {
        if let sid = c.id {
            Plate(title: "Rappel pour débrancher", systemImage: "bell") {
                Text(state).font(.subheadline).foregroundStyle(Look.text2)
                if let error { Notice(text: error) }
                if c.remind_at == nil, let s = c.remind_suggestion {
                    // l'heure sensée d'un toucher : avant l'heure limite, ou au matin (22/12/2026)
                    Button { choose(sid, s.query) } label: { Text(s.label.unbreakable).multilineTextAlignment(.center).padding(.horizontal, 12).glassCapsule() }
                        .buttonStyle(Pressable()).disabled(busy)
                }
                Menu {
                    ForEach(ms?.steps ?? []) { s in
                        Button("À \(Fmt.num(s.soc)) %, vers \(Fmt.hm(s.at))") { choose(sid, "soc=\(Int(s.soc))") }
                    }
                    Divider()
                    Button("Dans 30 min") { choose(sid, "minutes=30") }
                    Button("Dans 1 h") { choose(sid, "minutes=60") }
                    Button("Dans 2 h") { choose(sid, "minutes=120") }
                    Button("À une heure précise…") { picking = true }
                } label: {
                    Text(c.remind_at != nil ? "Changer le rappel…" : c.remind_suggestion == nil ? "Me rappeler…" : "Un autre moment…").glassCapsule()
                }
                .buttonStyle(Pressable())
                .disabled(busy)
                if c.remind_at != nil {
                    Button { choose(sid, "off=1") } label: { Text("Ne pas me rappeler").glassCapsule() }
                        .buttonStyle(Pressable()).disabled(busy)
                }
                Divider().padding(.vertical, 2)
                if store.car == store.mine { UnplugAlarmToggle() } else {
                    Text("L'alarme pour débrancher suit la voiture de cet iPhone (Plus, Voitures suivies).").font(.footnote).foregroundStyle(Look.text2)
                }
            }
            .task { ms = try? await API().milestones() }
            .sheet(isPresented: $picking) {
                HourSheet(title: "Me rappeler à") { d in await send(sid, API().until(d)); return error }.presentationDetents([.height(360)])
            }
        }
    }

    private var state: String {
        if let at = c.remind_at, Fmt.date(at) != nil { return "Je te préviens \(Fmt.when(at))." }
        if c.remind == "off" { return "Pas de rappel. Les heures limites restent surveillées." }
        return c.remind_suggestion == nil ? "Je te préviens quand tu veux ; les heures limites sont surveillées dans tous les cas."
            : "Je te préviens quand tu veux. Ma proposition :"
    }

    private func choose(_ sid: Int, _ q: String) { Task { await send(sid, q) } }

    private func send(_ sid: Int, _ q: String) async {
        busy = true
        defer { busy = false }
        do {
            let r = try await API().remindUnplug(sid, q)
            store.glance?.charge?.remind = r.remind
            store.glance?.charge?.remind_at = r.at
            await store.refresh()  // l'alarme suit la nouvelle heure tout de suite
            error = nil
        } catch { self.error = error.shown }
    }
}

/// Une heure à la roulette ; déjà passée aujourd'hui, c'est celle de demain. `done` rend ce qui a raté : la feuille reste alors ouverte
/// et le dit.
struct HourSheet: View {
    let title: String
    let done: (Date) async -> String?
    @State private var error: String?
    @Environment(\.dismiss) private var dismiss
    @State private var at = Date().addingTimeInterval(3600)
    @State private var busy = false

    var body: some View {
        NavigationStack {
            VStack(spacing: 8) {
                if let error { Notice(text: error).padding(.horizontal, Look.margin) }
                DatePicker(title, selection: $at, displayedComponents: .hourAndMinute)
                    .datePickerStyle(.wheel).labelsHidden()
                    .environment(\.locale, Locale(identifier: "fr_FR"))
            }
                .navigationTitle(title).navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Annuler") { dismiss() } }
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Enregistrer") {
                            busy = true
                            let c = Calendar.current.dateComponents([.hour, .minute], from: at)
                            Task {
                                error = await done(Calendar.current.nextDate(after: .now, matching: c, matchingPolicy: .nextTime) ?? at)
                                busy = false
                                if error == nil { dismiss() }
                            }
                        }
                        .disabled(busy)
                    }
                }
        }
    }
}

/// La courbe de la charge : ce qui était prévu en pointillé, ce que la voiture a relevé en lumière.
struct ChargeCurveCard: View {
    @State private var curve: ChargeCurve?

    var body: some View {
        VStack(spacing: 0) {  // pas un Group : vide, il ne lancerait jamais le chargement
            if let c = curve, c.plan.count > 1 {
                Plate(title: "Courbe de charge", systemImage: "chart.xyaxis.line") {
                    Chart {
                        ForEach(Array(points(c.plan).enumerated()), id: \.offset) { _, p in
                            LineMark(x: .value("Heure", p.0), y: .value("%", p.1), series: .value("Courbe", "prévue"))
                                .foregroundStyle(Color.secondary)
                                .lineStyle(StrokeStyle(lineWidth: 1.6, lineCap: .round, dash: [2, 5]))
                        }
                        ForEach(Array(points(c.real).enumerated()), id: \.offset) { _, p in
                            LineMark(x: .value("Heure", p.0), y: .value("%", p.1), series: .value("Courbe", "relevée"))
                                .foregroundStyle(LinearGradient(colors: [Look.chargeIce, Look.charge, Look.chargeDeep], startPoint: .top, endPoint: .bottom))
                                .lineStyle(StrokeStyle(lineWidth: 3, lineCap: .round))
                        }
                        RuleMark(y: .value("Objectif", c.target)).foregroundStyle(.white.opacity(0.35))
                            .lineStyle(StrokeStyle(lineWidth: 1))
                            .annotation(position: .top, alignment: .leading) {
                                Text("objectif \(Fmt.num(c.target)) %").font(.caption2).foregroundStyle(.secondary)
                            }
                    }
                    .chartYScale(domain: 0...100)
                    .chartYAxis { AxisMarks(position: .trailing, values: [0, 50, 100]) { _ in AxisGridLine().foregroundStyle(.white.opacity(0.08)); AxisValueLabel() } }
                    .chartXAxis { AxisMarks(values: .automatic(desiredCount: 4)) { _ in AxisValueLabel(format: .dateTime.hour().minute()) } }
                    .environment(\.locale, Locale(identifier: "fr_FR"))
                    .frame(height: 170)
                    .accessibilityLabel("Courbe de charge, objectif \(Fmt.num(c.target)) %")
                    Text("En pointillé, la charge prévue ; en bleu, ce que la voiture a relevé.").font(.footnote).foregroundStyle(Look.text2)
                }
            }
        }
        .task { curve = try? await API().chargeCurve() }
    }

    private func points(_ p: [ChargeCurve.Point]) -> [(Date, Double)] { p.compactMap { q in Fmt.date(q.t).map { ($0, q.soc) } } }
}

/// Un rappel reçu en notification : le reporter, choisir l'heure, ou l'arrêter.
struct ReminderSheet: View {
    let key: String
    @Environment(\.dismiss) private var dismiss
    @State private var r: Reminder?
    @State private var error: String?
    @State private var done: String?
    @State private var picking = false
    @State private var busy = false

    var body: some View {
        NavigationStack {
            List {
                if let error { Section { Notice(text: error) } }
                if let done {
                    Section { Label(done, systemImage: "checkmark.circle") }
                } else if let r {
                    Section { TwoLines(r.title, r.body) }
                    if r.kind == "session", r.open != true {
                        Section { Text("La voiture est déjà débranchée.") }
                    } else {
                        Section("Rappelle-moi") {
                            if let s = r.suggestion { Button(s.label.unbreakable) { send(r, s.query) } }
                            if r.kind == "session", r.suggestion?.query != "at=target", let e = r.eta_target, let t = r.target_soc {
                                Button("Quand elle sera à \(Fmt.num(t)) %, vers \(Fmt.hm(e))") { send(r, "at=target") }
                            }
                            Button("Dans 30 min") { send(r, "minutes=30") }
                            Button("Dans 1 h") { send(r, "minutes=60") }
                            Button("Dans 2 h") { send(r, "minutes=120") }
                            Button("À une heure précise…") { picking = true }
                        }
                        Section {
                            Button(r.kind == "soir" ? "Pas ce soir" : r.kind == "session" ? "Non merci" : "Annuler ce rappel") { stop(r) }
                        }
                    }
                } else if error == nil { ProgressView().frame(maxWidth: .infinity).listRowBackground(Color.clear) }
            }
            .disabled(busy)
            .navigationTitle("Rappel")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Fermer") { dismiss() } } }
            .sheet(isPresented: $picking) {
                HourSheet(title: "Me rappeler à") { d in if let r { await go(r, API().until(d)) }; return error }.presentationDetents([.height(360)])
            }
            .task { do { r = try await API().reminder(key) } catch { self.error = error.shown } }
        }
    }

    private func send(_ r: Reminder, _ q: String) { Task { await go(r, q) } }

    private func go(_ r: Reminder, _ q: String) async {
        busy = true
        defer { busy = false }
        do {
            // une charge : c'est le rappel de débranchement ; sinon ce rappel-là est reporté
            let out = r.kind == "session" && r.sid != nil ? try await API().remindUnplug(r.sid!, q) : try await API().snoozeReminder(key, q)
            withAnimation { done = "Je te le rappelle \(Fmt.when(out.at))." }
            error = nil
        } catch { self.error = error.shown }
    }

    private func stop(_ r: Reminder) {
        Task {
            busy = true
            defer { busy = false }
            do {
                if r.kind == "session", let sid = r.sid { _ = try await API().remindUnplug(sid, "off=1") } else { try await API().stopReminder(key) }
                withAnimation {
                    done = r.kind == "soir" ? "Je te laisse tranquille jusqu'à demain soir."
                        : r.kind == "session" ? "Pas de rappel. Les heures limites restent surveillées." : "Rappel annulé."
                }
            } catch { self.error = error.shown }
        }
    }
}
