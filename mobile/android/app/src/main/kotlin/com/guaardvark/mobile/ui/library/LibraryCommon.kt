package com.guaardvark.mobile.ui.library

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.guaardvark.mobile.i18n.LocalI18n
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.IndexStatus
import com.guaardvark.mobile.net.indexingMessage
import com.guaardvark.mobile.R
import androidx.compose.ui.res.stringResource

/**
 * A message for the person, kept as a web UI translation key and its arguments
 * until it is shown, or as the backend's own words ([raw]).
 */
data class Msg(val key: String? = null, val args: Map<String, Any?> = emptyMap(), val raw: String? = null, val error: Boolean = false) {
    companion object {
        fun of(key: String, vararg args: Pair<String, Any?>, error: Boolean = false) = Msg(key, args.toMap(), error = error)
        fun raw(text: String, error: Boolean = false) = Msg(raw = text, error = error)
    }
}

/** Stands for the library's root folder in a message; shown as documents.rootFolderName. */
object RootFolder

/** Keys the app words itself rather than the web UI's translations. */
object AppMsg {
    /** FileDesktop.jsx:indexingMessage, from "queued", "skipped" and "folders". */
    const val INDEXING = "app.indexing"
    /** R.string.saved_to with "name" and "folder". */
    const val SAVED = "app.saved"
}

@Composable
fun msgText(m: Msg): String {
    m.raw?.let { return it }
    val locale = LocalConfiguration.current.locales[0]
    val i18n = LocalI18n.current
    val args = m.args.mapValues { (_, v) -> if (v === RootFolder) i18n.t("documents.rootFolderName", locale) else v }
    return when (m.key) {
        AppMsg.INDEXING -> indexingMessage(
            (args["queued"] as? Int) ?: 0, (args["skipped"] as? Int) ?: 0, (args["folders"] as? Int) ?: 0,
        ) { k, a -> i18n.t(k, locale, a) }
        AppMsg.SAVED -> stringResource(R.string.saved_to, args["name"].toString(), args["folder"].toString())
        else -> i18n.t(m.key ?: "", locale, args)
    }
}

/** One transfer in progress (an upload, or a download to save, open or share). */
data class Transfer(
    val id: String, val name: String, val done: Long = 0, val total: Long? = null, val failed: GxError? = null, val finished: Boolean = false,
    /** From this phone to the machine; it stops when the screen closes. */
    val upload: Boolean = false,
) {
    val fraction: Float? get() = total?.takeIf { it > 0 }?.let { (done.toDouble() / it).toFloat().coerceIn(0f, 1f) }
}

/** "12.3 MB", as the web UI's file cards show sizes. */
fun formatSize(bytes: Long?): String {
    bytes ?: return ""
    if (bytes < 1024) return "$bytes B"
    val kb = bytes / 1024.0
    if (kb < 1024) return "%.1f KB".format(kb)
    val mb = kb / 1024.0
    if (mb < 1024) return "%.1f MB".format(mb)
    return "%.2f GB".format(mb / 1024.0)
}

/**
 * The index status dot of components/documents/fileUtils.jsx (IndexStatusIndicator):
 * green indexed, orange in progress, red error, none otherwise.
 */
@Composable
fun IndexDot(status: String?, modifier: Modifier = Modifier) {
    val color = when (status) {
        IndexStatus.INDEXED -> Color(0xFF4CAF50)
        in IndexStatus.IN_PROGRESS -> Color(0xFFFF9800)
        IndexStatus.ERROR -> MaterialTheme.colorScheme.error
        else -> return
    }
    val label = msgText(Msg.of(when (status) {
        IndexStatus.INDEXED -> "documents.indexStatus.indexed"
        "INDEXING" -> "documents.indexStatus.indexing"
        "PENDING" -> "documents.indexStatus.pending"
        else -> "documents.indexStatus.error"
    }))
    Box(
        modifier.size(10.dp).background(color, CircleShape).testTag("indexDot-$status")
            .semantics { contentDescription = label },
    )
}
