package com.guaardvark.mobile.ui.create

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyGridScope
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.CollectionsBookmark
import androidx.compose.material.icons.outlined.PhotoCamera
import androidx.compose.material.icons.outlined.PhotoLibrary
import androidx.compose.material.icons.outlined.ViewInAr
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import coil3.compose.AsyncImage
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.CreateFailure
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.ImageTo3dCapsDto
import com.guaardvark.mobile.net.Model3dDto
import com.guaardvark.mobile.notify.LongJobService
import com.guaardvark.mobile.ui.common.ConfirmActionDialog
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import com.guaardvark.mobile.ui.model3d.ModelViewer
import com.guaardvark.mobile.ui.model3d.ViewerActions
import kotlinx.coroutines.delay
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import kotlin.math.roundToInt

data class ImageTo3dActions(
    val camera: () -> Unit = {},
    val photos: () -> Unit = {},
    val library: () -> Unit = {},
    val closeLibrary: () -> Unit = {},
    val pick: (FileDto) -> Unit = {},
    val make: () -> Unit = {},
    val open: (Model3dDto) -> Unit = {},
    val delete: (Model3dDto) -> Unit = {},
    val install: () -> Unit = {},
    /** "Tell me when it's done"; null where there is no machine to follow. */
    val follow: (suspend (String) -> Boolean)? = null,
    val common: CommonActions = CommonActions(),
)

