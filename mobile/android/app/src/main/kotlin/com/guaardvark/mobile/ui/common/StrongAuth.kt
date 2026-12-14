package com.guaardvark.mobile.ui.common

import android.app.Activity
import android.app.KeyguardManager
import android.content.Context
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_STRONG
import androidx.biometric.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import androidx.biometric.BiometricPrompt
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity

/** The outcome of asking the phone's owner to prove it is them. */
enum class StrongAuthResult { PASSED, FAILED, UNAVAILABLE }

/**
 * Asks for a strong biometric or the device credential (PIN, pattern, password)
 * before a risky answer is sent. Android 11+ uses BiometricPrompt with
 * BIOMETRIC_STRONG or DEVICE_CREDENTIAL; older versions, which cannot combine
 * the two in BiometricPrompt, confirm the device credential through
 * KeyguardManager. A phone without a screen lock cannot pass: UNAVAILABLE,
 * and the answer is not sent.
 */
fun interface StrongAuth {
    fun request(title: String, subtitle: String, onResult: (StrongAuthResult) -> Unit)
}

@Composable
fun rememberStrongAuth(): StrongAuth {
    val context = LocalContext.current
    val holder = remember { arrayOfNulls<(StrongAuthResult) -> Unit>(1) }
    val keyguardLauncher = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { r ->
        holder[0]?.invoke(if (r.resultCode == Activity.RESULT_OK) StrongAuthResult.PASSED else StrongAuthResult.FAILED)
        holder[0] = null
    }
    return remember(context) {
        StrongAuth { title, subtitle, onResult ->
            val activity = context.findActivity() as? FragmentActivity
            if (activity == null) {
                onResult(StrongAuthResult.UNAVAILABLE)
                return@StrongAuth
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                val allowed = BIOMETRIC_STRONG or DEVICE_CREDENTIAL
                if (BiometricManager.from(activity).canAuthenticate(allowed) != BiometricManager.BIOMETRIC_SUCCESS) {
                    onResult(StrongAuthResult.UNAVAILABLE)
                    return@StrongAuth
                }
                val prompt = BiometricPrompt(activity, ContextCompat.getMainExecutor(activity), object : BiometricPrompt.AuthenticationCallback() {
                    override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) = onResult(StrongAuthResult.PASSED)
                    override fun onAuthenticationError(errorCode: Int, errString: CharSequence) = onResult(StrongAuthResult.FAILED)
                })
                prompt.authenticate(
                    BiometricPrompt.PromptInfo.Builder()
                        .setTitle(title)
                        .setSubtitle(subtitle)
                        .setAllowedAuthenticators(allowed)
                        .build(),
                )
            } else {
                val km = activity.getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager
                @Suppress("DEPRECATION")
                val intent = if (km.isDeviceSecure) km.createConfirmDeviceCredentialIntent(title, subtitle) else null
                if (intent == null) {
                    onResult(StrongAuthResult.UNAVAILABLE)
                } else {
                    holder[0] = onResult
                    keyguardLauncher.launch(intent)
                }
            }
        }
    }
}
