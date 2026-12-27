package com.guaardvark.mobile.share

import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.content.IntentCompat
import com.guaardvark.mobile.data.LocalFile
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** What another app shared: text (a note or a link), and files by content URI. */
data class SharedContent(val text: String? = null, val subject: String? = null, val uris: List<Uri> = emptyList()) {
    val isEmpty: Boolean get() = text.isNullOrBlank() && uris.isEmpty()

    /** The text as it is sent: the subject on its own line above it when both came. */
    val fullText: String?
        get() = text?.takeIf { it.isNotBlank() }?.let { t -> subject?.takeIf { it.isNotBlank() && !t.contains(it) }?.let { "$it\n$t" } ?: t }

    /** True when the text is one web link and nothing else. */
    val isLink: Boolean get() = text?.trim()?.let { LINK.matches(it) } == true && uris.isEmpty()

    companion object {
        private val LINK = Regex("""https?://\S+""")

        /** Reads an ACTION_SEND or ACTION_SEND_MULTIPLE intent; anything else is empty. */
        fun from(intent: Intent?): SharedContent {
            intent ?: return SharedContent()
            val text = intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString()
            val subject = intent.getStringExtra(Intent.EXTRA_SUBJECT)
            val uris = when (intent.action) {
                Intent.ACTION_SEND -> listOfNotNull(IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java))
                Intent.ACTION_SEND_MULTIPLE -> IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, Uri::class.java).orEmpty()
                else -> return SharedContent()
            }.ifEmpty { clipUris(intent.clipData) }
            return SharedContent(text, subject, uris.distinct())
        }

        private fun clipUris(clip: ClipData?): List<Uri> =
            clip?.let { c -> (0 until c.itemCount).mapNotNull { c.getItemAt(it).uri } }.orEmpty()
    }
}

/**
 * Passes on read access to the shared files: an Intent to our own component
 * carrying them as ClipData with FLAG_GRANT_READ_URI_PERMISSION keeps them
 * readable after the share screen closes, for as long as that component runs.
 */
fun Intent.grantingRead(uris: List<Uri>, context: Context): Intent {
    if (uris.isEmpty()) return this
    val clip = ClipData.newUri(context.contentResolver, "shared", uris.first())
    uris.drop(1).forEach { clip.addItem(ClipData.Item(it)) }
    clipData = clip
    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    return this
}

/**
 * Starts [intent] with read access to [uris]. Android refuses the whole start when the app that
 * shared never gave that access; the screen then opens without it and says what it could not read.
 */
internal fun startGrantingRead(intent: Intent, uris: List<Uri>, context: Context, start: (Intent) -> Unit) {
    try {
        start(Intent(intent).grantingRead(uris, context))
    } catch (_: SecurityException) {
        start(Intent(intent).grantingRead(uris, context).apply { flags = flags and Intent.FLAG_GRANT_READ_URI_PERMISSION.inv() })
    }
}

/** The URIs a component was handed with [grantingRead]. */
fun Intent.grantedUris(): List<Uri> = clipData?.let { c -> (0 until c.itemCount).mapNotNull { c.getItemAt(it).uri } }.orEmpty()

/**
 * Content shared into a chat, waiting for the chat screen to take it. In memory
 * only: the share screen and the chat run in the same process, and the
 * content never touches disk or an Intent extra.
 */
data class PendingChatShare(val machineId: String, val text: String?, val files: List<LocalFile>)

object ShareInbox {
    private val pending = MutableStateFlow<PendingChatShare?>(null)
    val state: StateFlow<PendingChatShare?> = pending.asStateFlow()

    fun put(share: PendingChatShare) { pending.value = share }

    /** Takes the share for [machineId], once. */
    fun take(machineId: String): PendingChatShare? {
        val p = pending.value ?: return null
        if (p.machineId != machineId) return null
        pending.value = null
        return p
    }
}
