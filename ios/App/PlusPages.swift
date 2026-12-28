import SwiftUI

// Les pages de Plus qui vivaient dans l'appli web (22/12/2026) : ma voiture, mes lieux, mes tarifs, le stationnement.

/// Une ligne qui se remplit d'un nombre à la française, son unité à droite.
struct AmountRow: View {
    let title: String
    let unit: String
    var hint = "0,00"
    @Binding var text: String
    /// Prend le clavier dès que la ligne s'affiche.
    var first = false
    @FocusState private var typing: Bool

    var body: some View {
        LabeledContent(title) {
            HStack(spacing: 6) {
                TextField(hint, text: $text).keyboardType(.decimalPad).multilineTextAlignment(.trailing)
                    .foregroundStyle(.primary)
                    .focused($typing)
                Text(unit).foregroundStyle(.secondary).accessibilityHidden(true)
            }
        }
        .contentShape(Rectangle())
        .onTapGesture { typing = true }  // toucher la ligne suffit, pas seulement le nombre
        .task(id: first) {
            guard first else { return }
            try? await Task.sleep(for: .milliseconds(450))  // la feuille finit de monter
            typing = true
        }
    }
}

/// Une ligne à deux étages, toute la largeur touchable.
struct TwoLines: View {
    let title: String
    let sub: String?
    init(_ title: String, _ sub: String?) { self.title = title; self.sub = sub }
    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title).foregroundStyle(.primary)
            if let sub, !sub.isEmpty { Text(sub).font(.footnote).foregroundStyle(.secondary) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
    }
}

// ---------------------------------------------------------------- mes lieux

struct PlacesPage: View {
    @Environment(Store.self) private var store
    @State private var places: [Place]?
    @State private var error: String?
    @State private var adding = false
    @State private var editing: Place?

    var body: some View {
        List {
            if let error { Section { Notice(text: error) } }
            if let places {
                Section {
                    ForEach(places) { p in
                        Button { editing = p } label: { TwoLines(p.name, p.spot.sub) }
                            .buttonStyle(.plain)
                            .swipeActions { Button("Supprimer", role: .destructive) { Task { await remove(p) } } }
                    }
                    Button("Ajouter un lieu") { adding = true }
                } footer: {
                    Text(places.isEmpty ? "Les endroits où tu vas souvent. Leur nom suffit ensuite pour noter un trajet."
                         : "Leur nom suffit pour noter un trajet, ici ou dans ton calendrier.")
                }
            } else if error == nil { ProgressView().frame(maxWidth: .infinity).listRowBackground(Color.clear) }
        }
        .navigationTitle("Mes lieux")
        .navigationBarTitleDisplayMode(.inline)
        .sheet(isPresented: $adding, onDismiss: reload) { PlaceSheet(place: nil).environment(store) }
        .sheet(item: $editing, onDismiss: reload) { p in PlaceSheet(place: p).environment(store) }
        .task { await load() }
    }

    private func reload() { Task { await load() } }
    private func load() async {
        do { places = try await API().places(); error = nil } catch { self.error = error.shown }
    }
    private func remove(_ p: Place) async {
        places?.removeAll { $0.name == p.name }
        do { try await API().deletePlace(p.name) } catch { self.error = error.shown }
        await load()
    }
}

private struct PlaceSheet: View {
    let place: Place?
    @Environment(\.dismiss) private var dismiss
    @State private var name: String
    @State private var spot: Spot?
    @State private var busy = false
    @State private var error: String?

    init(place: Place?) {
        self.place = place
        _name = State(initialValue: place?.name ?? "")
        _spot = State(initialValue: place.map { Spot(name: $0.address ?? $0.name, lat: $0.lat, lon: $0.lon) })
    }

    private var clean: String { name.trimmingCharacters(in: .whitespaces) }

