package com.guaardvark.mobile.data

import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_STRONG
import androidx.core.content.edit
import com.guaardvark.mobile.approval.approverId
import dagger.hilt.android.qualifiers.ApplicationContext
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.ProviderException
import java.security.Signature
import java.security.UnrecoverableKeyException
import java.security.spec.ECGenParameterSpec
import javax.inject.Inject
import javax.inject.Singleton

/** Whether this phone can prove its owner with a strong biometric. */
enum class Biometrics { READY, NONE_SET_UP, NO_SENSOR }

/** The key stopped working: a fingerprint or face was added on the phone, or its screen lock was removed. */
class ApproverKeyInvalid : Exception()

/**
 * This phone's keys for approving what the voice team wants to do, one per machine. Each is a P-256
 * key made in the phone's key store (in StrongBox where there is one) that cannot leave it. Every
 * signature needs a strong biometric, never the PIN, and a newly added fingerprint or face ends the key.
 */
@Singleton
class ApproverKeys @Inject constructor(@ApplicationContext private val context: Context) {
    private val store: KeyStore by lazy { KeyStore.getInstance(PROVIDER).apply { load(null) } }

    /** Approver ids only, no secrets: this phone's ended keys per machine, and its key that waits to be approved. */
    private val notes by lazy { context.getSharedPreferences("gx_voice_approver", Context.MODE_PRIVATE) }

    private fun alias(machineId: String) = "voice_approver_$machineId"

    fun biometrics(): Biometrics = when (BiometricManager.from(context).canAuthenticate(BIOMETRIC_STRONG)) {
        BiometricManager.BIOMETRIC_SUCCESS -> Biometrics.READY
        BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED -> Biometrics.NONE_SET_UP
        BiometricManager.BIOMETRIC_ERROR_NO_HARDWARE, BiometricManager.BIOMETRIC_ERROR_UNSUPPORTED -> Biometrics.NO_SENSOR
        // Busy or unknown to an older Android: the prompt itself says what is wrong.
        else -> Biometrics.READY
    }

    /** The SubjectPublicKeyInfo of this phone's key for the machine, or null when there is none. */
    fun publicKey(machineId: String): ByteArray? = store.getCertificate(alias(machineId))?.publicKey?.encoded

    /** Makes a new key for the machine, in place of any older one, and returns its SubjectPublicKeyInfo. */
    fun create(machineId: String): ByteArray {
        publicKey(machineId)?.let { old ->
            notes.edit { putStringSet("$machineId.ended", endedIds(machineId) + approverId(old)) }
        }
        val strongBox = Build.VERSION.SDK_INT >= Build.VERSION_CODES.P &&
            context.packageManager.hasSystemFeature(PackageManager.FEATURE_STRONGBOX_KEYSTORE)
        if (strongBox) {
            // StrongBoxUnavailableException is one of these; some phones announce StrongBox and refuse the key another way.
            try { return generate(machineId, true) } catch (_: ProviderException) { }
        }
        return generate(machineId, false)
    }

    private fun generate(machineId: String, strongBox: Boolean): ByteArray {
        val spec = KeyGenParameterSpec.Builder(alias(machineId), KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .setUserAuthenticationRequired(true)
            .setInvalidatedByBiometricEnrollment(true)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            spec.setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG)
        } else {
            // Before Android 11, -1 is what asks for a biometric at every use.
            @Suppress("DEPRECATION")
            spec.setUserAuthenticationValidityDurationSeconds(-1)
        }
        if (strongBox && Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) spec.setIsStrongBoxBacked(true)
        return KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, PROVIDER)
            .apply { initialize(spec.build()) }.generateKeyPair().public.encoded
    }

    /** A signature waiting for the biometric prompt to unlock it. */
    fun signature(machineId: String): Signature = try {
        val key = store.getKey(alias(machineId), null) as? PrivateKey ?: throw ApproverKeyInvalid()
        Signature.getInstance("SHA256withECDSA").apply { initSign(key) }
    } catch (_: KeyPermanentlyInvalidatedException) {
        throw ApproverKeyInvalid()
    } catch (_: UnrecoverableKeyException) {
        throw ApproverKeyInvalid()
    }

    /** False once a newly added fingerprint or face has ended the key. */
    fun works(machineId: String): Boolean = try { signature(machineId); true } catch (_: ApproverKeyInvalid) { false }

    /** The ids of this phone's earlier keys for the machine, which the machine may still list. */
    fun endedIds(machineId: String): Set<String> = notes.getStringSet("$machineId.ended", null).orEmpty().toSet()

    /** The id of this phone's key when the machine said it waits for a key already listed. */
    fun waitingId(machineId: String): String? = notes.getString("$machineId.waiting", null)

    fun setWaiting(machineId: String, id: String?) = notes.edit { putString("$machineId.waiting", id) }

    /** Drops a key the machine never took. */
    fun discard(machineId: String) = store.deleteEntry(alias(machineId))

    /** Drops everything kept for a machine that is removed from the app. */
    fun forget(machineId: String) {
        discard(machineId)
        notes.edit { remove("$machineId.ended"); remove("$machineId.waiting") }
    }

    private companion object { const val PROVIDER = "AndroidKeyStore" }
}
