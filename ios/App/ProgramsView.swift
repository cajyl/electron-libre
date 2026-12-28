import SwiftUI

// Les programmes (22/12/2026, d'après « Prépare ton départ » de My Renault) : une heure, des jours, la clim et la batterie
// voulues. Présentés comme les alarmes d'iOS : grande heure, jours dessous, interrupteur.

struct Program: Codable, Equatable, Identifiable {
    var id: Int
    var title: String
    var label: String
    var time: String
    var days: [Int]
    var days_text: String
    var enabled: Bool
    var climate: Bool
    var temperature: Double?
    var soc: Double?
    var next_text: String?
    var climate_note: String?
    var climate_key: String?
    var skipped: Bool?
    var soc_ok: Bool?
    var soc_note: String?

    var clock: String { Program.clock(time) }

    /// « 7 h 45 », comme partout dans l'appli.
    static func clock(_ hhmm: String) -> String {
        let p = hhmm.split(separator: ":").compactMap { Int($0) }
        guard p.count >= 2 else { return hhmm }
        return "\(p[0]) h" + (p[1] == 0 ? "" : String(format: " %02d", p[1]))
    }

    static let names = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]

    /// La même phrase que le serveur, pour la voir changer pendant qu'on choisit.
    static func text(_ days: Set<Int>) -> String {
        let d = days.sorted()
        guard let a = d.first, let z = d.last else { return "Choisis au moins un jour." }
        if d.count == 7 { return "Tous les jours" }
        if d == [5, 6] { return "Le week-end" }
        if d.count == 1 { return "Le \(names[a])" }
        if d.count > 2, z - a == d.count - 1 { return "Du \(names[a]) au \(names[z])" }
        return (d.dropLast().map { names[$0] }.joined(separator: ", ") + " et \(names[z])").capitalizedFirst
    }
}

struct Programs: Codable, Equatable {
    var items: [Program]
    var max: Int
    var climate_available: Bool
    var target_temp_c: Double
    var heat_below_c: Double
    var cool_above_c: Double
    var limit: Double?
    var notice_min: Int?
    var evening_at: String?
    var detail: String?

    nonisolated(unsafe) static var demo = Programs(
        items: [Program(id: 1, title: "Travail", label: "Travail", time: "07:45", days: [0, 1, 2, 3, 4], days_text: "du lundi au vendredi",
                        enabled: true, climate: true, temperature: 21, soc: 50, next_text: "demain à 7 h 45",
                        climate_note: "Clim à 7 h 25, 21 °C visés (2 °C dehors).", climate_key: "demo", skipped: false,
                        soc_ok: true, soc_note: "Environ 63 % prévus.")],
        max: 10, climate_available: true, target_temp_c: 21, heat_below_c: 12, cool_above_c: 26, limit: 80, notice_min: 15, evening_at: "20:00")
}

/// Ce qu'on envoie : seuls les champs présents changent.
struct ProgramDraft {
    var title = ""
    var time = "07:45"
    var days: Set<Int> = [0, 1, 2, 3, 4]
    var climate = true
    var temperature = 21.0
    var wantsSoc = false
    var soc = 50.0

    init(time: String? = nil, temperature: Double? = nil) {
        if let time { self.time = time }
        if let temperature { self.temperature = temperature }
    }

    init(_ p: Program, target: Double) {
        title = p.title; time = p.time; days = Set(p.days); climate = p.climate
        temperature = p.temperature ?? target; wantsSoc = p.soc != nil; soc = p.soc ?? 50
    }

    var valid: Bool { !days.isEmpty && (climate || wantsSoc) }
    var body: [String: Any] {
        ["title": title.trimmingCharacters(in: .whitespaces), "time": time, "days": days.sorted(), "climate": climate,
         "temperature": temperature, "soc": wantsSoc ? soc as Any : NSNull()]
    }
}

extension API {
    func programs() async throws -> Programs {
        if demo { return .demo }
        return try await fetch(Programs.self, "/api/v1/programs")
    }

