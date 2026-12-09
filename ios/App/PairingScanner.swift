import SwiftUI
import VisionKit

/// Lire le QR code du serveur depuis l'appli (le même code s'ouvre aussi depuis l'appareil photo de l'iPhone).
struct PairingScanner: View {
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Group {
                if DataScannerViewController.isSupported && DataScannerViewController.isAvailable {
                    ScannerView { url in
                        dismiss()
                        store.askPair(url)
                    }
                    .ignoresSafeArea()
                    .overlay(alignment: .bottom) {
                        Text("Vise le QR code affiché par ton serveur : Plus, Appareils, « Relier un iPhone ».")
                            .font(.subheadline).multilineTextAlignment(.center)
                            .padding(16).background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 18))
                            .padding(20)
                    }
                } else {
                    VStack(alignment: .leading, spacing: 12) {
                        Image(systemName: "qrcode.viewfinder").font(.system(size: 44, weight: .thin))
                        Text("Lecture impossible ici").font(.title3.weight(.semibold))
                        Text("Ouvre l'appareil photo de l'iPhone et vise le QR code affiché par ton serveur (Plus, Appareils, « Relier un iPhone ») : Électron libre s'ouvre et se relie toute seule.")
                            .foregroundStyle(Look.text2)
                    }
                    .padding(24)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                }
            }
            .navigationTitle("Relier à mon serveur")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Annuler") { dismiss() } } }
        }
    }
}

private struct ScannerView: UIViewControllerRepresentable {
    let found: (URL) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(found: found) }

    func makeUIViewController(context: Context) -> DataScannerViewController {
        let vc = DataScannerViewController(recognizedDataTypes: [.barcode(symbologies: [.qr])],
                                           qualityLevel: .balanced, isHighlightingEnabled: true)
        vc.delegate = context.coordinator
        try? vc.startScanning()
        return vc
    }

    func updateUIViewController(_ vc: DataScannerViewController, context: Context) {}

    final class Coordinator: NSObject, DataScannerViewControllerDelegate {
        let found: (URL) -> Void
        private var done = false
        init(found: @escaping (URL) -> Void) { self.found = found }

        func dataScanner(_ scanner: DataScannerViewController, didAdd items: [RecognizedItem], allItems: [RecognizedItem]) {
            for item in items {
                if case .barcode(let b) = item, let s = b.payloadStringValue, let u = URL(string: s),
                   u.scheme == "electronlibre", !done {
                    done = true
                    scanner.stopScanning()
                    found(u)
                    return
                }
            }
        }
    }
}
