package expo.modules.pharmaosdevice

import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition

/**
 * Bridge for the two device capabilities Expo does not provide:
 * a Keystore-held signing key and the runtime-root TrustManager.
 *
 * UNVERIFIED: see UNVERIFIED.md — this has never been built or run.
 */
class PharmaOsDeviceModule : Module() {
    override fun definition() = ModuleDefinition {
        Name("PharmaOsDevice")

        Function("ensureKey") { DeviceKey.ensureKey() }
        Function("hasKey") { DeviceKey.hasKey() }
        Function("publicKeySpki") { DeviceKey.publicKeySpkiBase64() }
        Function("thumbprint") { DeviceKey.thumbprintHex() }
        Function("sign") { message: String -> DeviceKey.signBase64(message) }
        Function("deleteKey") { DeviceKey.delete() }
        Function("installRoot") { rootPem: String ->
            PinnedTrust.trustManagerFor(rootPem)
            true
        }
    }
}