    func saveProgram(_ id: Int?, _ body: [String: Any]) async throws -> Programs {
        if demo { return Programs.demoSave(id, body) }
        return try await fetch(Programs.self, "/api/v1/programs" + (id.map { "/\($0)" } ?? ""), method: id == nil ? "POST" : "PUT", body: body)
    }

    func deleteProgram(_ id: Int) async throws -> Programs {
        if demo { Programs.demo.items.removeAll { $0.id == id }; return .demo }
        return try await fetch(Programs.self, "/api/v1/programs/\(id)", method: "DELETE")
    }
}

extension Programs {
    static func demoSave(_ id: Int?, _ b: [String: Any]) -> Programs {
        var p = demo.items.first { $0.id == id }
            ?? Program(id: (demo.items.map(\.id).max() ?? 0) + 1, title: "", label: "", time: "07:45", days: [], days_text: "", enabled: true, climate: true)
        if let t = b["title"] as? String { p.title = t }
        if let t = b["time"] as? String { p.time = t }
        if let d = b["days"] as? [Int] { p.days = d }
        if let c = b["climate"] as? Bool { p.climate = c }
        if let t = b["temperature"] as? Double { p.temperature = t }
        if let s = b["soc"] { p.soc = s as? Double }
        if let e = b["enabled"] as? Bool { p.enabled = e }
        let say = Program.text(Set(p.days))
        p.days_text = say.prefix(1).lowercased() + say.dropFirst()
        p.label = p.title.isEmpty ? "Départ de \(p.clock)" : p.title
        p.climate_note = p.climate && p.enabled ? "\(Fmt.num(p.temperature)) °C au départ, si le temps le demande." : nil
        p.climate_key = nil; p.soc_note = nil; p.soc_ok = nil
        demo.items.removeAll { $0.id == p.id }
        demo.items = (demo.items + [p]).sorted { ($0.time, $0.id) < ($1.time, $1.id) }
        return demo
    }
}

// ---- la section de l'onglet Trajets

struct ProgramsSection: View {
    @Environment(Store.self) private var store
    @Binding var editing: ProgramEdit?

    var body: some View {
        if let d = store.programs {   // un serveur d'avant n'en a pas : rien ne s'affiche
            Section {
                ForEach(d.items) { p in
                    ProgramRow(p: p, open: { editing = ProgramEdit(program: p) }, set: { on in Task { await set(p, on) } })
                        .swipeActions {
                            Button("Supprimer", role: .destructive) { Task { await remove(p) } }
                        }
                }
                if d.items.count < d.max {
                    Button { editing = ProgramEdit() } label: {
                        Label(d.items.isEmpty ? "Créer un programme" : "Ajouter un programme", systemImage: "plus")
                    }
                }
            } header: { Text("Programmes") } footer: {
                if d.items.isEmpty {
                    Text("Une heure et des jours, par exemple 7 h 45 du lundi au vendredi : la voiture est à bonne température, avec la batterie que tu veux.")
                }
            }
        }
    }

    private func set(_ p: Program, _ on: Bool) async {
        if let i = store.programs?.items.firstIndex(where: { $0.id == p.id }) { store.programs?.items[i].enabled = on }  // tout de suite
        do { store.programs = try await API().saveProgram(p.id, ["enabled": on]) } catch {
            store.toast = error.shown
            try? await store.loadPrograms()
        }
        try? await store.loadClimate()
    }

    private func remove(_ p: Program) async {
        do { store.programs = try await API().deleteProgram(p.id); store.toast = "Programme supprimé" } catch { store.toast = error.shown }
        try? await store.loadClimate()
    }
}

/// La feuille à ouvrir : un programme existant, ou un nouveau (éventuellement déjà commencé depuis la clim).
struct ProgramEdit: Identifiable {
    var program: Program?
    var draft = ProgramDraft()
    var id: Int { program?.id ?? 0 }
}

private struct ProgramRow: View {
    let p: Program
    let open: () -> Void
    let set: (Bool) -> Void

