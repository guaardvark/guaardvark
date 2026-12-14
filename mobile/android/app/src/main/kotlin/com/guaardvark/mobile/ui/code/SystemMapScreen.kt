package com.guaardvark.mobile.ui.code

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectTransformGestures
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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.ChatBubbleOutline
import androidx.compose.material.icons.filled.Checklist
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.ManageSearch
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.RestartAlt
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.VisibilityOff
import androidx.compose.material3.AssistChip
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameMillis
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PointMode
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.withTransform
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.FindingDto
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.SearchField
import kotlin.math.max
import kotlin.math.min

@Composable
fun SystemMapScreen(nav: CodeNav, vm: SystemMapViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pull.refreshing.collectAsStateWithLifecycle()
    val pulses by vm.pulses.collectAsStateWithLifecycle()
    LiveWhileShown(vm::setActive)
    val map = state.map
    val i18n = com.guaardvark.mobile.i18n.LocalI18n.current
    val locale = androidx.compose.ui.platform.LocalConfiguration.current.locales[0]

    RefreshBox(refreshing, { vm.refresh() }, Modifier.fillMaxSize()) {
        LazyColumn(
            Modifier.fillMaxSize().testTag("systemMap"),
            contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            item { HeaderRow(state, vm) }
            state.notice?.let { n -> item { NoticeCard(n, vm::clearNotice) } }
            state.refusal?.let { r -> item { RefusalNotice(r, nav.addKey) } }
            state.error?.let { e ->
                item { NoticeCard(CodeNotice(text = if (e == SystemMapViewModel.SNAPSHOT_FAILED) null else e, key = if (e == SystemMapViewModel.SNAPSHOT_FAILED) "systemMap.errors.snapshotFailed" else null, level = CodeNotice.Level.ERROR)) { vm.refresh() } }
            }
            item { MapCard(state, pulses, vm) }
            if (state.search.isNotBlank() && map != null) {
                item {
                    CodeSection(tr("systemMap.searchPlaceholder").substringBefore(" (")) {
                        state.matches.forEach { id ->
                            Text(
                                id, Modifier.fillMaxWidth().clickable { vm.select(id, fly = true) }.padding(vertical = 8.dp),
                                fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                }
            }
            state.selected?.let { id -> if (map != null) item { ModuleCard(id, map, state, vm) } }
            item {
                FindingsCard(
                    state, onSelect = vm::locate, onDispatch = vm::dispatch, onDismiss = vm::dismiss,
                    onSevFilter = vm::setSevFilter,
                    onPlanFix = { f ->
                        // The page opens its chat in plan mode with this prompt; the phone opens a new chat in plan mode with it in the composer.
                        val prompt = i18n.t("systemMap.findings.planFixPrompt", locale, mapOf("summary" to f.summary.orEmpty(), "kind" to f.kind.orEmpty(), "files" to f.paths.joinToString(", ")))
                        nav.openChat(prompt, true)
                    },
                )
            }
            item { ActivityCard(state.activity) }
        }
    }
}

@Composable
private fun HeaderRow(state: SystemMapUiState, vm: SystemMapViewModel) {
    val map = state.map
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        if (map != null) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Pill(tr("systemMap.title") + ": " + tr("systemMap.stats", "modules" to map.ids.size, "edges" to map.edgeCount), Tone.NEUTRAL, outlined = true)
                val sev = map.severity
                val counts = listOfNotNull(
                    (sev["high"] ?: 0).takeIf { it > 0 }?.let { tr("systemMap.severity.critical", "count" to it) },
                    (sev["medium"] ?: 0).takeIf { it > 0 }?.let { tr("systemMap.severity.medium", "count" to it) },
                    tr("systemMap.severity.hygiene", "count" to (sev["low"] ?: 0)),
                )
                Pill(
                    tr("systemMap.panel.findings") + ": " + counts.joinToString(" · "),
                    if ((sev["high"] ?: 0) > 0) Tone.ERROR else if ((sev["medium"] ?: 0) > 0) Tone.WARNING else Tone.SUCCESS,
                )
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = vm::resetView, enabled = map != null) { Icon(Icons.Default.RestartAlt, tr("systemMap.resetView")) }
            val ci = state.codeIndex
            IconButton(onClick = { vm.buildCodeIndex() }, enabled = ci?.installed == true && !ci.running, modifier = Modifier.testTag("codeIndex")) {
                if (ci?.running == true) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                else Icon(Icons.Default.ManageSearch, if (ci?.indexed == true) tr("systemMap.codeIndex.rebuild") else tr("systemMap.codeIndex.build"))
            }
            IconButton(onClick = { vm.rebuild() }, enabled = !state.loading && !state.rebuilding, modifier = Modifier.testTag("rebuildMap")) {
                if (state.loading || state.rebuilding) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                else Icon(Icons.Default.Refresh, tr("systemMap.refresh.button"))
            }
            Spacer(Modifier.weight(1f))
        }
        // The page's tooltips, as lines: a phone has no hover.
        val cache = map?.cache
        Text(
            when {
                state.rebuilding -> tr("systemMap.refresh.building")
                cache?.stale == true -> tr("systemMap.refresh.stale")
                cache?.hit == true -> tr("systemMap.refresh.cached", "seconds" to (cache.ageSeconds?.toInt() ?: 0))
                map != null -> tr("systemMap.refresh.computed", "seconds" to (cache?.computedInSeconds?.toString() ?: "?"))
                else -> ""
            },
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        val ci = state.codeIndex
        Text(
            when {
                state.codeIndexError != null -> tr("systemMap.codeIndex.failed", "reason" to state.codeIndexError)
                ci?.running == true -> tr("systemMap.codeIndex.building")
                ci?.indexed == true -> tr("systemMap.codeIndex.ready")
                ci?.installed == true -> tr("systemMap.codeIndex.missing")
                ci != null -> tr("systemMap.codeIndex.notInstalled")
                else -> ""
            },
            style = MaterialTheme.typography.bodySmall,
            color = if (state.codeIndexError != null) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

private fun layerColor(hue: Float, alpha: Float = 1f) = Color.hsv(hue, 0.55f, 0.92f, alpha)
private val OTHER_COLOR = Color(0xFF8A94A6)
private val GHOST_COLOR = Color(0xFFFFB74D)
private val TOOL_COLOR = Color(0xFFB39DDB)

@Composable
private fun MapCard(state: SystemMapUiState, pulses: Map<String, Long>, vm: SystemMapViewModel) {
    val map = state.map
    Column(
        Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.surfaceContainerLow, RoundedCornerShape(12.dp)).padding(10.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            MapModel.LAYERS.forEach { l ->
                FilterChip(
                    l.prefix in state.layers, { vm.toggleLayer(l.prefix) },
                    label = { Text(tr("systemMap.legend.${l.key}")) },
                    leadingIcon = { Box(Modifier.size(8.dp).background(layerColor(l.hue), RoundedCornerShape(50))) },
                )
            }
            if (state.layers.isNotEmpty()) AssistChip(onClick = vm::clearLayers, label = { Text(tr("systemMap.legend.clear")) })
            if (map != null) {
                FilterChip(
                    state.showGhosts, vm::toggleGhosts,
                    label = { Text(if (map.ghostEndpoints > 0) tr("systemMap.overlays.ghostEndpointsCount", "count" to map.ghostEndpoints) else tr("systemMap.overlays.ghostEndpoints")) },
                    leadingIcon = { Box(Modifier.size(8.dp).background(GHOST_COLOR, RoundedCornerShape(50))) },
                )
                FilterChip(
                    state.showTools, vm::toggleTools,
                    label = { Text(if (map.toolCount > 0) tr("systemMap.overlays.toolGraphCount", "count" to map.toolCount) else tr("systemMap.overlays.toolGraph")) },
                    leadingIcon = { Box(Modifier.size(8.dp).background(TOOL_COLOR, RoundedCornerShape(50))) },
                )
            }
        }
        SearchField(state.search, vm::setSearch, tr("systemMap.searchPlaceholder").substringBefore(" ("))
        Box(Modifier.fillMaxWidth().height(380.dp).background(Color(0xFF0B1020), RoundedCornerShape(10.dp))) {
            if (map != null) {
                Constellation(map, state, pulses, onTap = { vm.select(it) })
            } else if (state.loading || state.computing) {
                Column(Modifier.align(Alignment.Center), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    CircularProgressIndicator(color = Color.White.copy(alpha = 0.7f))
                    Text(if (state.computing) tr("systemMap.computing") else tr("systemMap.loading"), color = Color.White.copy(alpha = 0.7f))
                }
            }
        }
    }
}

/**
 * The map drawn for a phone: modules as points clustered by section, import edges as faint lines,
 * pinch to zoom, drag to pan, tap a module to select it. The spotlighted sections, the search, the
 * overlays and the selection light up as on the web page's canvas; a module a tool call touched pulses.
 */
@Composable
private fun Constellation(map: MapModel, state: SystemMapUiState, pulses: Map<String, Long>, onTap: (String?) -> Unit) {
    var size by remember { mutableStateOf(IntSize.Zero) }
    var scale by remember(map) { mutableFloatStateOf(0f) }
    var offset by remember(map) { mutableStateOf(Offset.Zero) }
    val bounds = remember(map) {
        var minX = Float.MAX_VALUE; var minY = Float.MAX_VALUE; var maxX = -Float.MAX_VALUE; var maxY = -Float.MAX_VALUE
        for (i in map.ids.indices) {
            val x = map.positions[2 * i]; val y = map.positions[2 * i + 1]
            minX = min(minX, x); minY = min(minY, y); maxX = max(maxX, x); maxY = max(maxY, y)
        }
        floatArrayOf(minX, minY, maxX, maxY)
    }
    fun fit() {
        if (size.width == 0) return
        val w = (bounds[2] - bounds[0]).coerceAtLeast(1f); val h = (bounds[3] - bounds[1]).coerceAtLeast(1f)
        scale = min(size.width / w, size.height / h) * 0.92f
        offset = Offset(size.width / 2f - (bounds[0] + w / 2) * scale, size.height / 2f - (bounds[1] + h / 2) * scale)
    }
    LaunchedEffect(size, map) { if (scale == 0f) fit() }
    LaunchedEffect(state.resetTick) { if (state.resetTick > 0) fit() }
    LaunchedEffect(state.flyTick) {
        val i = state.selected?.let { map.index[it] } ?: return@LaunchedEffect
        if (state.flyTick == 0 || size.width == 0) return@LaunchedEffect
        val target = max(scale, min(size.width, size.height) / 160f)
        scale = target
        offset = Offset(size.width / 2f - map.positions[2 * i] * target, size.height / 2f - map.positions[2 * i + 1] * target)
    }
    // A clock for the pulses while any is fresh.
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    val freshest = pulses.values.maxOrNull() ?: 0L
    LaunchedEffect(freshest) {
        while (System.currentTimeMillis() - freshest < PULSE_MS) withFrameMillis { now = System.currentTimeMillis() }
        now = System.currentTimeMillis()
    }

    val edgePath = remember(map) {
        Path().apply { map.edges.forEach { (a, b) -> moveTo(map.positions[2 * a], map.positions[2 * a + 1]); lineTo(map.positions[2 * b], map.positions[2 * b + 1]) } }
    }
    val q = state.search.trim().lowercase()
    val searchHits = remember(map, q) { if (q.isEmpty()) emptySet() else map.ids.indices.filter { map.ids[it].lowercase().contains(q) }.toSet() }
    val ghostSet = remember(map) {
        map.findings.filter { it.kind == "ghost-endpoint" && !it.dismissed }.flatMap { f -> f.paths.mapNotNull { map.moduleForPath(it) } }.mapNotNull { map.index[it] }.toSet()
    }
    val toolSet = map.toolModules
    val byLayer = remember(map) { map.ids.indices.groupBy { map.layerOf[it] } }
    val selectedIdx = state.selected?.let { map.index[it] }

    Canvas(
        Modifier.fillMaxSize().clipToBounds().onSizeChanged { size = it }.testTag("mapCanvas")
            .pointerInput(map) {
                detectTransformGestures { centroid, pan, zoom, _ ->
                    val s = (scale * zoom).coerceIn(0.05f, 40f)
                    val k = s / scale
                    offset = Offset(centroid.x - (centroid.x - offset.x) * k, centroid.y - (centroid.y - offset.y) * k) + pan
                    scale = s
                }
            }
            .pointerInput(map) {
                detectTapGestures { p ->
                    val wx = (p.x - offset.x) / scale; val wy = (p.y - offset.y) / scale
                    val reach = 22.dp.toPx() / scale
                    var best = -1; var bestD = reach * reach
                    for (i in map.ids.indices) {
                        val dx = map.positions[2 * i] - wx; val dy = map.positions[2 * i + 1] - wy
                        val d = dx * dx + dy * dy
                        if (d < bestD) { bestD = d; best = i }
                    }
                    onTap(if (best >= 0) map.ids[best] else null)
                }
            },
    ) {
        if (scale == 0f) return@Canvas
        val spotlight = state.layers.isNotEmpty() || searchHits.isNotEmpty()
        withTransform({ translate(offset.x, offset.y); scale(scale, scale, Offset.Zero) }) {
            drawPath(edgePath, Color(0xFF5C7BD9).copy(alpha = if (spotlight) 0.04f else 0.09f), style = Stroke(width = 0.6f / scale))
            val dot = 2.6.dp.toPx() / scale
            byLayer.forEach { (layer, members) ->
                val base = if (layer >= 0) layerColor(MapModel.LAYERS[layer].hue) else OTHER_COLOR
                val lit = layer >= 0 && MapModel.LAYERS[layer].prefix in state.layers
                val alpha = when { !spotlight -> 0.85f; lit -> 1f; else -> 0.18f }
                drawPoints(
                    members.map { Offset(map.positions[2 * it], map.positions[2 * it + 1]) },
                    PointMode.Points, base.copy(alpha = alpha), strokeWidth = dot, cap = StrokeCap.Round,
                )
            }
            // Hubs a little larger, as the web canvas sizes by importers.
            map.ids.indices.filter { map.weight[it] >= 12 }.forEach { i ->
                val layer = map.layerOf[i]
                val c = if (layer >= 0) layerColor(MapModel.LAYERS[layer].hue) else OTHER_COLOR
                drawCircle(c.copy(alpha = 0.55f), radius = (2.2f + kotlin.math.sqrt(map.weight[i]) * 0.6f).dp.toPx() / scale, center = Offset(map.positions[2 * i], map.positions[2 * i + 1]))
            }
            if (state.showGhosts) ghostSet.forEach { i -> drawCircle(GHOST_COLOR, 4.dp.toPx() / scale, Offset(map.positions[2 * i], map.positions[2 * i + 1]), style = Stroke(1.5.dp.toPx() / scale)) }
            if (state.showTools) toolSet.forEach { i -> drawCircle(TOOL_COLOR, 4.dp.toPx() / scale, Offset(map.positions[2 * i], map.positions[2 * i + 1]), style = Stroke(1.5.dp.toPx() / scale)) }
            searchHits.forEach { i -> drawCircle(Color.White, 3.5.dp.toPx() / scale, Offset(map.positions[2 * i], map.positions[2 * i + 1])) }
            pulses.forEach { (id, at) ->
                val i = map.index[id] ?: return@forEach
                val t = (now - at).toFloat() / PULSE_MS
                if (t in 0f..1f) drawCircle(Color(0xFF7FDBFF).copy(alpha = 1f - t), (4f + 18f * t).dp.toPx() / scale, Offset(map.positions[2 * i], map.positions[2 * i + 1]), style = Stroke(2.dp.toPx() / scale))
            }
            selectedIdx?.let { i ->
                val p = Offset(map.positions[2 * i], map.positions[2 * i + 1])
                map.imports[map.ids[i]].orEmpty().mapNotNull { map.index[it] }.forEach { j -> drawLine(Color(0xFF7FDBFF).copy(alpha = 0.7f), p, Offset(map.positions[2 * j], map.positions[2 * j + 1]), strokeWidth = 1.dp.toPx() / scale) }
                map.importedBy[map.ids[i]].orEmpty().mapNotNull { map.index[it] }.forEach { j -> drawLine(Color(0xFFFFD54F).copy(alpha = 0.6f), p, Offset(map.positions[2 * j], map.positions[2 * j + 1]), strokeWidth = 1.dp.toPx() / scale) }
                drawCircle(Color.White, 6.dp.toPx() / scale, p, style = Stroke(2.dp.toPx() / scale))
            }
        }
    }
}

private const val PULSE_MS = 1_500L

@Composable
private fun ModuleCard(id: String, map: MapModel, state: SystemMapUiState, vm: SystemMapViewModel) {
    val meta = map.meta[id]
    val findings = map.findingsByModule[id].orEmpty()
    CodeSection(tr("systemMap.detail.selected"), trailing = { IconButton(onClick = { vm.select(null) }) { Icon(Icons.Default.Close, tr("common.close")) } }) {
        Text(id, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodyMedium)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Pill(map.sectionOf(id), outlined = true)
            Pill(meta?.lifecycle ?: "active", outlined = true)
            meta?.importers?.let { Pill(tr("systemMap.detail.importers", "count" to it), outlined = true) }
        }
        AssistChip(
            onClick = { vm.ask(id) },
            label = { Text(tr("systemMap.detail.ask")) },
            leadingIcon = { Icon(Icons.Outlined.ChatBubbleOutline, null, Modifier.size(16.dp)) },
            modifier = Modifier.testTag("askModule"),
        )
        if (state.answerLoading) LinearProgressIndicator(Modifier.fillMaxWidth())
        state.answer?.let { MonoBlock(it, maxHeight = 320.dp) }
        if (findings.isNotEmpty()) {
            Text(tr("systemMap.detail.findings", "count" to findings.size), style = MaterialTheme.typography.labelMedium)
            findings.take(8).forEach { f ->
                Text("${f.severity} · ${f.kind}", style = MaterialTheme.typography.labelSmall, color = severityColor(f.severity))
                Text(f.summary.orEmpty(), style = MaterialTheme.typography.bodySmall)
            }
            if (findings.size > 8) Text(tr("systemMap.detail.moreFindings", "count" to findings.size - 8), style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable
private fun severityColor(s: String?) = when (s) {
    "high" -> MaterialTheme.colorScheme.error
    "medium" -> MaterialTheme.colorScheme.tertiary
    else -> MaterialTheme.colorScheme.onSurfaceVariant
}

@Composable
private fun FindingsCard(state: SystemMapUiState, onSevFilter: (String) -> Unit, onSelect: (FindingDto) -> Unit, onDispatch: (FindingDto) -> Unit, onDismiss: (FindingDto) -> Unit, onPlanFix: (FindingDto) -> Unit) {
    CodeSection(tr("systemMap.panel.findings"), help = tr("systemMap.findings.intro")) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            listOf("high,medium" to "actionable", "high" to "critical", "high,medium,low" to "all").forEach { (k, label) ->
                FilterChip(state.sevFilter == k, { onSevFilter(k) }, label = { Text(tr("systemMap.findings.$label")) })
            }
        }
        if (state.findings.isEmpty()) EmptyLine(tr("systemMap.findings.empty"))
        state.findings.forEach { f ->
            Column(Modifier.fillMaxWidth().clickable { onSelect(f) }.padding(vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text("${f.severity} · ${f.kind}", style = MaterialTheme.typography.labelSmall, color = severityColor(f.severity))
                Text(f.summary.orEmpty(), style = MaterialTheme.typography.bodyMedium)
                f.paths.take(2).forEach { Text(it, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis) }
                Row {
                    IconButton(onClick = { onPlanFix(f) }, enabled = state.dispatchingId != f.id) { Icon(Icons.Default.Checklist, tr("systemMap.findings.planFix")) }
                    if (f.dispatchable) {
                        IconButton(onClick = { onDispatch(f) }, enabled = state.dispatchingId != f.id) {
                            if (state.dispatchingId == f.id) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                            else Icon(Icons.AutoMirrored.Filled.Send, tr("systemMap.findings.dispatch"))
                        }
                    }
                    IconButton(onClick = { onDismiss(f) }) { Icon(Icons.Default.VisibilityOff, tr("systemMap.findings.dismiss")) }
                }
                HorizontalDivider()
            }
        }
    }
}

@Composable
private fun ActivityCard(activity: List<MapActivity>) {
    CodeSection(tr("systemMap.activity.title"), help = tr("systemMap.activity.intro")) {
        if (activity.isEmpty()) EmptyLine(tr("systemMap.activity.empty"))
        var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
        LaunchedEffect(activity.size) { while (true) { now = System.currentTimeMillis(); kotlinx.coroutines.delay(1000) } }
        activity.forEach { a ->
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Pill(a.kind, if (a.kind == "result") Tone.SUCCESS else Tone.INFO)
                Column(Modifier.weight(1f)) {
                    Text(a.tool, style = MaterialTheme.typography.bodyMedium)
                    a.module?.let { Text(it, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis) }
                }
                val s = (now - a.at) / 1000
                Text(
                    when {
                        s < 2 -> tr("systemMap.activity.now")
                        s < 60 -> tr("systemMap.activity.seconds", "count" to s)
                        s < 3600 -> tr("systemMap.activity.minutes", "count" to s / 60)
                        else -> tr("systemMap.activity.hours", "count" to s / 3600)
                    },
                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}
