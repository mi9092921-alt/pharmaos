package expo.modules.pharmaosdevice

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec

/**
 * The device key: ECDSA P-256 generated inside Android Keystore and never exported.
 *
 * Key properties follow plan §5.2: `setUserAuthenticationRequired(false)` only —
 * background refresh cannot wait for the user — and deliberately NO
 * `setInvalidatedByBiometricEnrollment`, which applies only to keys that require
 * user authentication, so enrolling a fingerprint must not kill the key.
 *
 * UNVERIFIED: none of this has run on a device. See UNVERIFIED.md.
 */
object DeviceKey {
    private const val ALIAS = "pharmaos.device.key"
    private const val PROVIDER = "AndroidKeyStore"

    private fun keyStore(): KeyStore =
        KeyStore.getInstance(PROVIDER).apply { load(null) }

    fun ensureKey(): Boolean {
        val ks = keyStore()
        if (ks.containsAlias(ALIAS)) return false
        val gen = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, PROVIDER)
        gen.initialize(
            KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
                .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setUserAuthenticationRequired(false)
                .build()
        )
        gen.generateKeyPair()
        return true
    }

    fun hasKey(): Boolean = keyStore().containsAlias(ALIAS)

    /** SPKI DER, base64 — the exact bytes the server stores and hashes. */
    fun publicKeySpkiBase64(): String {
        val cert = keyStore().getCertificate(ALIAS) ?: error("no device key")
        return Base64.encodeToString(cert.publicKey.encoded, Base64.NO_WRAP)
    }

    /** hex SHA-256 of the SPKI DER — the `key_thumbprint` the server stores. */
    fun thumbprintHex(): String {
        val der = java.util.Base64.getDecoder().decode(publicKeySpkiBase64())
        val digest = java.security.MessageDigest.getInstance("SHA-256").digest(der)
        return digest.joinToString("") { "%02x".format(it) }
    }

    fun signBase64(message: String): String {
        val entry = keyStore().getEntry(ALIAS, null) as? KeyStore.PrivateKeyEntry
            ?: error("no device key")
        val key: PrivateKey = entry.privateKey
        val sig = Signature.getInstance("SHA256withECDSA")
        sig.initSign(key)
        sig.update(message.toByteArray(Charsets.UTF_8))
        return Base64.encodeToString(sig.sign(), Base64.NO_WRAP)
    }

    fun delete() {
        val ks = keyStore()
        if (ks.containsAlias(ALIAS)) ks.deleteEntry(ALIAS)
    }
}
