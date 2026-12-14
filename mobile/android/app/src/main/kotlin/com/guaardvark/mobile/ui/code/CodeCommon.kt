package com.guaardvark.mobile.ui.code

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxError
import java.text.DateFormat
import java.time.Instant
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneOffset
import java.util.Date

/** A line for the screen's notice card: a web UI key with its arguments, or the machine's words. */
data class CodeNotice(
    val key: String? = null,
    val args: Map<String, Any?> = emptyMap(),
    val text: String? = null,
    val level: Level = Level.INFO,
    /** An app string instead (the phone's own words: where a file was saved). */
    val res: Int? = null,
    val resArgs: List<Any> = emptyList(),
) {
    enum class Level { INFO, SUCCESS, WARNING, ERROR }
}

/** An argument that is itself a web UI string: "{{summary}}" filled with a counted line. */
data class ManyKey(val key: String, val ok: Int, val total: Int)

/** The message a web page puts in {{error}}: the machine's own text where it sent one. */
fun GxError.say(): String = when (this) {
    is GxError.Refused -> serverMessage
    is GxError.Server -> serverMessage ?: "HTTP $status"
    else -> message ?: javaClass.simpleName
}

/** Runs [onActive] while the screen is resumed, as a web page's socket and polls live only while it is mounted. */
@Composable
fun LiveWhileShown(onActive: (Boolean) -> Unit) {
    val owner = LocalLifecycleOwner.current
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_RESUME) onActive(true)
            if (e == Lifecycle.Event.ON_PAUSE) onActive(false)
        }
        owner.lifecycle.addObserver(obs)
        if (owner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) onActive(true)
        onDispose { owner.lifecycle.removeObserver(obs); onActive(false) }
    }
}

@Composable
fun NoticeCard(n: CodeNotice, onDismiss: () -> Unit) {
    val args = n.args.map { (k, v) ->
        k to when (v) {
            is ManyKey -> tr(v.key, "ok" to v.ok, "total" to v.total)
            is Reasons -> describeReasons(v.raw)
            else -> v
        }
    }
    val text = n.text ?: n.key?.let { tr(it, *args.toTypedArray()) } ?: n.res?.let { androidx.compose.ui.res.stringResource(it, *n.resArgs.toTypedArray()) } ?: return
    val (container, content) = when (n.level) {
        CodeNotice.Level.ERROR -> MaterialTheme.colorScheme.errorContainer to MaterialTheme.colorScheme.onErrorContainer
        CodeNotice.Level.WARNING -> MaterialTheme.colorScheme.tertiaryContainer to MaterialTheme.colorScheme.onTertiaryContainer
        CodeNotice.Level.SUCCESS -> MaterialTheme.colorScheme.primaryContainer to MaterialTheme.colorScheme.onPrimaryContainer
        CodeNotice.Level.INFO -> MaterialTheme.colorScheme.surfaceContainerHigh to MaterialTheme.colorScheme.onSurface
    }
    Card(Modifier.fillMaxWidth().testTag("codeNotice"), colors = CardDefaults.cardColors(containerColor = container)) {
        Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(text, Modifier.weight(1f).padding(vertical = 8.dp), color = content, style = MaterialTheme.typography.bodyMedium)
            TextButton(onClick = onDismiss) { Text(tr("common.dismiss"), color = content) }
        }
    }
}

@Composable
fun CodeSection(title: String, modifier: Modifier = Modifier, help: String? = null, trailing: (@Composable () -> Unit)? = null, content: @Composable () -> Unit) {
    Card(modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(title, Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
                trailing?.invoke()
            }
            if (help != null) Text(help, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            content()
        }
    }
}

enum class Tone { NEUTRAL, INFO, SUCCESS, WARNING, ERROR, PRIMARY }

/** A small status pill, the web page's Chip. */
@Composable
fun Pill(label: String, tone: Tone = Tone.NEUTRAL, outlined: Boolean = false) {
    val c = MaterialTheme.colorScheme
    val (bg, fg) = when (tone) {
        Tone.NEUTRAL -> c.surfaceContainerHighest to c.onSurfaceVariant
        Tone.INFO -> c.secondaryContainer to c.onSecondaryContainer
        Tone.SUCCESS -> Color(0xFF1B5E20).copy(alpha = 0.85f) to Color(0xFFE8F5E9)
        Tone.WARNING -> c.tertiaryContainer to c.onTertiaryContainer
        Tone.ERROR -> c.errorContainer to c.onErrorContainer
        Tone.PRIMARY -> c.primaryContainer to c.onPrimaryContainer
    }
    Surface(
        shape = RoundedCornerShape(50),
        color = if (outlined) Color.Transparent else bg,
        border = if (outlined) androidx.compose.foundation.BorderStroke(1.dp, bg) else null,
    ) {
        Text(label, Modifier.padding(horizontal = 8.dp, vertical = 2.dp), style = MaterialTheme.typography.labelSmall, color = if (outlined) c.onSurface else fg, maxLines = 1)
    }
}

/** Monospace text in a dark box, scrolled both ways inside [maxHeight]. */
@Composable
fun MonoBlock(text: String, modifier: Modifier = Modifier, maxHeight: Dp = 240.dp) {
    Box(
        modifier.fillMaxWidth().heightIn(max = maxHeight).background(Color(0xFF15171A), RoundedCornerShape(8.dp))
            .verticalScroll(rememberScrollState()).horizontalScroll(rememberScrollState()).padding(10.dp),
    ) {
        SelectionContainer { Text(text, color = Color(0xFFE0E0E0), fontFamily = FontFamily.Monospace, fontSize = 11.sp, lineHeight = 14.sp, softWrap = false) }
    }
}

