package expo.modules.pharmaosdevice

import android.content.Context
import com.facebook.react.modules.network.OkHttpClientProvider
import java.security.KeyStore
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

/**
 * D19 option A: replace RN's OkHttp factory so every `fetch`/`XHR` in the app
 * goes through a client that trusts the PharmaOS root and nothing else.
 *
 * Called from MainApplication.onCreate by plugins/withPharmaOsTrust.js. Until
 * `PinnedTrust.installRoot()` has run there is no root, so the factory leaves
 * the default client in place and the app cannot reach the server at all —
 * which is the intended failure (pair first, then talk).
 *
 * UNVERIFIED: never compiled or run. See UNVERIFIED.md item 5.
 */
object PharmaOsOkHttpFactory {
    @Volatile private var installed = false

    fun install(context: Context) {
        if (installed) return
        val trust = PinnedTrust.current() ?: return
        val keyStore = KeyStore.getInstance(KeyStore.getDefaultType()).apply { load(null, null) }
        val tmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
        tmf.init(keyStore)
        val ctx = SSLContext.getInstance("TLS")
        ctx.init(null, arrayOf<X509TrustManager>(trust), null)
        OkHttpClientProvider.setOkHttpClientFactory {
            OkHttpClientProvider.createClientBuilder(context)
                .sslSocketFactory(ctx.socketFactory, trust)
                .build()
        }
        installed = true
    }
}