    var body: some View {
        NavigationStack {
            Form {
                if let error { Section { Notice(text: error) } }
                Section {
                    TextField("Nom, par exemple Chalet", text: $name).submitLabel(.done)
                    NavigationLink {
                        SpotPicker(places: [], title: "Adresse") { spot = $0 }
                    } label: {
                        if let spot { SpotLine(spot) } else { Text("Adresse").foregroundStyle(.secondary) }
                    }
                }
                if let place {
                    Section { Button("Supprimer ce lieu", role: .destructive) { Task { await run { try await API().deletePlace(place.name) } } } }
                }
            }
            .navigationTitle(place == nil ? "Nouveau lieu" : "Lieu")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Annuler") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    if busy { ProgressView() } else {
                        Button("Enregistrer") { Task { await save() } }.disabled(clean.isEmpty || spot == nil)
                    }
                }
            }
        }
    }

    private func save() async {
        guard let spot else { return }
        await run {
            try await API().savePlace(clean, spot, aliases: place?.aliasList ?? [])
            // renommé : le nouveau nom est enregistré avant que l'ancien parte
            if let old = place?.name, old != clean { try await API().deletePlace(old) }
        }
    }

    private func run(_ act: () async throws -> Void) async {
        busy = true
        defer { busy = false }
        do { try await act(); dismiss() } catch { self.error = error.shown }
    }
}

// ---------------------------------------------------------------- mes tarifs

struct TariffsPage: View {
    @State private var tariffs: [MyTariff]?
    @State private var error: String?
    @State private var editing: MyTariff?

    var body: some View {
        List {
            if let error { Section { Notice(text: error) } }
            if let tariffs {
                Section {
                    ForEach(tariffs) { t in
                        Button { editing = t } label: { TwoLines(t.name, t.form?.summary) }
                            .buttonStyle(.plain)
                            .swipeActions { Button("Supprimer", role: .destructive) { Task { await remove(t) } } }
                    }
                    if tariffs.isEmpty { Text("Aucun tarif relevé.").foregroundStyle(.secondary) }
                } footer: {
                    Text("Le prix que tu as lu sur une borne passe avant tous les autres. Pour en ajouter un : onglet Bornes, touche la borne, « Mon tarif ».")
                }
            } else if error == nil { ProgressView().frame(maxWidth: .infinity).listRowBackground(Color.clear) }
        }
        .navigationTitle("Mes tarifs")
        .navigationBarTitleDisplayMode(.inline)
        .sheet(item: $editing, onDismiss: { Task { await load() } }) { t in TariffSheet(station: t.id_station, name: t.name) }
        .task { await load() }
    }

    private func load() async {
        do { tariffs = try await API().myTariffs(); error = nil } catch { self.error = error.shown }
    }
    private func remove(_ t: MyTariff) async {
        tariffs?.removeAll { $0.id == t.id }
        do { try await API().setTariff(t.id_station, name: t.name, nil) } catch { self.error = error.shown }
        await load()
    }
}