/** A unified diff with added lines green and removed lines red, as the web page's diff highlighter shows it. */
@Composable
fun DiffBlock(diff: String, modifier: Modifier = Modifier, maxHeight: Dp = 340.dp) {
    val styled = remember(diff) { diffText(diff) }
    Box(
        modifier.fillMaxWidth().heightIn(max = maxHeight).background(Color(0xFF15171A), RoundedCornerShape(8.dp))
            .verticalScroll(rememberScrollState()).horizontalScroll(rememberScrollState()).padding(10.dp),
    ) {
        SelectionContainer { Text(styled, color = Color(0xFFE0E0E0), fontFamily = FontFamily.Monospace, fontSize = 11.sp, lineHeight = 14.sp, softWrap = false) }
    }
}

fun diffText(diff: String): AnnotatedString = buildAnnotatedString {
    diff.lines().forEachIndexed { i, line ->
        if (i > 0) append('\n')
        val color = when {
            line.startsWith("+++") || line.startsWith("---") -> Color(0xFF9E9E9E)
            line.startsWith("@@") -> Color(0xFF64B5F6)
            line.startsWith("+") -> Color(0xFF81C784)
            line.startsWith("-") -> Color(0xFFE57373)
            else -> null
        }
        if (color != null) withStyle(SpanStyle(color = color, fontWeight = if (line.startsWith("@@")) FontWeight.Medium else null)) { append(line) } else append(line)
    }
}

/**
 * The web UI's ConfirmActionDialog: what happens, what is affected, what is left alone, and
 * whether it can be undone, with Cancel and the action.
 */
@Composable
fun ConfirmActionDialog(
    title: String,
    description: String,
    confirmLabel: String,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit,
    facts: List<Pair<String, String>> = emptyList(),
    keeps: String? = null,
    reversible: Boolean = false,
    extra: String? = null,
    destructive: Boolean = true,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(description)
                if (extra != null) Text(extra, color = MaterialTheme.colorScheme.tertiary, style = MaterialTheme.typography.bodySmall)
                facts.forEach { (k, v) ->
                    Row { Text(k, Modifier.padding(end = 8.dp), style = MaterialTheme.typography.labelMedium); Text(v, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace) }
                }
                if (keeps != null) Text(tr("settings.ui.confirmDialog.notTouched", "keeps" to keeps), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (!reversible) Text(tr("settings.ui.confirmDialog.cannotUndo"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
            }
        },
        confirmButton = {
            TextButton(onClick = onConfirm, modifier = Modifier.testTag("confirmAction")) {
                Text(confirmLabel, color = if (destructive) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary)
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(tr("settings.ui.confirmDialog.cancel")) } },
    )
}

/** A server time in the phone's locale; a time without a zone is UTC, as formatServerTime reads it. */
@Composable
fun serverTime(iso: String?): String {
    val locale = LocalConfiguration.current.locales[0]
    val ms = parseServerTime(iso) ?: return iso?.takeIf { it.isNotBlank() } ?: "—"
    return DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT, locale).format(Date(ms))
}

fun parseServerTime(iso: String?): Long? {
    if (iso.isNullOrBlank()) return null
    return runCatching { OffsetDateTime.parse(iso).toInstant().toEpochMilli() }.getOrNull()
        ?: runCatching { Instant.parse(iso).toEpochMilli() }.getOrNull()
        ?: runCatching { LocalDateTime.parse(iso).toInstant(ZoneOffset.UTC).toEpochMilli() }.getOrNull()
}

/** "3 minutes ago" in the web UI's words (settingsAccess.fixes.*Ago). */
@Composable
fun relativeAge(iso: String?): String {
    val ms = parseServerTime(iso) ?: return ""
    val s = ((System.currentTimeMillis() - ms) / 1000).coerceAtLeast(0)
    return when {
        s < 60 -> tr("settingsAccess.fixes.secondsAgo", "count" to s)
        s < 3600 -> tr("settingsAccess.fixes.minutesAgo", "count" to s / 60)
        s < 86400 -> tr("settingsAccess.fixes.hoursAgo", "count" to s / 3600)
        else -> tr("settingsAccess.fixes.daysAgo", "count" to s / 86400)
    }
}

/** A list or section's empty line. */
@Composable
fun EmptyLine(text: String) {
    Text(text, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
}

/** A web UI string, or [fallback] when the web UI has no such key (a value the machine sent that the page has no name for). */
@Composable
fun trOr(key: String, fallback: String, vararg args: Pair<String, Any?>): String =
    if (com.guaardvark.mobile.i18n.LocalI18n.current.has(key)) tr(key, *args) else fallback

/** A full-screen panel over the screen: a close (or back) arrow, the title, actions on the right, the content below. */
@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
fun FullScreenPanel(
    title: String,
    onClose: () -> Unit,
    subtitle: String? = null,
    back: Boolean = false,
    actions: @Composable androidx.compose.foundation.layout.RowScope.() -> Unit = {},
    content: @Composable androidx.compose.foundation.layout.ColumnScope.() -> Unit,
) {
    androidx.compose.ui.window.Dialog(onDismissRequest = onClose, properties = androidx.compose.ui.window.DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.surface) {
            Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().imePadding()) {
                androidx.compose.material3.TopAppBar(
                    title = {
                        Column {
                            Text(title, maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
                            if (subtitle != null) Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
                        }
                    },
                    navigationIcon = {
                        androidx.compose.material3.IconButton(onClick = onClose) {
                            androidx.compose.material3.Icon(
                                if (back) androidx.compose.material.icons.Icons.AutoMirrored.Filled.ArrowBack else androidx.compose.material.icons.Icons.Default.Close,
                                tr("common.close"),
                            )
                        }
                    },
                    actions = actions,
                    windowInsets = androidx.compose.foundation.layout.WindowInsets(0),
                )
                content()
            }
        }
    }
}