@Composable
fun ImageTo3dScreen(nav: CreateNav, vm: ImageTo3dViewModel = hiltViewModel()) {
    val common by vm.commonState.collectAsStateWithLifecycle()
    val state by vm.state.collectAsStateWithLifecycle()
    val launch by vm.launch.collectAsStateWithLifecycle()
    val context = LocalContext.current
    val (camera, photos) = rememberPhotoInputs { vm.pick(it) }
    val save = com.guaardvark.mobile.ui.library.rememberSaveWithPermission { _: Unit -> vm.save() }
    LaunchedEffect(launch) { launch?.let { context.startActivity(it); vm.consumeLaunch() } }
    WithMachineMedia(common, vm) {
        ImageTo3dContent(common, state, nav, ImageTo3dActions(
            camera = camera, photos = photos, library = { vm.openLibrary() }, closeLibrary = vm::closeLibrary, pick = { vm.pick(it) },
            make = { vm.make() }, open = { vm.open(it) }, delete = { vm.delete(it) }, install = { vm.install() },
            follow = common.machine?.let { m -> { _ -> vm.listedJob()?.let { LongJobService.follow(context, m, it); true } ?: false } },
            common = CommonActions(generate = { vm.make() }, startPlugin = { vm.startPlugin(it) }, installComfyui = { then -> vm.installComfyui(then = then) }, dismiss = vm::dismiss, refresh = { vm.pull() }),
        ))
        state.open?.let { ModelViewer(it.copy(offer = state.offer(it)), modelName(it.model), ViewerActions(close = vm::closeViewer, save = { save(Unit) }, share = { vm.share() }, retry = vm::retryOpen, addMoves = vm::addMoves)) }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ImageTo3dContent(common: CreateCommon, state: ImageTo3dState, nav: CreateNav, actions: ImageTo3dActions) {
    var confirmDelete by remember { mutableStateOf<Model3dDto?>(null) }
    Column(Modifier.fillMaxSize().padding(horizontal = 12.dp)) {
        RefreshBox(common.refreshing, actions.common.refresh, Modifier.weight(1f)) {
            LazyVerticalGrid(
                GridCells.Adaptive(150.dp), Modifier.fillMaxSize(),
                horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (state.demo) {
                    wide {
                        Column(Modifier.padding(vertical = 24.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text(stringResource(R.string.demo_web_title), style = MaterialTheme.typography.titleLarge)
                            Text(stringResource(R.string.demo_web_body), style = MaterialTheme.typography.bodyMedium)
                        }
                    }
                    return@LazyVerticalGrid
                }
                wide { PictureBox(state) }
                if (state.run == null) wide {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        SourceButton(Icons.Outlined.PhotoCamera, stringResource(R.string.create_camera), "model3dCamera", actions.camera)
                        SourceButton(Icons.Outlined.PhotoLibrary, stringResource(R.string.create_photos), "model3dPhotos", actions.photos)
                        SourceButton(Icons.Outlined.CollectionsBookmark, tr("imageTo3d.fromLibrary"), "model3dLibrary", actions.library)
                    }
                }
                state.run?.let { run -> wide { RunCard(run, state.caps, actions.follow) } }
                state.caps?.takeIf { !it.available }?.let { caps -> wide { NotReady(caps, state, common, nav, actions) } }
                common.failure?.let { f -> wide { FailureCard(f, common.startingPlugin, actions.common, nav, installing = common.installingComfyui) } }
                common.error?.let { e -> wide { if (e is GxError.Refused) RefusalNotice(e, nav.addKey) else Text(errorText(e), color = MaterialTheme.colorScheme.error) } }
                if (state.failed != null || state.lost || state.unknown) wide {
                    val ended = state.failed?.ifBlank { tr("imageTo3d.failed") } ?: stringResource(if (state.lost) R.string.model3d_lost else R.string.model3d_unknown)
                    Text(ended, Modifier.testTag("model3dFailed"), color = MaterialTheme.colorScheme.error)
                }
                common.notice?.let { wide { Text(it, style = MaterialTheme.typography.bodySmall) } }
                if (state.run == null) wide { Text(tr("imageTo3d.tip"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }

                if (state.modelsRead) {
                    wide { Text(tr("imageTo3d.myModels"), Modifier.padding(top = 8.dp), style = MaterialTheme.typography.titleMedium) }
                    if (state.models.isEmpty()) wide { Text(tr("imageTo3d.noModels"), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                    items(state.models, key = { it.stem }) { m -> ModelTile(m, { actions.open(m) }, { confirmDelete = m }) }
                }
                wide { Spacer(Modifier.size(4.dp)) }
            }
        }
        if (!state.demo) Button(
            onClick = actions.make, enabled = state.canMake && !common.submitting,
            modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp).testTag("model3dMake"),
        ) {
            if (common.submitting) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp) else Text(tr("imageTo3d.make"))
        }
    }
    confirmDelete?.let { m ->
        ConfirmActionDialog(
            title = modelName(m), description = tr("imageTo3d.deleteConfirm"), confirmLabel = tr("imageTo3d.delete"),
            onConfirm = { confirmDelete = null; actions.delete(m) }, onDismiss = { confirmDelete = null },
        )
    }
    state.library?.let { LibrarySheet(it, actions) }
}

private fun LazyGridScope.wide(content: @Composable () -> Unit) = item(span = { GridItemSpan(maxLineSpan) }) { content() }

@Composable
private fun SourceButton(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, tag: String, onClick: () -> Unit) =
    OutlinedButton(onClick, Modifier.testTag(tag)) { Icon(icon, null, Modifier.size(18.dp)); Spacer(Modifier.width(4.dp)); Text(label) }

/** The chosen picture, large; while a run goes on a band of light passes over it. */
@Composable
private fun PictureBox(state: ImageTo3dState) {
    val media = LocalMachineMedia.current
    val src = state.source
    val shape = RoundedCornerShape(16.dp)
    val glow = MaterialTheme.colorScheme.primary
    val at by if (state.run != null) rememberInfiniteTransition(label = "scan").animateFloat(
        -0.25f, 1.05f, infiniteRepeatable(tween(2_600, easing = LinearEasing), RepeatMode.Restart), label = "scan",
    ) else remember { mutableStateOf(-1f) }
    Box(
        Modifier.fillMaxWidth().padding(top = 8.dp).heightIn(min = 180.dp, max = 380.dp).clip(shape).background(MaterialTheme.colorScheme.surfaceContainerHigh)
            .drawWithContent {
                drawContent()
                if (at > -1f) {
                    val h = size.height * 0.25f
                    drawRect(Brush.verticalGradient(listOf(Color.Transparent, glow.copy(alpha = 0.45f)), startY = at * size.height, endY = at * size.height + h), Offset(0f, at * size.height), Size(size.width, h))
                }
            }.testTag("model3dPicture"),
        contentAlignment = Alignment.Center,
    ) {
        val loader = media.loader
        val model: Any? = when {
            src?.uri != null -> src.uri
            src?.storedAt != null -> media.model(src.storedAt)
            src?.documentId != null -> media.model("api/files/thumbnail?document_id=${src.documentId}&size=640")
            src?.cast != null -> media.model("/api/cast-library/subjects/${src.cast.subjectId}/samples/${src.cast.sampleId}/image")
            else -> null
        }
        if (model != null && loader != null) {
            AsyncImage(model, src?.name?.ifEmpty { null } ?: tr("imageTo3d.picture"), loader, Modifier.fillMaxWidth().heightIn(max = 380.dp), contentScale = ContentScale.Fit)
        } else {
            Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(24.dp)) {
                Icon(Icons.Outlined.ViewInAr, null, Modifier.size(56.dp), tint = MaterialTheme.colorScheme.primary)
                Text(tr("imageTo3d.intro"), textAlign = TextAlign.Center, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        state.sending?.let { LinearProgressIndicator(progress = { it }, modifier = Modifier.fillMaxWidth().align(Alignment.BottomCenter)) }
    }
}

@Composable
private fun RunCard(run: Run3d, caps: ImageTo3dCapsDto?, follow: (suspend (String) -> Boolean)?) {
    var now by remember { mutableLongStateOf(android.os.SystemClock.elapsedRealtime()) }
    LaunchedEffect(run.id) { while (true) { now = android.os.SystemClock.elapsedRealtime(); delay(500) } }
    Card(Modifier.fillMaxWidth().testTag("model3dRun")) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(
                if (run.waiting) tr("imageTo3d.queued") else tr("imageTo3d.running", "s" to ((now - run.startedAt) / 1000).coerceAtLeast(0)),
                style = MaterialTheme.typography.titleSmall,
            )
            LinearProgressIndicator(Modifier.fillMaxWidth())
            run.away?.let { Text(errorText(it), Modifier.testTag("model3dAway"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
            // Measured on one card: a slower machine that is past it is not told a time that has gone by.
            caps?.measured?.takeIf { it.seconds.size == 2 && it.card != null && now - run.startedAt < it.seconds[1] * 1000 }?.let {
                Text(
                    tr("imageTo3d.expected", "low" to tenths(it.seconds[0] / 60), "high" to tenths(it.seconds[1] / 60), "card" to it.card!!),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            follow?.let { TellMe(Tracked(run.id, ImageTo3dViewModel.JOB_TITLE), it) }
        }
    }
}

private fun tenths(v: Double): String = ((v * 10).roundToInt() / 10.0).toString().removeSuffix(".0")

/** What stands between this machine and a model, with the button that settles it. */
@Composable
private fun NotReady(caps: ImageTo3dCapsDto, state: ImageTo3dState, common: CreateCommon, nav: CreateNav, actions: ImageTo3dActions) {
    val pack = caps.install
    if (caps.installed || pack == null || pack.commercialBlocked) {
        val down = caps.installed && !caps.comfyuiUp && pack?.commercialBlocked != true
        // No ComfyUI on the machine: Start could only fail, so the card offers the install (or the reason alone).
        val missing = caps.comfyuiMissing?.takeIf { down }
        FailureCard(
            CreateFailure(caps.reason ?: tr("imageTo3d.failed"), startPlugin = if (down && missing == null) "comfyui" else null, installComfyui = missing?.installable == true),
            common.startingPlugin, actions.common.copy(generate = actions.common.refresh), nav, standing = true, installing = common.installingComfyui,
        )
        return
    }
    Card(Modifier.fillMaxWidth().testTag("model3dInstall")) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(listOfNotNull(pack.name, (pack.downloadGb?.takeIf { it > 0 } ?: pack.sizeGb)?.let { "$it GB" }).joinToString(" · "), style = MaterialTheme.typography.titleSmall)
            pack.description?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            caps.notices.forEach { n ->
                Text(
                    tr("models.imageModels.licenceNotice", "model" to n.model.orEmpty(), "licence" to n.name.orEmpty(), "attribution" to n.attribution.orEmpty(), "condition" to n.condition.orEmpty()),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            val d = state.install
            if (d != null) {
                val share = (d.progress / 100).toFloat().coerceIn(0f, 1f)
                if (share > 0f) LinearProgressIndicator(progress = { share }, modifier = Modifier.fillMaxWidth()) else LinearProgressIndicator(Modifier.fillMaxWidth())
                if (d.totalGb > 0) Text("%.1f / %.1f GB".format(d.downloadedGb, d.totalGb), style = MaterialTheme.typography.labelMedium)
            } else {
                Button(onClick = actions.install, modifier = Modifier.testTag("model3dInstallButton")) { Text(tr("imageTo3d.install")) }
            }
            state.installRefused?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
        }
    }
}

@Composable
private fun ModelTile(m: Model3dDto, onOpen: () -> Unit, onDelete: () -> Unit) {
    val media = LocalMachineMedia.current
    Card(Modifier.fillMaxWidth().testTag("model-${m.stem}")) {
        Column(Modifier.clickable(onClick = onOpen)) {
            Box(Modifier.fillMaxWidth().aspectRatio(1f), contentAlignment = Alignment.Center) {
                val loader = media.loader
                val still = m.still
                if (loader != null && still != null) AsyncImage(media.model(still), tr("imageTo3d.viewer"), loader, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
                else Icon(Icons.Outlined.ViewInAr, null, Modifier.size(48.dp))
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(modelName(m), Modifier.weight(1f).padding(start = 10.dp), maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.labelMedium)
                IconButton(onClick = onDelete, Modifier.testTag("modelDelete-${m.stem}")) { Icon(Icons.Outlined.Close, tr("imageTo3d.delete")) }
            }
        }
    }
}

/** A model is called by its Cast member, or by when it was made. */
@Composable
internal fun modelName(m: Model3dDto): String = m.cast?.name
    ?: remember(m.createdAt) { runCatching { LocalDateTime.parse(m.createdAt).format(DateTimeFormatter.ofLocalizedDateTime(FormatStyle.MEDIUM, FormatStyle.SHORT)) }.getOrNull() }
    ?: tr("imageTo3d.viewer")

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun LibrarySheet(l: Library3d, actions: ImageTo3dActions) {
    ModalBottomSheet(onDismissRequest = actions.closeLibrary) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp).testTag("model3dLibrarySheet")) {
            Text(tr("imageTo3d.fromLibrary"), style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(bottom = 8.dp))
            when {
                l.loading -> CircularProgressIndicator(Modifier.align(Alignment.CenterHorizontally).padding(24.dp))
                l.error != null -> {
                    Text(errorText(l.error), color = MaterialTheme.colorScheme.error)
                    TextButton(onClick = actions.library) { Text(tr("common.retry")) }
                }
                l.items.isEmpty() -> Text(stringResource(R.string.gallery_empty), Modifier.padding(bottom = 24.dp))
                else -> LibraryGrid(l.items, actions.pick)
            }
        }
    }
}

@Composable
internal fun LibraryGrid(items: List<FileDto>, pick: (FileDto) -> Unit) {
    val media = LocalMachineMedia.current
    LazyVerticalGrid(GridCells.Adaptive(100.dp), horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        items(items, key = { it.id.toString() }) { f ->
            Box(Modifier.aspectRatio(1f).clip(RoundedCornerShape(8.dp)).background(MaterialTheme.colorScheme.surfaceContainerHighest).clickable { pick(f) }.testTag("libraryPicture-${f.intId}")) {
                media.loader?.let { AsyncImage(media.model("api/files/thumbnail?document_id=${f.intId}"), f.title ?: f.filename, it, Modifier.fillMaxSize(), contentScale = ContentScale.Crop) }
            }
        }
    }
}
