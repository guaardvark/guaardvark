package com.guaardvark.mobile.ui.directors

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import coil3.compose.AsyncImage
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.MusicVideoDto
import com.guaardvark.mobile.net.ProductionDto
import com.guaardvark.mobile.net.ShotDto
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.gallery.LocalMachineMedia
import com.guaardvark.mobile.ui.gallery.rememberMachineMedia

/** The web UI's strings carry <bold> markup for Trans; the phone shows them plain. */
fun plain(s: String) = s.replace(Regex("</?bold>"), "")

@Composable
private fun ActiveWhileShown(vm: DirectorViewModel) {
    val owner = LocalLifecycleOwner.current
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_RESUME) vm.setActive(true)
            if (e == Lifecycle.Event.ON_PAUSE) vm.setActive(false)
        }
        owner.lifecycle.addObserver(obs)
        if (owner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) vm.setActive(true)
        onDispose { owner.lifecycle.removeObserver(obs); vm.setActive(false) }
    }
}

@Composable
private fun MessageCard(m: DirectorMessage?, refusal: GxError.Refused?, onDismiss: () -> Unit, onAddKey: () -> Unit) {
    refusal?.let { RefusalNotice(it, onAddKey) }
    m ?: return
    val text = m.text ?: m.key?.let { tr(it, *m.args.toList().toTypedArray()) } ?: return
    Card(Modifier.fillMaxWidth().testTag("directorMessage")) {
        Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(text, Modifier.weight(1f), color = if (m.warning) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
            TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) }
        }
    }
}

@Composable
private fun RunRow(title: String, stage: String?, onClick: () -> Unit, tag: String) {
    Column(Modifier.fillMaxWidth().clickable(onClick = onClick).heightIn(min = 48.dp).padding(horizontal = 16.dp, vertical = 10.dp).testTag(tag)) {
        Text(title, style = MaterialTheme.typography.titleMedium)
        stage?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
    }
    HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
}

data class DirectorNav(val openWeb: (String) -> Unit = {}, val addKey: () -> Unit = {})

// ---------------------------------------------------------------------------------------------
// Film Crew

data class FilmCrewActions(
    val select: (Int?) -> Unit = {},
    val confirmCasting: () -> Unit = {},
    val approve: (Boolean) -> Unit = {},
    val dismissFlagged: () -> Unit = {},
    val regenerate: (Int, String?) -> Unit = { _, _ -> },
    val retry: () -> Unit = {},
    val clearMessage: () -> Unit = {},
)

@Composable
fun FilmCrewScreen(nav: DirectorNav, vm: FilmCrewViewModel = hiltViewModel()) {
    ActiveWhileShown(vm)
    val state by vm.state.collectAsStateWithLifecycle()
    BackHandler(state.selected != null) { vm.select(null) }
    val media = rememberMachineMedia(vm.machineId(), vm.clientNow())
    val pulling by vm.pulls.refreshing.collectAsStateWithLifecycle()
    androidx.compose.runtime.CompositionLocalProvider(LocalMachineMedia provides media) {
        RefreshBox(pulling, { vm.pull() }, Modifier.fillMaxSize()) {
            FilmCrewContent(state, FilmCrewActions(
                select = vm::select, confirmCasting = { vm.confirmCasting() }, approve = { vm.approve(it) }, dismissFlagged = vm::dismissFlagged,
                regenerate = { s, p -> vm.regenerate(s, p) }, retry = { vm.retry() }, clearMessage = vm::clearMessage,
            ), nav)
        }
    }
}

