import EventKit
import EventKitUI
import MapKit
import SwiftUI

// Noter, changer et retirer un trajet sans quitter l'appli (22/12/2026 : « je veux tout faire dans l'app »).

/// Les adresses proposées pendant la frappe, par Plans : la même liste que dans l'appli d'Apple.
@MainActor
@Observable
final class AddressSearch: NSObject, MKLocalSearchCompleterDelegate {
    var results: [MKLocalSearchCompletion] = []
    @ObservationIgnored private let completer = MKLocalSearchCompleter()

    override init() {
        super.init()
        completer.delegate = self
        completer.resultTypes = [.address, .pointOfInterest]
    }

    /// Autour de la voiture d'abord, sans exclure le reste.
    func center(_ lat: Double?, _ lon: Double?) {
        guard let lat, let lon else { return }
        completer.region = MKCoordinateRegion(center: .init(latitude: lat, longitude: lon), latitudinalMeters: 400_000, longitudinalMeters: 400_000)
    }

    func ask(_ q: String) {
        let q = q.trimmingCharacters(in: .whitespaces)
        guard q.count > 1 else { completer.cancel(); results = []; return }
        completer.queryFragment = q
    }

    nonisolated func completerDidUpdateResults(_ completer: MKLocalSearchCompleter) {
        MainActor.assumeIsolated { results = completer.results }
    }

    nonisolated func completer(_ completer: MKLocalSearchCompleter, didFailWithError error: Error) {
        MainActor.assumeIsolated { results = [] }  // hors ligne : le texte tapé reste utilisable tel quel
    }

    static func resolve(_ c: MKLocalSearchCompletion) async throws -> Spot {
        let found = try await MKLocalSearch(request: .init(completion: c)).start()
        guard let i = found.mapItems.first else { throw APIError.http(0, "Plans n'a pas trouvé cet endroit.") }
        let p = i.location.coordinate
        let full = i.address?.fullAddress.replacingOccurrences(of: "\n", with: ", ").replacingOccurrences(of: ", France", with: "")
        return Spot(name: c.title, address: full ?? (c.subtitle.isEmpty ? nil : c.subtitle), lat: p.latitude, lon: p.longitude)
    }
}