/// Mon tarif sur une borne : ce qu'elle affiche, recopié une fois.
struct TariffSheet: View {
    let station: String
    let name: String
    var saved: (Tariff?) -> Void = { _ in }
    @Environment(\.dismiss) private var dismiss
    @State private var cur: Tariff?
    @State private var loaded = false
    @State private var kwh = ""
    @State private var minute = ""
    @State private var session = ""
    @State private var idle = ""
    @State private var windowed = false
    @State private var from = Clock.time("08:00")
    @State private var to = Clock.time("20:00")
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                if let error { Section { Notice(text: error) } }
                Section {
                    AmountRow(title: "Prix du kWh", unit: Prices.typed, text: $kwh, first: loaded && cur == nil)
                    AmountRow(title: "Prix à la minute", unit: Prices.typed, text: $minute)
                    if !minute.isEmpty {
                        Toggle("Seulement à certaines heures", isOn: $windowed.animation())
                        if windowed {
                            DatePicker("De", selection: $from, displayedComponents: .hourAndMinute)
                            DatePicker("À", selection: $to, displayedComponents: .hourAndMinute)
                        }
                    }
                    AmountRow(title: "Forfait par charge", unit: Prices.typed, text: $session)
                } header: { Text(name) } footer: { Text("Recopie ce qu'affiche la borne ou son appli, et laisse vide ce qu'elle ne facture pas." + (Prices.ht ? " Recopie les prix TTC : l'appli retire la TVA." : "")) }
                Section {
                    AmountRow(title: "Occupation, la minute", unit: Prices.typed, text: $idle)
                } footer: { Text("Ce que la borne facture quand la voiture reste branchée une fois chargée.") }
                if cur != nil {
                    Section { Button("Supprimer mon tarif", role: .destructive) { Task { await store(nil) } } }
                }
            }
            .disabled(!loaded)
            .environment(\.locale, Locale(identifier: "fr_FR"))
            .toggleStyle(SwitchToggleStyle(tint: Look.toggle))
            .scrollDismissesKeyboard(.interactively)
            .navigationTitle("Mon tarif")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Annuler") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    if busy { ProgressView() } else {
                        Button("Enregistrer") { Task { await store(form) } }.disabled(!loaded || form == nil)
                    }
                }
            }
            .task { await load() }
        }
    }

    /// Le tarif tel qu'il est tapé ; rien si aucun prix ne se lit, ou si l'un d'eux est illisible.
    private var form: Tariff? {
        for t in [kwh, minute, session, idle] where !t.isEmpty && Amount.parse(t) == nil { return nil }
        var t = Tariff(eur_kwh: Amount.parse(kwh), eur_min: Amount.parse(minute), idle_eur_min: Amount.parse(idle),
                       idle_from: cur?.idle_from, idle_to: cur?.idle_to, session_eur: Amount.parse(session), note: cur?.note)
        if windowed, t.eur_min != nil { t.time_from = Clock.hm(from); t.time_to = Clock.hm(to) }
        return t.eur_kwh == nil && t.eur_min == nil && t.session_eur == nil ? nil : t
    }

    private func load() async {
        guard !loaded else { return }
        do {
            cur = try await API().tariff(station)
            kwh = Amount.text(cur?.eur_kwh); minute = Amount.text(cur?.eur_min)
            session = Amount.text(cur?.session_eur); idle = Amount.text(cur?.idle_eur_min)
            if let f = cur?.time_from, let t = cur?.time_to { windowed = true; from = Clock.time(f); to = Clock.time(t) }
            loaded = true
        } catch { self.error = error.shown }
    }

    private func store(_ t: Tariff?) async {
        busy = true
        defer { busy = false }
        do { try await API().setTariff(station, name: name, t); saved(t); dismiss() } catch { self.error = error.shown }
    }
}

// ---------------------------------------------------------------- le stationnement

/// L'abonnement résident : sa fin, « c'est payé », « pas encore, rappelle-moi dans… », la pause, et quand prévenir.
struct ParkingPage: View {
    @Environment(Store.self) private var store
    @State private var pk: Parking?
    @State private var error: String?
    @State private var paying = false
    @State private var pickingDay = false
    @State private var hour = Clock.time("19:00")
    @State private var turning: Task<Void, Never>?

    private var notif: Notif? { store.notifs?.first { $0.kind == "stationnement" } }

    var body: some View {
        List {
            if let error { Section { Notice(text: error) } }
            if let pk {
                Section {
                    TwoLines(endTitle(pk), endSub(pk))
                    Button(pk.end == nil ? "Noter la date de fin" : "C'est payé, noter la nouvelle fin") { paying = true }
                } header: { Text("Abonnement") }
                if pk.end != nil { reminder(pk) }
                rules(pk)
            } else if error == nil { ProgressView().frame(maxWidth: .infinity).listRowBackground(Color.clear) }
        }
        .navigationTitle("Stationnement")
        .navigationBarTitleDisplayMode(.inline)
        .toggleStyle(SwitchToggleStyle(tint: Look.toggle))
        .environment(\.locale, Locale(identifier: "fr_FR"))
        .refreshable { await load() }
        .task { await load() }
        .sheet(isPresented: $paying) {
            DaySheet(title: pk?.end == nil ? "Fin de l'abonnement" : "Nouvelle fin", start: nextEnd, withTime: true,
                     note: pk?.end == nil ? nil : "Un mois de plus, à la même heure. Corrige si ton ticket dit autre chose.") { d in
                await act { try await API().setParking(end: d) }
            }
        }
        .sheet(isPresented: $pickingDay) {
            DaySheet(title: "Rappelle-moi le", start: Date().addingTimeInterval(10 * 86400), withTime: false, note: nil) { d in
                await act { try await API().parking("snooze?until=" + Clock.day(d)) }
            }
        }
    }