    var body: some View {
        HStack(spacing: 12) {
            Button(action: open) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(p.clock).font(.system(.largeTitle, weight: .light)).monospacedDigit()
                        .foregroundStyle(p.enabled ? .primary : .secondary)
                    Text((p.title.isEmpty ? "" : p.title + ", ") + (p.title.isEmpty ? p.days_text.capitalizedFirst : p.days_text))
                        .font(.subheadline).foregroundStyle(p.enabled ? .primary : .secondary)
                    if p.enabled {
                        if let c = p.climate_note { line("fan", c) }
                        if let s = p.soc { line("bolt.fill", "\(Fmt.num(s)) % voulus. " + (p.soc_note ?? ""), alert: p.soc_ok == false) }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityHint("Modifier ce programme")
            Toggle(p.label, isOn: Binding(get: { p.enabled }, set: set)).labelsHidden().tint(Look.toggle)
        }
        .padding(.vertical, 4)
        .alignmentGuide(.listRowSeparatorLeading) { _ in 0 }
    }

    private func line(_ icon: String, _ text: String, alert: Bool = false) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            Image(systemName: icon).font(.caption).foregroundStyle(alert ? AnyShapeStyle(Look.red) : AnyShapeStyle(Look.energyGlyph)).frame(width: 16)
            Text(text.trimmingCharacters(in: .whitespaces).unbreakable).font(.footnote).foregroundStyle(alert ? .primary : .secondary)
        }
        .accessibilityElement(children: .combine)
    }
}

// ---- créer, changer, retirer

struct ProgramSheet: View {
    let edit: ProgramEdit
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss
    @State private var d: ProgramDraft
    @State private var at: Date
    @State private var busy = false
    @State private var error: String?
    @State private var confirmDelete = false

    init(edit: ProgramEdit, target: Double) {
        self.edit = edit
        let d = edit.program.map { ProgramDraft($0, target: target) } ?? edit.draft
        _d = State(initialValue: d)
        let p = d.time.split(separator: ":").compactMap { Int($0) }
        _at = State(initialValue: Calendar.current.date(bySettingHour: p.first ?? 7, minute: p.last ?? 45, second: 0, of: .now) ?? .now)
    }