/// Choisir un endroit : ses lieux d'un toucher, sinon une adresse proposée par Plans.
struct SpotPicker: View {
    let places: [Place]
    var title = "Lieu"
    let pick: (Spot) -> Void
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""
    @State private var searching = true
    @State private var search = AddressSearch()
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        List {
            if let error { Section { Notice(text: error) } }
            let known = places.filter { p in
                query.isEmpty || ([p.name, p.address ?? ""] + p.aliasList).contains { $0.localizedStandardContains(query) }
            }
            if !known.isEmpty {
                Section("Mes lieux") {
                    ForEach(known) { p in row(p.name, p.spot.sub) { done(p.spot) } }
                }
            }
            if !search.results.isEmpty {
                Section("Adresses") {
                    ForEach(search.results, id: \.self) { c in
                        row(c.title, c.subtitle.isEmpty ? nil : c.subtitle) { Task { await choose(c) } }
                    }
                }
            } else if query.trimmingCharacters(in: .whitespaces).count > 2 {
                Section {
                    row("Chercher « \(query) »", nil) { done(Spot(name: query.trimmingCharacters(in: .whitespaces))) }
                } footer: { Text("Ton serveur cherche l'endroit quand tu enregistres.") }
            }
        }
        .disabled(busy)
        .overlay { if busy { ProgressView() } }
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        .searchable(text: $query, isPresented: $searching, placement: .navigationBarDrawer(displayMode: .always), prompt: "Ville, adresse, nom du lieu")
        .autocorrectionDisabled()
        .onSubmit(of: .search) { if let first = search.results.first { Task { await choose(first) } } }
        .onChange(of: query) { _, q in error = nil; search.ask(q) }
        .onAppear { search.center(store.glance?.car.lat, store.glance?.car.lon) }
    }

    private func row(_ t: String, _ sub: String?, _ act: @escaping () -> Void) -> some View {
        Button(action: act) {
            VStack(alignment: .leading, spacing: 2) {
                Text(t)
                if let sub { Text(sub).font(.footnote).foregroundStyle(.secondary) }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private func choose(_ c: MKLocalSearchCompletion) async {
        busy = true
        defer { busy = false }
        do { done(try await AddressSearch.resolve(c)) } catch {
            self.error = (error as? APIError)?.errorDescription ?? "Plans ne répond pas. Vérifie la connexion, puis réessaie."
        }
    }

    private func done(_ s: Spot) { pick(s); dismiss() }
}

/// Un nouveau trajet, ou un trajet noté à changer.
struct TripSheet: View {
    let trip: TripItem?
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss
    @State private var places: [Place] = []
    @State private var spot: Spot?
    @State private var depart: Date
    @State private var roundTrip: Bool
    @State private var keep = false
    @State private var keepName = ""
    @State private var busy = false
    @State private var error: String?
    @State private var confirmDelete = false

    /// L'événement à poser dans le calendrier d'iOS, une fois le trajet noté.
    @State private var toCalendar = false
    @State private var event: CalendarEvent?
    @State private var added = false
    @State private var book = CalendarBook()
    /// Déjà copié dans le calendrier : un second toucher ferait un second événement.
    @State private var askCopy = false
    @AppStorage("calendrier.aussi") private var alsoLast = false  // la case, telle que tu l'as laissée la dernière fois

    /// Le serveur suit les trajets d'une année.
    private let last = Calendar.current.date(byAdding: .day, value: 364, to: .now) ?? .now

    init(trip: TripItem? = nil) {
        self.trip = trip
        let tomorrow = Calendar.current.date(bySettingHour: 8, minute: 0, second: 0, of: .now.addingTimeInterval(86400)) ?? .now
        _depart = State(initialValue: Fmt.date(trip?.depart) ?? tomorrow)
        _roundTrip = State(initialValue: trip?.round_trip ?? false)
        _spot = State(initialValue: trip.map { Spot(name: $0.place ?? $0.title, address: $0.address, lat: $0.lat, lon: $0.lon, saved: true) })
    }

    var body: some View {
        NavigationStack {
            Form {
                if let error { Section { Notice(text: error) } }
                Section("Où vas-tu ?") {
                    if let s = spot {
                        NavigationLink { picker } label: { SpotLine(s) }
                    } else {
                        ForEach(places.prefix(5)) { p in
                            Button { spot = p.spot } label: { SpotLine(p.spot).contentShape(Rectangle()) }.buttonStyle(.plain)
                        }
                        NavigationLink { picker } label: {
                            Label(places.isEmpty ? "Chercher un lieu" : "Un autre lieu", systemImage: "magnifyingglass")
                        }
                    }
                }
                Section {
                    DatePicker("Départ", selection: $depart, in: Date()...last)
                        .environment(\.locale, Locale(identifier: "fr_FR"))
                    Toggle(isOn: $roundTrip) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Aller-retour dans la journée")
                            Text("Sans recharger sur place").font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                }
                if let s = spot, !s.saved {
                    Section {
                        Toggle("Garder dans mes lieux", isOn: $keep.animation())
                            .onChange(of: keep) { if keep, keepName.isEmpty { keepName = spot?.name ?? "" } }
                        if keep {
                            TextField("Nom, par exemple Chalet", text: $keepName).submitLabel(.done)
                        }
                    } footer: { Text("Il sera proposé d'un toucher la prochaine fois.") }
                }
                if let tight = trip?.tight, !tight.gestures.isEmpty, !changed {
                    Section { TightTrip(tight: tight) }
                }
                Section(trip == nil ? "Dans tous les cas" : "Ce qui est prévu") {
                    Promise("list.bullet", "Noté dans Trajets", "Il y reste jusqu'au départ.")
                    if let a = store.trips?.alerts { TripPromises(alerts: a, depart: depart) }
                }
                Section {
                    if let t = trip {
                        Button("Copier dans \(calendarTitle)") {
                            if let id = t.id, CalendarBook.copied.contains(id) { askCopy = true } else { Task { await addNoted(t) } }
                        }
                        .disabled(busy || spot == nil)
                        .confirmationDialog("Déjà copié dans ton calendrier. Le copier encore ?", isPresented: $askCopy, titleVisibility: .visible) {
                            Button("Copier encore") { Task { await addNoted(t) } }
                        } message: { Text("L'événement d'avant y reste.") }
                    } else {
                        Toggle("Le copier aussi dans \(calendarTitle)", isOn: $toCalendar.animation())
                            .onChange(of: toCalendar) { if toCalendar { Task { _ = await book.ask(linked) } } }
                    }
                    if !book.calendars.isEmpty, trip != nil || toCalendar {
                        Picker("Calendrier", selection: $book.chosen) {
                            ForEach(book.calendars, id: \.calendarIdentifier) { Text(book.label($0)).tag($0.calendarIdentifier) }
                        }
                    }
                } header: { Text("En plus, si tu veux") } footer: { Text(calendarNote) }
                if trip != nil {
                    Section {
                        Button("Supprimer ce trajet", role: .destructive) { confirmDelete = true }
                            .confirmationDialog("Supprimer ce trajet ?", isPresented: $confirmDelete, titleVisibility: .visible) {
                                Button("Supprimer", role: .destructive) { Task { await remove() } }
                            }
                    }
                }
            }
            .toggleStyle(SwitchToggleStyle(tint: Look.toggle))
            .navigationTitle(trip == nil ? "Nouveau trajet" : "Trajet")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Annuler") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    if busy { ProgressView() } else {
                        Button(trip == nil ? "Ajouter" : "Enregistrer") { Task { await save() } }
                            .disabled(spot == nil || (keep && spot?.saved == false && keepName.trimmingCharacters(in: .whitespaces).isEmpty))
                    }
                }
            }
            .task {
                book.load(linked)
                if trip == nil, alsoLast, !book.calendars.isEmpty { toCalendar = true }
                places = (try? await API().places()) ?? []
            }
            .sheet(item: $event, onDismiss: { if trip == nil || added { dismiss() } }) { e in
                CalendarEditor(event: e) { saved in
                    added = saved
                    if saved { store.toast = "Ajouté au calendrier"; CalendarBook.keep(e.number) }
                    event = nil
                }
                .ignoresSafeArea()
            }
        }
        .interactiveDismissDisabled(busy)
    }

    private var picker: some View { SpotPicker(places: places, title: "Où vas-tu ?") { spot = $0; error = nil } }

    /// Ce que montre la feuille n'est plus ce qui est noté sur le serveur.
    private var changed: Bool {
        guard let t = trip else { return true }
        return moved || roundTrip != t.round_trip || abs(depart.timeIntervalSince(Fmt.date(t.depart) ?? depart)) >= 60
    }
    /// Un autre lieu que celui du trajet.
    private var moved: Bool {
        guard let t = trip, let s = spot else { return true }
        return s.name != (t.place ?? t.title) || s.address != t.address || s.lat != t.lat || s.lon != t.lon
    }

    /// Note le lieu s'il est à garder, puis le trajet ; rend le lieu tel que noté et le numéro du trajet.
    private func write(_ spot: Spot) async throws -> (Spot, Int?) {
        var s = spot
        let name = keepName.trimmingCharacters(in: .whitespaces)
        if keep, !s.saved, !name.isEmpty {
            try await API().savePlace(name, s)
            s.name = name  // le trajet porte le nom que tu viens de donner
            s.saved = true
            self.spot = s
        }
        return (s, try await API().saveTrip(id: trip?.id, to: s, depart: depart, roundTrip: roundTrip))
    }

    private func save() async {
        guard let given = spot else { return }
        busy = true
        defer { busy = false }
        do {
            let (s, id) = try await write(given)
            store.toast = trip == nil ? "Trajet noté" : "Trajet changé"
            if trip == nil { alsoLast = toCalendar }
            if trip == nil, toCalendar {
                put(CalendarEvent(title: s.name, address: s.address ?? s.name, depart: depart, roundTrip: roundTrip, number: id))
            } else { dismiss() }
            await store.tripsChanged()
        } catch { self.error = error.shown }
    }

    /// Le calendrier relié au serveur, s'il l'est.
    private var linked: String? { store.trips?.calendar_connected == true ? store.trips?.calendar_name ?? "Charge Voiture" : nil }

    /// Le calendrier où ira la copie, nommé dès qu'on le connaît.
    private var calendarTitle: String { (book.current?.title ?? linked).map { "« \($0) »" } ?? "ton calendrier" }

    private var calendarNote: String {
        guard trip != nil || toCalendar else {
            return "Sans la case, rien ne va dans ton calendrier, et tu ne perds rien : tout ce qui est au-dessus se fait quand même."
        }
        if let c = book.current {
            if let l = linked, !book.isLinked(c, l) {
                return book.calendars.contains { book.isLinked($0, l) }
                    ? "Choisis plutôt « \(l) » : c'est le seul que ton serveur relit si tu déplaces l'événement."
                    : "« \(l) » n'est pas sur cet iPhone : ajoute son compte dans Réglages, Apps, Calendrier. Ailleurs, un événement déplacé ne se voit pas ici."
            }
            return linked == nil ? "Tu le verras aussi dans ce calendrier."
                : "Tu le verras aussi dans ce calendrier. Si tu l'y déplaces, il change ici aussi."
        }
        let pick = linked.map { "Choisis « \($0) » dans la fiche : si tu déplaces ensuite l'événement, le trajet suit ici." } ?? "Dans le calendrier de ton choix."
        return book.refused ? pick + " Pour ne plus avoir à le choisir : Réglages, Apps, Électron libre, Calendriers, Accès complet." : pick
    }

    private func addNoted(_ t: TripItem) async {
        guard let given = spot else { return }
        busy = true
        defer { busy = false }
        let first = await book.ask(linked)
        // tout juste autorisé, sans calendrier relié : la liste s'affiche, à toi de choisir avant d'ajouter
        if first, let c = book.current, !(linked.map { book.isLinked(c, $0) } ?? false) { return }
        guard changed else { put(CalendarEvent(t)); return }
        // l'heure ou le lieu viennent de changer : enregistrés d'abord, sinon la copie partait du trajet d'avant et ils étaient perdus
        let elsewhere = moved
        do {
            let (s, _) = try await write(given)
            put(CalendarEvent(title: elsewhere ? s.name : t.title, address: s.address ?? s.name, depart: depart, roundTrip: roundTrip, number: t.id))
            await store.tripsChanged()
        } catch { self.error = error.shown }
    }

    /// Directement dans le calendrier choisi ; sans autorisation, ou si iOS refuse, par la fiche d'événement.
    private func put(_ e: CalendarEvent) {
        guard let c = book.current, book.add(e, to: c) else { event = e; return }
        CalendarBook.keep(e.number)
        store.toast = "\(trip == nil ? "Noté, et ajouté" : "Ajouté") à « \(c.title) »"
        dismiss()
    }

    private func remove() async {
        guard let id = trip?.id else { return }
        busy = true
        defer { busy = false }
        do {
            try await API().deleteTrip(id)
            store.toast = "Trajet supprimé"
            dismiss()
            await store.tripsChanged()
        } catch { self.error = error.shown }
    }
}

