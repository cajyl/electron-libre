import SwiftUI

/// Le serveur et sa clé. La clé va dans le trousseau, jamais affichée en clair une fois enregistrée. Rien ne remplace le serveur
/// relié avant qu'un autre ait répondu, et la démonstration le garde de côté (24/12/2026).
struct SettingsView: View {
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss
    @State private var url = Server.linkedURL
    @State private var key = ""
    @State private var hasKey = !(Server.key ?? "").isEmpty
    @State private var result: String?
    @State private var ok = false
    @State private var testing = false
    @State private var scan = false

    var body: some View {
        NavigationStack {
            Form {
                // le plus simple : le QR code du serveur ; l'adresse et la clé à la main restent possibles dessous
                Section {
                    Button { scan = true } label: { Label("Scanner le QR code du serveur", systemImage: "qrcode.viewfinder") }
                } footer: {
                    Text("Sur ton serveur : Plus, Appareils, « Relier un iPhone ». Ou vise le QR code avec l'appareil photo de l'iPhone. Cet iPhone reçoit sa propre clé, rangée dans son trousseau, jamais affichée.")
                }

                if Server.isDemo {
                    Section {
                        Button(Server.aside == nil ? "Quitter la démo" : "Quitter la démo, revenir à mon serveur") {
                            Task { await store.leaveDemo(); dismiss() }
                        }
                    } footer: {
                        Text(Server.aside == nil ? "Ce que tu vois est inventé, rien n'est envoyé."
                             : "Ce que tu vois est inventé, rien n'est envoyé. Ton serveur et sa clé sont gardés sur cet iPhone.")
                    }
                }

                Section {
                    TextField("https://…", text: $url)
                        .accessibilityLabel("Adresse du serveur")
                        .onSubmit { Task { await save() } }
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .textContentType(.URL)
                } header: {
                    Text("À la main : adresse du serveur")
                } footer: {
                    Text("Pour sortir de chez toi sans rien exposer sur Internet, Tailscale est le plus simple.")
                }

                Section {
                    SecureField(hasKey ? "Clé enregistrée (laisser vide pour la garder)" : "Clé de l'API", text: $key)
                        .accessibilityLabel(hasKey ? "Clé de l'API, déjà enregistrée" : "Clé de l'API")
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    if hasKey, !Server.isDemo {
                        Button("Oublier la clé", role: .destructive) {
                            Task { testing = true; await store.forgetKey(); hasKey = false; result = nil; testing = false }
                        }
                        .disabled(testing)
                    }
                } header: {
                    Text("Clé")
                } footer: {
                    Text("La clé principale du serveur (CHARGEPLAN_API_TOKEN), si tu n'utilises pas le QR code. Gardée dans le trousseau de l'iPhone, partagée avec les widgets.")
                }

                Section {
                    Button {
                        Task { await save() }
                    } label: {
                        HStack {
                            Text("Enregistrer et essayer")
                            Spacer()
                            if testing { ProgressView() }
                        }
                    }
                    .disabled(testing)
                    if !Server.isDemo {
                        Button("Essayer avec des données d'exemple") { Task { await store.enterDemo(); dismiss() } }
                            .foregroundStyle(Look.text2).disabled(testing)
                    }
                    if let result {
                        Label(result, systemImage: ok ? "checkmark.circle.fill" : "xmark.octagon.fill")
                            .foregroundStyle(ok ? Look.charge : .white)
                    }
                }
            }
            .navigationTitle("Réglages")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("OK") { dismiss() } }
            }
        }
        .sheet(isPresented: $scan) { PairingScanner().environment(store) }
    }

    private func save() async {
        testing = true
        defer { testing = false }
        let new = url.trimmingCharacters(in: .whitespacesAndNewlines), old = Server.linkedURL
        if new.lowercased() == Server.demoURL { await store.enterDemo(); dismiss(); return }
        // la clé enregistrée ne part jamais vers un autre serveur que le sien
        let before = API.linked, same = Server.home(old) != nil && Server.home(old) == Server.home(new)
        let typed = key.trimmingCharacters(in: .whitespacesAndNewlines)
        let secret = typed.isEmpty ? (same ? before?.key : nil) : Server.home(new).map { Server.Secret(value: typed, home: $0) }
        do {
            // on essaie d'abord : une faute de frappe ne coûte ni l'adresse ni la clé d'avant
            let g = try await API(baseURL: new, key: secret, car: 1).glance()
            let moved = new != old || !typed.isEmpty || Server.isDemo
            Server.link(new, key: secret?.value)
            key = ""
            hasKey = !(Server.key ?? "").isEmpty
            ok = true
            result = "Connecté : \(g.name), \(Fmt.num(g.car.soc)) %"
            // l'ancien serveur n'écrit plus à cet iPhone, même quitté pendant la démonstration ; une autre clé en fait un autre appareil
            if moved { await store.joined(leaving: !same || secret != before?.key ? before : nil) } else { await store.refresh(); await Push.shared.sync(); await Push.shared.checkAlerts() }
        } catch is CancellationError {
        } catch {
            ok = false
            result = error.localizedDescription + (old.isEmpty || (same && typed.isEmpty) ? "" : " Rien n'a changé : ton serveur d'avant est gardé.")
        }
    }
}
