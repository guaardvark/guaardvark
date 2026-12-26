package com.guaardvark.mobile.ui.approvals

import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_STRONG
import androidx.biometric.BiometricPrompt
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity
import com.guaardvark.mobile.R
import com.guaardvark.mobile.approval.visibleText
import com.guaardvark.mobile.ui.common.findActivity

/** Asks for the fingerprint that unlocks a [SigningRequest]'s signature. */
fun interface ApprovalPrompt {
    fun ask(request: SigningRequest, onPassed: () -> Unit, onEnded: (reason: String?) -> Unit)
}

/** About what the system's prompt shows of a description before it cuts it off by itself. */
private const val PROMPT_CHARS = 160

/**
 * The phone's biometric prompt, tied to the signature: without a strong biometric the key store does
 * not sign, whatever the app is told. There is no PIN choice.
 */
@Composable
fun rememberApprovalPrompt(): ApprovalPrompt {
    val context = LocalContext.current
    return remember(context) {
        ApprovalPrompt { request, onPassed, onEnded ->
            val activity = context.findActivity() as? FragmentActivity ?: return@ApprovalPrompt onEnded(null)
            val a = request.approval
            val text = visibleText(a.text.orEmpty())
            val info = BiometricPrompt.PromptInfo.Builder()
                .setTitle(activity.getString(R.string.voice_prompt_title, request.machine.name))
                .setSubtitle(listOf(a.member, a.folder).filter { !it.isNullOrBlank() }.joinToString(" · ") { visibleText(it!!) })
                .setDescription(
                    if (text.length <= PROMPT_CHARS && '\n' !in text) text
                    else activity.getString(R.string.voice_prompt_start, text.lineSequence().first().take(PROMPT_CHARS).trimEnd { it.isHighSurrogate() }),
                )
                .setNegativeButtonText(activity.getString(R.string.cancel))
                .setAllowedAuthenticators(BIOMETRIC_STRONG)
                .setConfirmationRequired(true)
                .build()
            val callback = object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) = onPassed()
                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) = onEnded(
                    when (errorCode) {
                        BiometricPrompt.ERROR_USER_CANCELED, BiometricPrompt.ERROR_NEGATIVE_BUTTON, BiometricPrompt.ERROR_CANCELED -> null
                        else -> errString.toString()
                    },
                )
            }
            BiometricPrompt(activity, ContextCompat.getMainExecutor(activity), callback)
                .authenticate(info, BiometricPrompt.CryptoObject(request.signature))
        }
    }
}