/// Une ligne de ce qui se passera, écrite en clair (22/12/2026 : « bien explicite, pour pas qu'on soit perdu »).
struct Promise: View {
    let icon: String, title: String, detail: String
    init(_ icon: String, _ title: String, _ detail: String) { self.icon = icon; self.title = title; self.detail = detail }
    var body: some View {
        Label {
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                Text(detail).font(.footnote).foregroundStyle(.secondary)
            }
        } icon: { Image(systemName: icon).foregroundStyle(.primary) }
        .accessibilityElement(children: .combine)
    }
}

/// Les rappels d'un trajet, avec leur date : seulement ce que le serveur enverra vraiment.
struct TripPromises: View {
    let alerts: TripAlerts
    let depart: Date

    var body: some View {
        if !alerts.ready {
            Promise("bell.slash", "Aucun rappel", "Les notifications ne sont pas réglées sur ton serveur.")
        } else {
            if let eve = alerts.eve(of: depart), let h = alerts.eveText {
                if eve > .now {
                    Promise("bell", "Rappel la veille", "\(day(eve)) à \(h), même si la batterie suffit.")
                } else {
                    Promise("bell.slash", "Pas de rappel la veille", "C'est trop tard : il part la veille à \(h).")
                }
            } else {
                Promise("bell.slash", "Pas de rappel la veille", "Tu l'as coupé dans Plus, Batterie et trajets.")
            }
            if alerts.battery {
                Promise("exclamationmark.triangle", "Alerte si la batterie ne suffit pas", "De la veille au départ.")
            } else {
                Promise("exclamationmark.triangle", "Pas d'alerte de batterie", "Tu l'as coupée dans Plus, Batterie et trajets.")
            }
        }
    }

