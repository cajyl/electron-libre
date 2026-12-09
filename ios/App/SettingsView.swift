import SwiftUI

/// Le serveur et sa clé. La clé va dans le trousseau, jamais affichée en clair une fois enregistrée.
struct SettingsView: View {
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss
    @State private var url = Server.url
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

                Section {
                    TextField("https://…", text: $url)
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
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    if hasKey {
                        Button("Oublier la clé", role: .destructive) {
                            Server.setKey(nil)
                            hasKey = false
                        }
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
                    Button("Essayer avec des données d'exemple") {
                        url = Server.demoURL
                        Task { await save() }
                    }
                    .foregroundStyle(Look.text2)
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
        .presentationBackground(.ultraThinMaterial)
        .sheet(isPresented: $scan) { PairingScanner().environment(store) }
    }

    private func save() async {
        testing = true
        defer { testing = false }
        // autre serveur sans nouvelle clé : l'ancienne clé est effacée, elle ne part jamais vers un autre serveur
        let oldHost = URL(string: Server.url)?.host()?.lowercased()
        let newHost = URL(string: url)?.host()?.lowercased()
        if key.isEmpty, oldHost != newHost, !Server.isDemo {
            Server.setKey(nil)
            hasKey = false
        }
        Server.url = url
        if !key.isEmpty {
            Server.setKey(key)
            key = ""
            hasKey = true
        }
        do {
            let g = try await API().glance()
            ok = true
            result = Server.isDemo ? "Mode démo : données d'exemple, rien n'est envoyé"
                : "Connecté : \(g.name), \(Fmt.num(g.car.soc)) %"
            store.epoch += 1
            await store.refresh()
        } catch {
            ok = false
            result = error.localizedDescription
        }
    }
}