@Composable
fun FilmCrewContent(state: FilmCrewUiState, actions: FilmCrewActions, nav: DirectorNav) {
    val d = state.detail
    if (state.selected == null) {
        LazyColumn(Modifier.fillMaxSize().testTag("productions")) {
            item {
                Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(tr("filmCrew.page.productionsTab"), Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
                    TextButton(onClick = { nav.openWeb("/film-crew") }) { Text(tr("filmCrew.page.newProduction")) }
                }
            }
            state.listError?.let { e -> item { Text(tr("filmCrew.page.loadFailed") + ": " + errorText(e), Modifier.padding(12.dp), color = MaterialTheme.colorScheme.error) } }
            items(state.list, key = { it.id }) { p -> RunRow(p.name, if (p.waitingForGpu) tr("filmCrew.list.waitingForGpu") else filmStage(p.currentStage ?: p.status), { actions.select(p.id) }, "production-${p.id}") }
        }
        return
    }
    LazyColumn(Modifier.fillMaxSize().testTag("production"), contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item { MessageCard(state.message, state.refusal, actions.clearMessage, nav.addKey) }
        if (d == null) return@LazyColumn
        item {
            Text(d.name, style = MaterialTheme.typography.titleLarge, modifier = Modifier.semantics { heading() })
            Text(filmStage(d.currentStage), style = MaterialTheme.typography.bodySmall)
            d.gpuWaitReason?.let { Text(tr("filmCrew.detail.waitingForGpu", "reason" to it), style = MaterialTheme.typography.bodySmall, modifier = Modifier.testTag("gpuWait")) }
        }
        if (d.failed) item {
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(12.dp)) {
                    Text(tr("filmCrew.detail.failed"), style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.error)
                    Text(d.errorText ?: tr("filmCrew.detail.failedAtStage", "stage" to filmStage(d.currentStage)))
                    TextButton(onClick = actions.retry, enabled = !state.busy) { Text(if (state.busy) tr("filmCrew.detail.retrying") else tr("filmCrew.detail.retry")) }
                }
            }
        }
        if (!d.failed && d.currentStage == "screenwriting" && d.status == "screenwriting") item {
            Column {
                Text(tr("filmCrew.detail.screenwritingHint"), style = MaterialTheme.typography.bodySmall)
                TextButton(onClick = actions.retry, enabled = !state.busy) { Text(tr("filmCrew.detail.redispatch")) }
            }
        }
        if (d.currentStage == "casting") item { CastingGate(state, actions, nav) }
        d.finalVideo?.let { item { OutlinedButton(onClick = { nav.openWeb("/film-crew") }) { Text(tr("filmCrew.detail.finishedFilm")) } } }
        if (d.currentStage in setOf("storyboard_gen", "awaiting_approval", "rendering", "complete")) {
            item {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(tr("filmCrew.storyboard.title"), Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
                    if (d.currentStage == "awaiting_approval") {
                        Button(onClick = { actions.approve(false) }, enabled = !state.busy, modifier = Modifier.testTag("approveStoryboard")) {
                            Text(if (state.busy) tr("filmCrew.storyboard.approving") else tr("filmCrew.storyboard.approveAll"))
                        }
                    }
                }
            }
            items(d.shots, key = { it.id }) { s -> ShotCard(s, d, state.busy, actions) }
        }
        item { OutlinedButton(onClick = { nav.openWeb("/film-crew") }) { Text(stringResource(R.string.open_in_web_ui)) } }
    }
    state.confirmFlagged?.let { flagged ->
        AlertDialog(
            onDismissRequest = actions.dismissFlagged,
            title = { Text(tr("filmCrew.storyboard.renderAnywayTitle")) },
            text = {
                Column {
                    Text(tr("filmCrew.storyboard.flaggedCount", "count" to flagged.size))
                    flagged.forEach { sn -> Text(tr("filmCrew.storyboard.sceneShot", "scene" to sn.substringBefore('/'), "shot" to sn.substringAfter('/'))) }
                    Text(tr("filmCrew.storyboard.renderAnywayHint"), style = MaterialTheme.typography.bodySmall)
                }
            },
            confirmButton = { TextButton(onClick = { actions.approve(true) }, modifier = Modifier.testTag("renderAnyway")) { Text(tr("filmCrew.storyboard.renderAnyway")) } },
            dismissButton = { TextButton(onClick = actions.dismissFlagged) { Text(tr("filmCrew.storyboard.cancel")) } },
        )
    }
}

@Composable
private fun CastingGate(state: FilmCrewUiState, actions: FilmCrewActions, nav: DirectorNav) {
    val subjects = state.subjects
    Card(Modifier.fillMaxWidth().testTag("castingGate")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(tr("filmCrew.casting.title"), style = MaterialTheme.typography.titleMedium)
            if (subjects == null) return@Column
            if (subjects.isEmpty()) { Text(tr("filmCrew.casting.noSubjects"), style = MaterialTheme.typography.bodySmall); return@Column }
            subjects.forEach { s ->
                Text("${s.name} · ${s.kind ?: ""}" + (s.trainingStatus?.let { " · $it" } ?: ""), style = MaterialTheme.typography.bodyMedium)
            }
            val notReady = subjects.filterNot { it.ready }
            if (notReady.isNotEmpty()) {
                // Picking a LoRA, photos or training is done in the web UI's casting table.
                Text(tr("filmCrew.casting.pickAction", "names" to notReady.joinToString(", ") { it.name }), color = MaterialTheme.colorScheme.error)
                OutlinedButton(onClick = { nav.openWeb("/film-crew") }) { Text(stringResource(R.string.open_in_web_ui)) }
            }
            Button(onClick = actions.confirmCasting, enabled = !state.busy && notReady.isEmpty(), modifier = Modifier.testTag("confirmCasting")) {
                Text(if (state.busy) tr("filmCrew.casting.confirming") else tr("filmCrew.casting.confirm"))
            }
        }
    }
}