    private func day(_ d: Date) -> String {
        if Calendar.current.isDateInToday(d) { return "Aujourd'hui" }
        if Calendar.current.isDateInTomorrow(d) { return "Demain" }
        return Fmt.longDate(d).capitalizedFirst
    }
}

struct SpotLine: View {
    let s: Spot
    init(_ s: Spot) { self.s = s }
    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(s.name)
            if let a = s.sub { Text(a).font(.footnote).foregroundStyle(.secondary) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// Un trajet noté, tel qu'il part dans le calendrier.
struct CalendarEvent: Identifiable {
    let id = UUID()
    var title: String
    var address: String
    var depart: Date
    var roundTrip: Bool
    var number: Int?

    /// Le serveur reconnaît cette note (chargeplan/agenda.py) : l'heure est celle du départ, et le trajet n'est pas compté
    /// deux fois, même si l'événement est déplacé.
    var note: String {
        "Trajet ajouté depuis Électron libre" + (number.map { " (n° \($0))" } ?? "") + (roundTrip ? ", aller-retour" : "")
    }
}

extension CalendarEvent {
    init(_ t: TripItem) {
        self.init(title: t.title, address: t.address ?? t.title, depart: Fmt.date(t.depart) ?? .now, roundTrip: t.round_trip, number: t.id)
    }

    func fill(_ e: EKEvent) {
        e.title = title
        e.location = address
        e.startDate = depart
        e.endDate = depart.addingTimeInterval(3600)
        e.notes = note
    }
}

/// Les calendriers de l'iPhone, si tu l'autorises : iOS ne laisse choisir d'avance un calendrier qu'avec l'accès complet
/// (22/12/2026 : « ça me propose pas le calendrier qu'on avait sélectionné pour la voiture »). L'appli n'en lit que la
/// liste, jamais les événements.
@MainActor
@Observable
final class CalendarBook {
    private(set) var calendars: [EKCalendar] = []
    private(set) var refused = false
    var chosen = "" { didSet { if !loading, chosen != oldValue { UserDefaults.standard.set(chosen, forKey: Self.key) } } }
    @ObservationIgnored private var loading = false
    @ObservationIgnored private let events = EKEventStore()
    private static let key = "calendrier.choisi"
    private static let copiedKey = "calendrier.copies"

    /// Les trajets déjà copiés dans un calendrier, par numéro.
    static var copied: Set<Int> {
        get { Set(UserDefaults.standard.array(forKey: copiedKey) as? [Int] ?? []) }
        set { UserDefaults.standard.set(newValue.sorted().suffix(200).map { $0 }, forKey: copiedKey) }
    }
    static func keep(_ id: Int?) { if let id { copied.insert(id) } }

    var current: EKCalendar? { calendars.first { $0.calendarIdentifier == chosen } }

    /// Le calendrier d'avance : celui que tu as choisi ici, sinon celui du serveur (même nom), sinon celui d'iOS.
    func load(_ linked: String?) {
        let status = EKEventStore.authorizationStatus(for: .event)
        refused = status == .denied || status == .restricted || status == .writeOnly
        guard status == .fullAccess else { calendars = []; return }
        calendars = events.calendars(for: .event).filter(\.allowsContentModifications)
            .sorted { $0.title.localizedStandardCompare($1.title) == .orderedAscending }
        let kept = UserDefaults.standard.string(forKey: Self.key)
        let c = calendars.first { $0.calendarIdentifier == kept } ?? calendars.first { c in linked.map { isLinked(c, $0) } ?? false }
            ?? events.defaultCalendarForNewEvents ?? calendars.first
        loading = true
        chosen = c?.calendarIdentifier ?? ""
        loading = false
    }

    /// La question d'iOS, posée une seule fois (vrai si elle vient de l'être).
    func ask(_ linked: String?) async -> Bool {
        let first = EKEventStore.authorizationStatus(for: .event) == .notDetermined
        if first { _ = try? await events.requestFullAccessToEvents() }
        load(linked)
        return first
    }

    func isLinked(_ c: EKCalendar, _ name: String) -> Bool { c.title.caseInsensitiveCompare(name) == .orderedSame }

    /// Le nom du compte en plus quand deux calendriers portent le même nom.
    func label(_ c: EKCalendar) -> String {
        calendars.filter { $0.title == c.title }.count > 1 ? "\(c.title) (\(c.source?.title ?? "iPhone"))" : c.title
    }

    func add(_ e: CalendarEvent, to c: EKCalendar) -> Bool {
        let x = EKEvent(eventStore: events)
        e.fill(x)
        x.calendar = c
        return (try? events.save(x, span: .thisEvent, commit: true)) != nil
    }
}

/// La fiche d'événement d'iOS, déjà remplie : le calendrier se choisit dedans. Elle tourne hors de l'appli, et sert donc
/// à qui ne donne pas l'accès aux calendriers.
struct CalendarEditor: UIViewControllerRepresentable {
    let event: CalendarEvent
    let done: (Bool) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(done: done) }

    func makeUIViewController(context: Context) -> EKEventEditViewController {
        let store = EKEventStore()
        let e = EKEvent(eventStore: store)
        event.fill(e)
        let v = EKEventEditViewController()
        v.eventStore = store
        v.event = e
        v.editViewDelegate = context.coordinator
        return v
    }

    func updateUIViewController(_ v: EKEventEditViewController, context: Context) {}

    @MainActor
    final class Coordinator: NSObject, @preconcurrency EKEventEditViewDelegate {
        let done: (Bool) -> Void
        init(done: @escaping (Bool) -> Void) { self.done = done }
        func eventEditViewController(_ controller: EKEventEditViewController, didCompleteWith action: EKEventEditViewAction) {
            done(action == .saved)
        }
    }
}

/// Un événement du calendrier : le lieu se précise ici, le jour et l'heure se changent dans le calendrier.
struct EventSheet: View {
    let trip: TripItem
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss
    @State private var places: [Place] = []
    @State private var busy = false
    @State private var error: String?
    @State private var confirm = false

