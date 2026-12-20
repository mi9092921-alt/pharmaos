package expo.modules.pharmaosdevice

import java.io.ByteArrayInputStream
import java.security.KeyStore
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

/**
 * The app's trust anchor: the PharmaOS root read at RUNTIME (not compiled in), so
 * a re-paired root replaces it without a new APK (plan §5.2, D19).
 *
 * UNVERIFIED: written for G1c, never executed. See UNVERIFIED.md.
 */
object PinnedTrust {
    @Volatile private var manager: X509TrustManager? = null

    fun trustManagerFor(rootPem: String): X509TrustManager {
        val cert = CertificateFactory.getInstance("X.509")
            .generateCertificate(ByteArrayInputStream(rootPem.toByteArray(Charsets.UTF_8)))
                as X509Certificate
        val ks = KeyStore.getInstance(KeyStore.getDefaultType()).apply {
            load(null, null)
            setCertificateEntry("pharmaos-root", cert)
        }
        val tmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
        tmf.init(ks)
        val pinned = tmf.trustManagers.filterIsInstance<X509TrustManager>().first()
        manager = pinned
        return pinned
    }

    fun current(): X509TrustManager? = manager
}