@Composable
private fun ShotCard(s: ShotDto, d: ProductionDto, busy: Boolean, actions: FilmCrewActions) {
    val media = LocalMachineMedia.current
    var regen by remember { mutableStateOf(false) }
    var prompt by remember { mutableStateOf("") }
    val label = tr("filmCrew.storyboard.sceneShot", "scene" to s.sceneNumber, "shot" to s.shotNumber)
    Card(Modifier.fillMaxWidth().testTag("shot-${s.id}")) {
        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            val loader = media.loader
            val image = s.storyboardImageUrl
            if (image != null && loader != null) {
                AsyncImage(
                    model = media.model(image), contentDescription = tr("filmCrew.storyboard.shotAlt", "scene" to s.sceneNumber, "shot" to s.shotNumber),
                    imageLoader = loader,
                    modifier = Modifier.fillMaxWidth().aspectRatio(16f / 9f), contentScale = ContentScale.Crop,
                )
            } else if (image == null) Text(tr("filmCrew.storyboard.noStoryboard"), style = MaterialTheme.typography.bodySmall)
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(label, Modifier.weight(1f), style = MaterialTheme.typography.labelLarge)
                if (s.approved) Text(if (s.approvedBy == "curator") tr("filmCrew.storyboard.preTicked") else tr("filmCrew.storyboard.approved"), color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.labelMedium)
            }
            s.description?.let { Text(it, style = MaterialTheme.typography.bodySmall, maxLines = 3) }
            val advice = s.curatorAdvice
            advice?.verdict?.let { v ->
                val r = advice.reason
                val line = if (v == "flag") (r?.let { tr("filmCrew.storyboard.curatorFlaggedWhy", "reason" to it) } ?: tr("filmCrew.storyboard.curatorFlagged"))
                else (r?.let { tr("filmCrew.storyboard.curatorApprovedWhy", "reason" to it) } ?: tr("filmCrew.storyboard.curatorApproved"))
                Text(line, style = MaterialTheme.typography.labelMedium, color = if (v == "flag") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary)
            }
            if (d.currentStage == "awaiting_approval") {
                TextButton(onClick = { regen = true }, enabled = !busy) { Text(tr("filmCrew.storyboard.regenerateShot")) }
            }
        }
    }
    if (regen) {
        AlertDialog(
            onDismissRequest = { regen = false },
            title = { Text(tr("filmCrew.storyboard.regenTitle", "scene" to s.sceneNumber, "shot" to s.shotNumber)) },
            text = {
                Column {
                    Text(tr("filmCrew.storyboard.regenHint"), style = MaterialTheme.typography.bodySmall)
                    OutlinedTextField(prompt, { prompt = it }, label = { Text(tr("filmCrew.storyboard.promptOverride")) }, minLines = 2)
                }
            },
            confirmButton = { TextButton(onClick = { regen = false; actions.regenerate(s.id, prompt) }) { Text(tr("filmCrew.storyboard.regenerate")) } },
            dismissButton = { TextButton(onClick = { regen = false }) { Text(tr("filmCrew.storyboard.cancel")) } },
        )
    }
}


/** A production's stage in the web UI's words (StageProgress.jsx); an unknown word reads with spaces. */
@Composable
internal fun filmStage(stage: String?): String = when (stage) {
    null, "" -> ""
    "screenwriting", "casting", "cinematography", "rendering", "complete", "failed" -> tr("filmCrew.stages.$stage")
    "storyboard_gen", "storyboard" -> tr("filmCrew.stages.storyboard")
    "awaiting_approval" -> tr("filmCrew.stages.approval")
    else -> stage.replace('_', ' ').replaceFirstChar { it.titlecase() }
}