    var body: some View {
        let info = store.programs
        let canClimate = info?.climate_available ?? true
        NavigationStack {
            Form {
                if let error { Section { Notice(text: error) } }
                Section {
                    DatePicker("Heure du départ", selection: $at, displayedComponents: .hourAndMinute)
                        .datePickerStyle(.wheel).labelsHidden()
                        .environment(\.locale, Locale(identifier: "fr_FR"))
                        .frame(maxWidth: .infinity)
                } header: { Text("Prête à quelle heure ?") }
                Section { DayPicker(days: $d.days).listRowInsets(EdgeInsets(top: 10, leading: 12, bottom: 10, trailing: 12)) }
                    header: { Text("Quels jours ?") } footer: { Text(Program.text(d.days)) }
                Section {
                    if canClimate {
                        Toggle("Habitacle à bonne température", isOn: $d.climate.animation())
                        if d.climate {
                            Stepper(value: $d.temperature, in: 16...26, step: 1) { Text("\(Fmt.num(d.temperature)) °C") }
                        }
                    }
                    Toggle("Batterie voulue", isOn: $d.wantsSoc.animation())
                    if d.wantsSoc {
                        Stepper(value: $d.soc, in: 10...100, step: 5) { Text("Au moins \(Fmt.num(d.soc)) %") }
                    }
                } header: { Text("Au départ") } footer: {
                    if !d.valid, !d.days.isEmpty { Text("Choisis la température, la batterie, ou les deux.") }
                }
                Section { TextField("Nom, si tu veux", text: $d.title).submitLabel(.done) }
                    footer: { Text("Par exemple Travail ou École.") }
                if let info, d.climate || d.wantsSoc {
                    Section {
                        if d.climate, canClimate {
                            Promise("fan", "La clim part 10 à 30 min avant",
                                    "Selon le temps : seulement sous \(Fmt.num(info.heat_below_c)) °C ou au-dessus de \(Fmt.num(info.cool_above_c)) °C dehors."
                                    + (info.notice_min.map { " Je te l'annonce \($0) min avant, avec « Pas cette fois »." } ?? ""))
                        }
                        if d.wantsSoc {
                            Promise("bolt.fill", "La recharge vise au moins \(Fmt.num(d.soc)) %",
                                    "Si la batterie n'y est pas et que la voiture n'est pas branchée"
                                    + (info.evening_at.map { ", je te le rappelle la veille à \(Program.clock($0))." } ?? ", tu le vois ici."))
                            if let l = info.limit, d.soc > l {
                                Notice(text: "La limite de charge est réglée à \(Fmt.num(l)) % : pour avoir \(Fmt.num(d.soc)) %, monte-la avant de brancher.")
                            }
                        }
                    } header: { Text("Ce qui se passe") } footer: {
                        Text("Une charge n'est jamais retardée. Rien n'est enregistré dans la voiture, et les programmes de My Renault restent à part.")
                    }
                }
                if let p = edit.program {
                    Section {
                        if let k = p.climate_key { Button("Pas de clim \(p.next_text ?? "cette fois")") { Task { await skip(k) } } }
                        Button("Supprimer ce programme", role: .destructive) { confirmDelete = true }
                            .confirmationDialog("Supprimer ce programme ?", isPresented: $confirmDelete, titleVisibility: .visible) {
                                Button("Supprimer", role: .destructive) { Task { await remove(p.id) } }
                            }
                    }
                }
            }
            .toggleStyle(SwitchToggleStyle(tint: Look.toggle))
            .navigationTitle(edit.program == nil ? "Nouveau programme" : "Programme")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Annuler") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    if busy { ProgressView() } else {
                        Button(edit.program == nil ? "Ajouter" : "Enregistrer") { Task { await save() } }.disabled(!d.valid)
                    }
                }
            }
        }
        .interactiveDismissDisabled(busy)
        .task { if store.programs == nil { try? await store.loadPrograms() } }
    }

    private func save() async {
        busy = true
        defer { busy = false }
        d.time = Clock.hm(at)
        if store.programs?.climate_available == false { d.climate = false }
        do {
            var r = try await API().saveProgram(edit.program?.id, d.body)
            store.toast = r.detail ?? "Programme enregistré"
            r.detail = nil
            store.programs = r
            dismiss()
            try? await store.loadClimate()
        } catch { self.error = error.shown }
    }

    private func skip(_ key: String) async {
        do {
            store.climate = try await API().skipClimate(key)
            try? await store.loadPrograms()
            store.toast = "Pas cette fois. Le programme reprend au départ suivant."
            dismiss()
        } catch { self.error = error.shown }
    }

    private func remove(_ id: Int) async {
        do {
            store.programs = try await API().deleteProgram(id)
            store.toast = "Programme supprimé"
            dismiss()
            try? await store.loadClimate()
        } catch { self.error = error.shown }
    }
}

/// L M M J V S D : blanc quand le jour est choisi.
private struct DayPicker: View {
    @Binding var days: Set<Int>
    var body: some View {
        HStack(spacing: 4) {
            ForEach(0..<7, id: \.self) { k in
                let on = days.contains(k)
                Button { if on { days.remove(k) } else { days.insert(k) } } label: {
                    Text(Program.names[k].prefix(1).uppercased())
                        .font(.body.weight(.semibold))
                        .foregroundStyle(on ? .black : .primary)
                        .frame(width: 38, height: 38)
                        .background(on ? AnyShapeStyle(.white) : AnyShapeStyle(Look.track), in: .circle)
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(Program.names[k])
                .accessibilityAddTraits(on ? .isSelected : [])
            }
        }
        .sensoryFeedback(.selection, trigger: days)
        .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
    }
}