    var body: some View {
        NavigationStack {
            Form {
                if let error { Section { Notice(text: error) } }
                Section {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(trip.title).font(.headline)
                        Text(Fmt.when(trip.depart).capitalizedFirst).font(.subheadline).foregroundStyle(.secondary)
                    }
                } footer: {
                    Text((trip.reminded == true ? store.trips?.alerts?.eveText.map { "Il t'est rappelé la veille à \($0). " } ?? "" : "")
                         + "Il vient de ton calendrier. Pour changer le jour ou l'heure, change l'événement : il se met à jour ici en quelques minutes.")
                }
                Section {
                    if trip.needs_place {
                        if let g = trip.guess {
                            Button("Oui, c'est « \(g) »") { Task { await set(Spot(name: g)) } }
                        }
                    } else {
                        SpotLine(Spot(name: trip.address ?? trip.guess ?? trip.title))
                    }
                    NavigationLink("Préciser l'adresse") {
                        SpotPicker(places: places, title: "Où exactement ?") { s in Task { await set(s) } }
                    }
                } header: {
                    Text(trip.needs_place ? "Où exactement ?" : "Lieu")
                } footer: {
                    if trip.needs_place { Text("L'événement n'a pas d'adresse. Je l'ai devinée d'après son titre.") }
                }
                if let tight = trip.tight, !tight.gestures.isEmpty { Section { TightTrip(tight: tight) } }
                Section {
                    Button("Ce n'est pas un trajet", role: .destructive) { confirm = true }
                        .confirmationDialog("Ne plus compter « \(trip.title) » comme un trajet ?", isPresented: $confirm, titleVisibility: .visible) {
                            Button("Ce n'est pas un trajet", role: .destructive) { Task { await set(nil) } }
                        } message: { Text("L'événement reste dans ton calendrier.") }
                }
            }
            .disabled(busy)
            .navigationTitle("Trajet du calendrier")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    if busy { ProgressView() } else { Button("Fermer") { dismiss() } }
                }
            }
            .task { places = (try? await API().places()) ?? [] }
        }
    }

    private func set(_ s: Spot?) async {
        guard let uid = trip.uid else { return }
        busy = true
        defer { busy = false }
        do {
            try await API().setEventPlace(uid, s)
            store.toast = s == nil ? "Ce n'est plus un trajet" : "Lieu noté"
            dismiss()
            await store.tripsChanged()
        } catch { self.error = error.shown }
    }
}
