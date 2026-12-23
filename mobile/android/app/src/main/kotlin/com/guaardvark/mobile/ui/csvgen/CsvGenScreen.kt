package com.guaardvark.mobile.ui.csvgen

import android.content.ActivityNotFoundException
import androidx.compose.animation.animateContentSize
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.AccessTime
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.ClearAll
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Download
import androidx.compose.material.icons.outlined.ErrorOutline
import androidx.compose.material.icons.outlined.LibraryBooks
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.outlined.Share
import androidx.compose.material.icons.outlined.WarningAmber
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.OutputDto
import com.guaardvark.mobile.net.OutputStatus
import com.guaardvark.mobile.net.RowRecordDto
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.library.Msg
import com.guaardvark.mobile.ui.library.formatSize
import com.guaardvark.mobile.ui.library.msgText
import com.guaardvark.mobile.ui.library.rememberSaveWithPermission
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import java.util.Locale

private val Success = Color(0xFF4CAF50)
private val Warning = Color(0xFFFF9800)

data class CsvGenActions(
    val refresh: () -> Unit = {},
    val open: (OutputDto) -> Unit = {},
    val close: () -> Unit = {},
    val retry: (OutputDto) -> Unit = {},
    val askDelete: (OutputDto) -> Unit = {},
    val cancelDelete: () -> Unit = {},
    val confirmDelete: () -> Unit = {},
    val askClearAll: () -> Unit = {},
    val cancelClearAll: () -> Unit = {},
    val confirmClearAll: () -> Unit = {},
    val saveCsv: (OutputDto) -> Unit = {},
    val saveXml: (OutputDto) -> Unit = {},
    val shareCsv: (OutputDto) -> Unit = {},
    val dismissNotice: () -> Unit = {},
    val addKey: () -> Unit = {},
)

@Composable
fun CsvGenScreen(onAddKey: (String) -> Unit, vm: CsvGenViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val effect by vm.effects.collectAsStateWithLifecycle()
    val context = LocalContext.current
    var noApp by remember { mutableStateOf(false) }
    val owner = LocalLifecycleOwner.current
    // The page reads the list when it opens; the phone also reads it on coming back to the screen.
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e -> if (e == Lifecycle.Event.ON_RESUME) vm.refresh() }
        owner.lifecycle.addObserver(obs)
        onDispose { owner.lifecycle.removeObserver(obs) }
    }
    LaunchedEffect(effect) {
        (effect as? CsvGenEffect.Launch)?.let {
            try { context.startActivity(it.intent) } catch (_: ActivityNotFoundException) { noApp = true }
            vm.consumeEffect()
        }
    }
    val saveCsv = rememberSaveWithPermission { o: OutputDto -> vm.save(o, xml = false) }
    val saveXml = rememberSaveWithPermission { o: OutputDto -> vm.save(o, xml = true) }
    CsvGenContent(
        state,
        CsvGenActions(
            refresh = { vm.refresh() }, open = { vm.open(it) }, close = vm::close, retry = { vm.retry(it) },
            askDelete = vm::askDelete, cancelDelete = vm::cancelDelete, confirmDelete = { vm.confirmDelete() },
            askClearAll = vm::askClearAll, cancelClearAll = vm::cancelClearAll, confirmClearAll = { vm.confirmClearAll() },
            saveCsv = saveCsv, saveXml = saveXml, shareCsv = { vm.shareCsv(it) }, dismissNotice = vm::dismissNotice,
            addKey = { state.machine?.let { onAddKey(it.id) } },
        ),
    )
    if (noApp) {
        AlertDialog(
            onDismissRequest = { noApp = false },
            confirmButton = { TextButton(onClick = { noApp = false }) { Text(tr("common.close")) } },
            text = { Text(stringResource(R.string.no_app_to_open)) },
        )
    }
}

/** A notice whose arguments may hold a failure, shown in the app's words for it. */
@Composable
private fun noticeText(m: Msg): String {
    val err = m.args.values.firstOrNull { it is GxError } as GxError?
    val errText = err?.let { errorText(it) }
    return msgText(if (errText == null) m else m.copy(args = m.args.mapValues { (_, v) -> if (v is GxError) errText else v }))
}

@Composable
private fun NoticeCard(m: Msg, onDismiss: () -> Unit) {
    Card(Modifier.fillMaxWidth().testTag("csvNotice")) {
        Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(
                noticeText(m), Modifier.weight(1f).padding(vertical = 10.dp),
                color = if (m.error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
            )
            TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) }
        }
    }
}