    // ---- les phrases
    private func endTitle(_ p: Parking) -> String {
        guard let d = Clock.local(p.end) else { return "Date de fin pas notée" }
        return ((p.days_left ?? 0) < 0 ? "Terminé depuis le " : "Se termine le ") + Clock.long(d, time: true)
    }
    private func endSub(_ p: Parking) -> String {
        var s: [String] = []
        if let z = p.zone, !z.isEmpty { s.append("Zone \(z)") }
        if let e = p.price_eur { s.append("\(Fmt.num(e)) € le mois") }
        if p.source == "calendrier" { s.append("date lue dans ton calendrier") }
        return s.joined(separator: ", ").capitalizedFirst
    }
    private var nextEnd: Date {
        guard let d = Clock.local(pk?.end) else { return Calendar.current.date(byAdding: .month, value: 1, to: .now) ?? .now }
        var n = d
        repeat { n = Calendar.current.date(byAdding: .month, value: 1, to: n) ?? n.addingTimeInterval(30 * 86400) } while n < .now
        return n
    }

    @ViewBuilder private func reminder(_ p: Parking) -> some View {
        let snoozed = Fmt.date(p.snooze_until).map { $0 > .now } ?? false
        Section {
            if p.paused {
                TwoLines("Rappels en pause", "Jusqu'au prochain paiement noté.")
            } else if let d = Fmt.date(p.next_reminder) {
                TwoLines(snoozed ? "Reporté" : "Prochain rappel", Clock.long(d, time: true).capitalizedFirst)
            } else {
                TwoLines("Aucun rappel prévu", nil)
            }
            Menu {
                Button("Demain") { snooze("days=1") }
                Button("Dans 3 jours") { snooze("days=3") }
                Button("Dans 1 semaine") { snooze("days=7") }
                Button("Dans 2 semaines") { snooze("days=14") }
                Button("Un autre jour…") { pickingDay = true }
            } label: { Text("Pas encore payé, rappelle-moi…").multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading) }
            if p.paused || snoozed {
                Button(p.paused ? "Reprendre les rappels" : "Annuler le report") { Task { await act { try await API().parking("resume") } } }
            } else {
                Button("Ne plus me rappeler") { Task { await act { try await API().parking("pause") } } }
            }
        } header: { Text("Rappel") }
    }

    private func rules(_ p: Parking) -> some View {
        Section {
            if let n = notif {
                Toggle("Me prévenir", isOn: Binding(get: { n.on }, set: { on in Task { await toggle(on) } }))
            }
            Picker("Commencer", selection: Binding(get: { p.settings.lead_days }, set: { v in rule { $0.lead_days = v } })) {
                ForEach(Array(Set([1, 2, 3, 5, p.settings.lead_days])).sorted(), id: \.self) { d in
                    Text(d == 0 ? "Le jour même" : "\(d) jour\(d > 1 ? "s" : "") avant").tag(d)
                }
            }
            DatePicker("Heure", selection: $hour, displayedComponents: .hourAndMinute)
                .onChange(of: hour) { _, h in
                    // la roue s'arrête souvent en chemin : on n'enregistre que l'heure où elle reste
                    turning?.cancel()
                    guard Clock.hm(h) != pk?.settings.hour else { return }
                    turning = Task {
                        try? await Task.sleep(for: .seconds(0.8))
                        if !Task.isCancelled { rule { $0.hour = Clock.hm(h) } }
                    }
                }
            Toggle(isOn: Binding(get: { p.settings.daily }, set: { v in rule { $0.daily = v } })) {
                TwoLines("Tous les jours", "Jusqu'au renouvellement noté, même après la fin")
            }
        } header: { Text("Quand") }
    }

    // ---- les actions
    private func snooze(_ q: String) { Task { await act { try await API().parking("snooze?" + q) } } }

    private func act(_ go: () async throws -> Parking) async {
        do { pk = try await go(); error = nil } catch { self.error = error.shown }
    }

    private func rule(_ change: (inout Parking.Settings) -> Void) {
        guard let old = pk?.settings else { return }
        var s = old
        change(&s)
        pk?.settings = s
        Task {
            do {
                try await API().setParkingRule(["lead_days": s.lead_days, "hour": s.hour, "daily": s.daily])
                if !Server.isDemo { pk = try await API().parking() }  // le prochain rappel a pu bouger
                error = nil
            } catch {
                pk?.settings = old
                hour = Clock.time(old.hour)
                self.error = error.shown
            }
        }
    }

    private func toggle(_ on: Bool) async {
        let show = { (v: Bool) in if let i = store.notifs?.firstIndex(where: { $0.kind == "stationnement" }) { store.notifs?[i].on = v } }
        show(on)
        do { store.notifs = try await API().setNotification("stationnement", on); error = nil } catch { show(!on); self.error = error.shown }
    }

    private func load() async {
        await act { try await API().parking() }
        if let h = pk?.settings.hour { hour = Clock.time(h) }
        if store.notifs == nil { try? await store.loadNotifs() }
    }
}

