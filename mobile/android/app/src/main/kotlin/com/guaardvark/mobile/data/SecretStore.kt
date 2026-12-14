package com.guaardvark.mobile.data

import android.content.Context
import android.util.Base64
import androidx.core.content.edit
import com.google.crypto.tink.Aead
import com.google.crypto.tink.KeyTemplates
import com.google.crypto.tink.RegistryConfiguration
import com.google.crypto.tink.aead.AeadConfig
import com.google.crypto.tink.integration.android.AndroidKeysetManager
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import javax.inject.Inject
import javax.inject.Singleton

/**
 * API keys, one per machine, encrypted with Tink AES-256-GCM under a keyset
 * that is itself encrypted by an Android Keystore master key. The ciphertexts
 * live in gx_secrets.xml and the keyset in gx_keyset.xml, both excluded from
 * backup and device transfer. A key is bound to its machine id as associated
 * data, so a ciphertext cannot be moved to another machine's slot.
 */
@Singleton
class SecretStore @Inject constructor(@ApplicationContext context: Context) {
    private val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    private val aead: Aead by lazy {
        AeadConfig.register()
        AndroidKeysetManager.Builder()
            .withSharedPref(context, KEYSET_NAME, KEYSET_PREFS)
            .withKeyTemplate(KeyTemplates.get("AES256_GCM"))
            .withMasterKeyUri(MASTER_KEY_URI)
            .build()
            .keysetHandle
            .getPrimitive(RegistryConfiguration.get(), Aead::class.java)
    }

    private val _changes = MutableStateFlow(0)

    /** Bumps whenever a key is saved or removed. */
    val changes: StateFlow<Int> = _changes.asStateFlow()

    fun apiKey(machineId: String): String? {
        val stored = prefs.getString(slot(machineId), null) ?: return null
        return runCatching {
            String(aead.decrypt(Base64.decode(stored, Base64.NO_WRAP), machineId.toByteArray()), Charsets.UTF_8)
        }.getOrNull()
    }

    fun hasKey(machineId: String): Boolean = prefs.contains(slot(machineId))

    fun setApiKey(machineId: String, key: String) {
        val ct = aead.encrypt(key.trim().toByteArray(Charsets.UTF_8), machineId.toByteArray())
        prefs.edit { putString(slot(machineId), Base64.encodeToString(ct, Base64.NO_WRAP)) }
        _changes.value++
    }

    fun removeApiKey(machineId: String) {
        prefs.edit { remove(slot(machineId)) }
        _changes.value++
    }

    private fun slot(machineId: String) = "key_$machineId"

    private companion object {
        const val PREFS = "gx_secrets"
        const val KEYSET_PREFS = "gx_keyset"
        const val KEYSET_NAME = "gx_api_keys"
        const val MASTER_KEY_URI = "android-keystore://gx_api_keys_master"
    }
}
