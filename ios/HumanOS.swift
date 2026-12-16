import SwiftUI
import WebKit

@main
struct HumanOSApp: App {
    var body: some Scene {
        WindowGroup { HumanOSView() }
    }
}

struct HumanOSView: View {
    @State private var failed = false
    @State private var loading = true
    @State private var retry = 0

    var body: some View {
        ZStack {
            HumanOSWebView(loading: $loading, failed: $failed)
                .id(retry)
                .ignoresSafeArea(.container, edges: .all)
            if failed {
                VStack(spacing: 16) {
                    Text("Не удалось открыть HumanOS").font(.headline)
                    Text("Проверьте подключение к интернету.")
                    Button("Повторить") {
                        failed = false
                        loading = true
                        retry += 1
                    }.buttonStyle(.borderedProminent)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(Color(uiColor: .systemBackground))
            } else if loading {
                ProgressView("Загрузка HumanOS")
                    .padding()
                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
                    .allowsHitTesting(false)
            }
        }
    }
}

struct HumanOSWebView: UIViewRepresentable {
    private static let home = URL(string: "https://humanos-7rq2.onrender.com/")!
    @Binding var loading: Bool
    @Binding var failed: Bool

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.allowsInlineMediaPlayback = true
        config.userContentController.addUserScript(WKUserScript(
            source: Self.fullScreenLayout,
            injectionTime: .atDocumentStart,
            forMainFrameOnly: true
        ))
        let browser = WKWebView(frame: .zero, configuration: config)
        browser.scrollView.contentInsetAdjustmentBehavior = .never
        browser.navigationDelegate = context.coordinator
        browser.uiDelegate = context.coordinator
        browser.allowsBackForwardNavigationGestures = true
        browser.load(URLRequest(url: Self.home))
        return browser
    }

    private static let fullScreenLayout = """
    document.addEventListener('DOMContentLoaded', () => {
        const viewport = document.querySelector('meta[name="viewport"]');
        if (viewport && !viewport.content.includes('viewport-fit=')) {
            viewport.content += ', viewport-fit=cover';
        }
        const root = document.documentElement;
        root.style.backgroundColor = 'var(--bg, Canvas)';
        root.style.scrollPaddingTop = 'env(safe-area-inset-top)';
        const body = document.body;
        body.style.paddingTop = 'env(safe-area-inset-top)';
        body.style.paddingRight = 'env(safe-area-inset-right)';
        body.style.paddingBottom = 'env(safe-area-inset-bottom)';
        body.style.paddingLeft = 'env(safe-area-inset-left)';
    }, { once: true });
    """

    func updateUIView(_ browser: WKWebView, context: Context) {
        context.coordinator.view = self
    }

    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate {
        var view: HumanOSWebView

        init(_ view: HumanOSWebView) { self.view = view }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            view.loading = false
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            handleFailure(error)
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            handleFailure(error)
        }

        private func handleFailure(_ error: Error) {
            let failure = error as NSError
            if failure.domain == NSURLErrorDomain && failure.code == NSURLErrorCancelled { return }
            view.loading = false
            view.failed = true
        }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            guard let url = action.request.url else {
                decisionHandler(.cancel)
                return
            }
            if url.scheme == "https", url.host == HumanOSWebView.home.host, url.port == nil || url.port == 443 {
                decisionHandler(.allow)
            } else {
                if action.navigationType == .linkActivated, ["https", "http"].contains(url.scheme ?? "") {
                    UIApplication.shared.open(url)
                }
                decisionHandler(.cancel)
            }
        }

        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                     for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            guard navigationAction.targetFrame == nil,
                  let url = navigationAction.request.url,
                  ["https", "http"].contains(url.scheme ?? "") else { return nil }
            if url.scheme == "https", url.host == HumanOSWebView.home.host, url.port == nil || url.port == 443 {
                webView.load(navigationAction.request)
            } else {
                UIApplication.shared.open(url)
            }
            return nil
        }
    }
}