private fun parseTime(ts: String?): LocalDateTime? {
    if (ts.isNullOrBlank()) return null
    return runCatching { LocalDateTime.parse(ts) }.getOrNull()
        ?: runCatching { OffsetDateTime.parse(ts).toLocalDateTime() }.getOrNull()
}

private fun formatTime(ts: String?, style: FormatStyle): String =
    parseTime(ts)?.format(DateTimeFormatter.ofLocalizedDateTime(style).withLocale(Locale.getDefault())) ?: (ts?.takeIf { it.isNotBlank() } ?: "-")

/** The page's three counters, and what the list shows when one is tapped: all outputs, made today, made in the last seven days. */
internal enum class Period(val key: String) { TOTAL("library.stats.total"), TODAY("library.stats.today"), WEEK("library.stats.thisWeek") }

internal fun madeIn(outputs: List<OutputDto>, period: Period, now: LocalDateTime = LocalDateTime.now()): List<OutputDto> = when (period) {
    Period.TOTAL -> outputs
    Period.TODAY -> outputs.filter { parseTime(it.createdAt)?.toLocalDate() == now.toLocalDate() }
    Period.WEEK -> outputs.filter { parseTime(it.createdAt)?.isAfter(now.minusDays(7)) == true }
}

/** ContentLibraryPage.jsx for a phone: counters and Clear All, one card per output, its sheet; stateless. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CsvGenContent(state: CsvGenUiState, actions: CsvGenActions) {
    var period by rememberSaveable { mutableStateOf(Period.TOTAL) }
    val shown = remember(state.outputs, period) { madeIn(state.outputs, period) }
    PullToRefreshBox(state.loading && state.outputs.isNotEmpty(), actions.refresh, Modifier.fillMaxSize().testTag("csvgen")) {
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            item { Header(state, actions, period, onPeriod = { period = it }) }
            state.notice?.takeIf { state.open == null }?.let { n -> item { NoticeCard(n, actions.dismissNotice) } }
            state.error?.let { e ->
                item {
                    if (e is GxError.Refused) RefusalNotice(e, actions.addKey)
                    else Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                        Row(Modifier.fillMaxWidth().padding(start = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(errorText(e), Modifier.weight(1f).padding(vertical = 12.dp), color = MaterialTheme.colorScheme.onErrorContainer)
                            TextButton(onClick = actions.refresh) { Text(tr("common.retry")) }
                        }
                    }
                }
            }
            when {
                state.loading && state.outputs.isEmpty() -> item {
                    Row(Modifier.fillMaxWidth().padding(vertical = 40.dp), horizontalArrangement = Arrangement.Center, verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(Modifier.size(22.dp))
                        Text(tr("library.loading"), Modifier.padding(start = 10.dp))
                    }
                }
                state.outputs.isEmpty() && state.error == null -> item { Empty() }
                else -> items(shown, key = { it.filename }) { o ->
                    OutputCard(o, retrying = o.filename in state.retrying, onOpen = { actions.open(o) }, onRetry = { actions.retry(o) }, onDelete = { actions.askDelete(o) })
                }
            }
        }
    }
    state.open?.let { OutputSheet(it, state, actions) }
    state.confirmDelete?.let { o ->
        AlertDialog(
            onDismissRequest = actions.cancelDelete,
            text = { Text(tr("dialogs.output.deleteConfirm", "name" to o.jobId)) },
            confirmButton = {
                TextButton(onClick = actions.confirmDelete, modifier = Modifier.testTag("confirmDeleteOutput")) {
                    Text(tr("common.delete"), color = MaterialTheme.colorScheme.error)
                }
            },
            dismissButton = { TextButton(onClick = actions.cancelDelete) { Text(tr("common.cancel")) } },
        )
    }
    if (state.confirmClearAll) {
        AlertDialog(
            onDismissRequest = actions.cancelClearAll,
            title = { Text(tr("library.clearAll")) },
            text = { Text(tr("library.clearConfirm", "count" to state.outputs.size)) },
            confirmButton = {
                TextButton(onClick = actions.confirmClearAll, modifier = Modifier.testTag("confirmClearAll")) {
                    Text(tr("library.clearAll"), color = MaterialTheme.colorScheme.error)
                }
            },
            dismissButton = { TextButton(onClick = actions.cancelClearAll) { Text(tr("common.cancel")) } },
        )
    }
}

@Composable
private fun Header(state: CsvGenUiState, actions: CsvGenActions, period: Period, onPeriod: (Period) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(tr("library.pageTitle"), Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
            // It clears every output, so it is offered only while every output is listed.
            if (state.outputs.isNotEmpty() && period == Period.TOTAL) {
                TextButton(onClick = actions.askClearAll, enabled = !state.loading && !state.clearing, modifier = Modifier.testTag("clearAll")) {
                    Icon(Icons.Outlined.ClearAll, null, Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text(tr("library.clearAll"))
                }
            }
            IconButton(onClick = actions.refresh, enabled = !state.loading) { Icon(Icons.Outlined.Refresh, tr("library.refresh")) }
        }
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Period.entries.forEach { p ->
                val count = remember(state.outputs) { madeIn(state.outputs, p).size }
                FilterChip(
                    selected = p == period, onClick = { onPeriod(p) },
                    label = { Text(tr(p.key, "count" to count), fontWeight = FontWeight.Bold) },
                    modifier = Modifier.testTag("period-${p.name}"),
                )
            }
        }
        if (state.clearing) LinearProgressIndicator(Modifier.fillMaxWidth())
    }
}

@Composable
private fun Empty() {
    Column(Modifier.fillMaxWidth().padding(vertical = 48.dp, horizontal = 24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Icon(Icons.Outlined.LibraryBooks, null, Modifier.size(48.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.height(12.dp))
        Text(tr("library.empty.title"), style = MaterialTheme.typography.titleMedium, textAlign = TextAlign.Center)
        Spacer(Modifier.height(6.dp))
        Text(
            tr("library.empty.description"), style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

private data class StatusLook(val key: String, val color: Color, val icon: ImageVector)

@Composable
private fun look(status: OutputStatus, prefix: String): StatusLook = when (status) {
    OutputStatus.FAILED -> StatusLook("$prefix.failed", MaterialTheme.colorScheme.error, Icons.Outlined.ErrorOutline)
    OutputStatus.REPLACED -> StatusLook("$prefix.replaced", Warning, Icons.Outlined.WarningAmber)
    OutputStatus.COMPLETE -> StatusLook("$prefix.complete", Success, Icons.Outlined.CheckCircle)
}

@Composable
private fun StatusPill(text: String, color: Color, icon: ImageVector?) {
    Row(
        Modifier.background(color, RoundedCornerShape(50)).padding(horizontal = 10.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (icon != null) {
            Icon(icon, null, Modifier.size(14.dp), tint = Color.White)
            Spacer(Modifier.width(4.dp))
        }
        Text(text, color = Color.White, style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.Medium)
    }
}

@Composable
private fun SuccessBar(o: OutputDto) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        LinearProgressIndicator(
            progress = { (o.successRate / 100).toFloat().coerceIn(0f, 1f) },
            modifier = Modifier.weight(1f).height(6.dp),
            color = if (o.failedRows > 0) MaterialTheme.colorScheme.error else Success,
            trackColor = MaterialTheme.colorScheme.surfaceContainerHighest,
            drawStopIndicator = {},
        )
        Text("${o.successRate.toInt()}%", Modifier.padding(start = 8.dp), style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.Medium)
    }
}

/** OutputCard.jsx: job id, when, status, generated and replaced, success rate, size and rows; retry and delete. */
@Composable
private fun OutputCard(o: OutputDto, retrying: Boolean, onOpen: () -> Unit, onRetry: () -> Unit, onDelete: () -> Unit) {
    val st = look(o.status, "layoutCards.output.status")
    Card(Modifier.fillMaxWidth().clickable(onClick = onOpen).testTag("output-${o.filename}")) {
        Column(Modifier.padding(start = 14.dp, end = 4.dp, top = 6.dp, bottom = 14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    o.jobId, Modifier.weight(1f), fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold,
                    style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
                if (o.inactiveRows > 0) {
                    if (retrying) {
                        Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp) }
                    } else {
                        IconButton(onClick = onRetry, modifier = Modifier.testTag("retry-${o.filename}")) {
                            Icon(Icons.Outlined.Refresh, tr("layoutCards.output.retryFailedRows", "count" to o.inactiveRows))
                        }
                    }
                }
                IconButton(onClick = onDelete) { Icon(Icons.Outlined.Close, tr("layoutCards.output.deleteOutput")) }
            }
            Column(Modifier.padding(end = 10.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Outlined.AccessTime, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(
                        formatTime(o.exportTimestamp, FormatStyle.SHORT), Modifier.weight(1f).padding(start = 4.dp),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    StatusPill(tr(st.key), st.color, st.icon)
                }
                Row {
                    Count(o.activeRows, tr("layoutCards.output.generated"), Success, Modifier.weight(1f))
                    Count(o.replacedRows, tr("layoutCards.output.replaced"), Warning, Modifier.weight(1f))
                }
                Column {
                    Text(tr("layoutCards.output.successRate"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Spacer(Modifier.height(4.dp))
                    SuccessBar(o)
                }
                Row {
                    Text(formatSize(o.fileSize), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(tr("layoutCards.output.rows", "count" to o.totalRows), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        }
    }
}

@Composable
private fun Count(n: Int, label: String, color: Color, modifier: Modifier = Modifier, big: Boolean = false) {
    Column(modifier, horizontalAlignment = Alignment.CenterHorizontally) {
        Text(n.toString(), style = if (big) MaterialTheme.typography.headlineMedium else MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold, color = color)
        Text(label, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/** OutputModal.jsx as a sheet: summary, generation details, every row (tap one for its columns), and the actions. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun OutputSheet(o: OutputDto, state: CsvGenUiState, actions: CsvGenActions) {
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val st = look(o.status, "dialogs.output.status")
    val busy = state.action != null || o.filename in state.retrying
    var expanded by rememberSaveable(o.filename) { mutableStateOf<Int?>(null) }
    ModalBottomSheet(onDismissRequest = actions.close, sheetState = sheet) {
        LazyColumn(
            Modifier.fillMaxWidth().testTag("outputSheet"),
            contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            item {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        o.jobId, Modifier.weight(1f).semantics { heading() }, fontFamily = FontFamily.Monospace,
                        style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold,
                    )
                    StatusPill(tr(when (o.status) {
                        OutputStatus.FAILED -> "dialogs.output.statusFailed"
                        OutputStatus.REPLACED -> "dialogs.output.statusReplaced"
                        OutputStatus.COMPLETE -> "dialogs.output.statusComplete"
                    }), st.color, null)
                }
            }
            state.notice?.let { n -> item { NoticeCard(n, actions.dismissNotice) } }
            item { SheetActions(o, state, busy, actions) }
            item {
                SectionTitle(tr("dialogs.output.summary"))
                Row(Modifier.fillMaxWidth().padding(top = 8.dp)) {
                    Count(o.activeRows, tr("dialogs.output.generated"), Success, Modifier.weight(1f), big = true)
                    Count(o.replacedRows, tr("dialogs.output.replaced"), Warning, Modifier.weight(1f), big = true)
                }
                Spacer(Modifier.height(10.dp))
                Row(Modifier.fillMaxWidth()) {
                    Count(o.failedRows, tr("dialogs.output.failed"), MaterialTheme.colorScheme.error, Modifier.weight(1f), big = true)
                    Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally) {
                        Text("${o.successRate.toInt()}%", style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold, color = MaterialTheme.colorScheme.primary)
                        Text(tr("dialogs.output.successRate"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }
            item { HorizontalDivider() }
            item {
                SectionTitle(tr("dialogs.output.generationDetails"))
                Column(Modifier.padding(top = 6.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Detail(tr("dialogs.output.generated"), formatTime(o.exportTimestamp, FormatStyle.MEDIUM))
                    Detail(tr("dialogs.output.llmModel"), o.modelName?.takeIf { it.isNotBlank() } ?: tr("dialogs.output.unknown"), mono = true)
                    Detail(tr("dialogs.output.targetRows"), o.targetRowCount.toString())
                    Detail(tr("dialogs.output.fileSize"), formatSize(o.fileSize))
                    Detail(tr("dialogs.output.totalRows"), o.totalRows.toString())
                    o.client?.takeIf { it.isNotBlank() }?.let { Detail(tr("dialogs.output.client"), it) }
                    o.project?.takeIf { it.isNotBlank() }?.let { Detail(tr("dialogs.output.project"), it) }
                }
            }
            item { HorizontalDivider() }
            val rows = state.rows
            when {
                state.rowsLoading -> item { Box(Modifier.fillMaxWidth().padding(16.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator(Modifier.size(24.dp)) } }
                state.rowsError != null -> item {
                    val e = state.rowsError
                    if (e is GxError.Refused) RefusalNotice(e, actions.addKey)
                    else Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(errorText(e), Modifier.weight(1f), color = MaterialTheme.colorScheme.error)
                        TextButton(onClick = { actions.open(o) }) { Text(tr("common.retry")) }
                    }
                }
                rows != null -> {
                    item { SectionTitle(tr("dialogs.output.rowDetails", "count" to rows.size)) }
                    itemsIndexed(rows, key = { i, r -> "$i-${r.uniqueId}" }) { i, r ->
                        RowItem(i, r, expanded == i) { expanded = if (expanded == i) null else i }
                    }
                }
            }
        }
    }
}

@Composable
private fun SheetActions(o: OutputDto, state: CsvGenUiState, busy: Boolean, actions: CsvGenActions) {
    @Composable
    fun Btn(label: String, icon: ImageVector?, working: Boolean, tag: String, color: Color? = null, onClick: () -> Unit) {
        OutlinedButton(onClick = onClick, enabled = !busy, modifier = Modifier.testTag(tag)) {
            if (working) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
            else if (icon != null) Icon(icon, null, Modifier.size(18.dp), tint = color ?: MaterialTheme.colorScheme.primary)
            if (working || icon != null) Spacer(Modifier.width(6.dp))
            Text(label, color = color ?: MaterialTheme.colorScheme.primary)
        }
    }
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Btn(if (o.hasRetries) tr("dialogs.output.csvMerged") else "CSV", Icons.Outlined.Download, state.action == OutputAction.CSV, "saveCsv") { actions.saveCsv(o) }
        Btn(stringResource(R.string.share), Icons.Outlined.Share, state.action == OutputAction.SHARE_CSV, "shareCsv") { actions.shareCsv(o) }
        Btn("XML", Icons.Outlined.Download, state.action == OutputAction.XML, "saveXml") { actions.saveXml(o) }
        if (o.inactiveRows > 0) {
            Btn(tr("dialogs.output.retryFailedButton"), Icons.Outlined.Refresh, o.filename in state.retrying, "retryOutput", Warning) { actions.retry(o) }
        }
        Btn(tr("dialogs.output.deleteButton"), null, state.action == OutputAction.DELETE, "deleteOutput", MaterialTheme.colorScheme.error) { actions.askDelete(o) }
    }
}

@Composable
private fun SectionTitle(text: String) {
    Text(text, Modifier.semantics { heading() }, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold)
}

@Composable
private fun Detail(label: String, value: String, mono: Boolean = false) {
    Column {
        Text(label, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(value, style = MaterialTheme.typography.bodyLarge, fontWeight = FontWeight.Medium, fontFamily = if (mono) FontFamily.Monospace else null)
    }
}

/** One row as OutputModal lists it; open, it shows the row's columns as the CSV holds them. */
@Composable
private fun RowItem(index: Int, r: RowRecordDto, open: Boolean, onToggle: () -> Unit) {
    val failed = r.status == "failed"
    val replaced = !failed && r.replacementCount > 0
    val (icon, color) = when {
        failed -> Icons.Outlined.ErrorOutline to MaterialTheme.colorScheme.error
        replaced -> Icons.Outlined.WarningAmber to Warning
        else -> Icons.Outlined.CheckCircle to Success
    }
    val status = when {
        failed -> tr("dialogs.output.rowFailed")
        replaced -> tr("dialogs.output.rowReplaced", "count" to r.replacementCount.toInt())
        else -> tr("dialogs.output.rowOriginal")
    }
    Column(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(MaterialTheme.colorScheme.surfaceContainer).clickable(onClick = onToggle)
            .animateContentSize().padding(12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(icon, null, Modifier.size(20.dp), tint = color)
            Column(Modifier.weight(1f).padding(start = 10.dp)) {
                Text(
                    tr("dialogs.output.rowTitle", "number" to index + 1, "topic" to (r.originalTopic?.takeIf { it.isNotBlank() } ?: tr("dialogs.output.unknown"))),
                    style = MaterialTheme.typography.bodyMedium, maxLines = if (open) Int.MAX_VALUE else 2, overflow = TextOverflow.Ellipsis,
                )
                Text(
                    tr("dialogs.output.rowSummary", "status" to status, "count" to r.finalWordCount.toInt()),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        if (open) {
            r.columns.forEach { (k, v) ->
                Spacer(Modifier.height(8.dp))
                Text(k, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Text(v.ifBlank { "-" }, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}