/// Un jour à choisir sur le calendrier d'iOS.
struct DaySheet: View {
    let title: String
    let start: Date
    let withTime: Bool
    let note: String?
    let done: (Date) async -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var day = Date()
    @State private var busy = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    DatePicker("Jour", selection: $day, in: Calendar.current.startOfDay(for: .now.addingTimeInterval(withTime ? 0 : 86400))...,
                               displayedComponents: .date)
                        .datePickerStyle(.graphical)
                    if withTime { DatePicker("Heure", selection: $day, displayedComponents: .hourAndMinute) }
                } footer: { if let note { Text(note) } }
            }
            .environment(\.locale, Locale(identifier: "fr_FR"))
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Annuler") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    if busy { ProgressView() } else {
                        Button("Enregistrer") { busy = true; Task { await done(day); dismiss() } }
                    }
                }
            }
            .onAppear { day = start }
        }
    }
}

// ---------------------------------------------------------------- ma voiture

struct CarPage: View {
    @Environment(Store.self) private var store
    @State private var info: CarInfo?
    @State private var prefs: Prefs?
    @State private var nickname = ""
    @State private var known = false
    @State private var since = Date()
    @State private var km = ""
    @State private var busy = false
    @State private var error: String?
    @State private var copied: String?

    var body: some View {
        List {
            Section {
                CarPicture()
                    .padding(.horizontal, 8)
                    .listRowBackground(Color.clear).listRowInsets(EdgeInsets())
            }
            if let error { Section { Notice(text: error) } }
            if prefs != nil {
                Section {
                    LabeledContent("Petit nom") {
                        TextField(store.glance?.name ?? "Sans", text: $nickname).multilineTextAlignment(.trailing)
                            .foregroundStyle(.primary).submitLabel(.done)
                    }
                    Toggle("Je sais depuis quand elle est à moi", isOn: $known.animation())
                    if known {
                        DatePicker("À moi depuis le", selection: $since, in: ...Date(), displayedComponents: .date)
                        AmountRow(title: "Compteur ce jour-là", unit: "km", hint: "0", text: $km)
                    }
                } footer: {
                    Text("Ce qui s'est passé avant, avec un autre conducteur, ne compte dans aucun calcul." + mine)
                }
            }
            if let i = info {
                Section {
                    if let p = i.plate { copyRow("Immatriculation", Self.plate(p)) }
                    if let v = i.vin { copyRow("Numéro de série", v) }
                    if let d = Clock.local(i.delivery_date) { LabeledContent("Livrée le", value: Self.day(d)) }
                    if let d = Clock.local(i.first_registration) { LabeledContent("Immatriculée le", value: Self.day(d)) }
                    if !Server.isDemo {
                        Button { Task { await sync() } } label: {
                            if busy { ProgressView() } else {
                                Text(i.plate == nil ? "Récupérer la fiche chez Renault" : "Mettre à jour depuis My Renault")
                            }
                        }
                        .disabled(busy)
                    }
                } header: { Text("Fiche") } footer: { Text("Gardée sur ton serveur, nulle part ailleurs.") }
            }
        }
        .scrollDismissesKeyboard(.interactively)
        .environment(\.locale, Locale(identifier: "fr_FR"))
        .toggleStyle(SwitchToggleStyle(tint: Look.toggle))
        .navigationTitle("Ma voiture")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                if changed { Button("Enregistrer") { Task { await save() } }.disabled(busy || (known && !km.isEmpty && Amount.parse(km) == nil)) }
            }
        }
        .sensoryFeedback(.success, trigger: copied) { _, n in n != nil }
        .task { await load() }
    }

    private func copyRow(_ k: String, _ v: String) -> some View {
        Button {
            UIPasteboard.general.string = v
            copied = k
            Task { try? await Task.sleep(for: .seconds(2)); if copied == k { copied = nil } }
        } label: {
            LabeledContent(k) {
                HStack(spacing: 8) {
                    Text(copied == k ? "Copié" : v).monospacedDigit().textSelection(.disabled)
                    Image(systemName: "doc.on.doc").font(.footnote).foregroundStyle(.tertiary)
                }
            }
            .contentShape(Rectangle())
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("\(k), \(copied == k ? "copié" : v)")
        }
        .buttonStyle(.plain)
        .accessibilityHint("Copie dans le presse-papiers")
    }

    private var mine: String {
        guard let k = prefs?.owned_km, let m = store.glance?.car.mileage_km, m > k else { return "" }
        return " Tu as fait \(Fmt.num(m - k)) km avec elle."
    }

    private var changed: Bool {
        guard let p = prefs else { return false }
        return nickname.trimmingCharacters(in: .whitespaces) != (p.nickname ?? "") || known != (p.owned_since != nil)
            || (known && Clock.day(since) != p.owned_since) || (known && Amount.parse(km) != p.owned_km)
    }

    private func fill(_ p: Prefs) {
        prefs = p
        nickname = p.nickname ?? ""
        known = p.owned_since != nil
        if let d = Clock.local(p.owned_since) { since = d }
        km = Amount.text(p.owned_km)
    }

    private func load() async {
        do { fill(try await API().prefs()); info = try await API().carInfo(); error = nil } catch { self.error = error.shown }
    }

    private func save() async {
        busy = true
        defer { busy = false }
        do {
            fill(try await API().setPrefs(nickname: nickname.trimmingCharacters(in: .whitespaces), since: known ? since : nil,
                                          km: known ? Amount.parse(km) : nil))
            store.toast = "C'est noté"
            await store.refresh()
        } catch { self.error = error.shown }
    }

    private func sync() async {
        busy = true
        defer { busy = false }
        do { info = try await API().carInfo(refresh: true); store.toast = "Fiche de la voiture à jour" } catch { self.error = error.shown }
    }

    static func day(_ d: Date) -> String { d.formatted(.dateTime.day().month(.wide).year().locale(Locale(identifier: "fr_FR"))) }

    /// « AB123CD » comme sur la plaque : « AB-123-CD ».
    static func plate(_ p: String) -> String {
        let s = p.uppercased().filter { $0.isLetter || $0.isNumber }
        guard s.count == 7 else { return p }
        return "\(s.prefix(2))-\(s.dropFirst(2).prefix(3))-\(s.suffix(2))"
    }
}
