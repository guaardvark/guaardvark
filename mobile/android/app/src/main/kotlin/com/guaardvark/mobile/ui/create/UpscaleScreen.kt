package com.guaardvark.mobile.ui.create

import com.guaardvark.mobile.i18n.tr
import android.content.Context
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.PhotoCamera
import androidx.compose.material.icons.outlined.PhotoLibrary
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.HandOff
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.describe
import com.guaardvark.mobile.data.saveToPhone
import com.guaardvark.mobile.net.CreateSurface
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.UPSCALE_VIDEO_EXTENSIONS
import com.guaardvark.mobile.net.downloadPath
import com.guaardvark.mobile.net.upscale
import com.guaardvark.mobile.net.upscaleModelNames
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import javax.inject.Inject

/** What to upscale: a Media item on the machine, or a photo or video from this phone. */
data class UpscaleSource(val name: String, val documentId: Int? = null, val uri: Uri? = null) {
    val video: Boolean get() = name.substringAfterLast('.', "").lowercase() in UPSCALE_VIDEO_EXTENSIONS
}

data class UpscaleState(
    val source: UpscaleSource? = null,
    /** Installed models (UpscalingPage offers only those); empty until the service answers. */
    val models: List<String> = emptyList(),
    val modelsLoaded: Boolean = false,
    val model: String? = null,
    val progress: Float? = null,
    /** The finished still: /api/upscaling/output/image/<name>. */
    val resultUrl: String? = null,
    val resultName: String? = null,
    val queued: Boolean = false,
    val saved: Boolean = false,
)

/** UpscalingPage's single image (answered with the file) and video upload (a queued job). */
@HiltViewModel
class UpscaleViewModel @Inject constructor(
    @ApplicationContext private val context: Context,
    store: MachineStore,
    connections: Connections,
    saved: SavedStateHandle,
    queue: com.guaardvark.mobile.data.GenerationQueue,
) : CreateViewModelBase(store, connections, CreateSurface.UPSCALE, queue) {
    private val _state = MutableStateFlow(UpscaleState())
    val state: StateFlow<UpscaleState> = _state.asStateFlow()

    init {
        saved.get<String>("doc")?.toIntOrNull()?.let { id ->
            _state.update { it.copy(source = UpscaleSource(saved.get<String>("name") ?: "file", documentId = id)) }
        }
    }

    override suspend fun loadOptions() {
        guarded { c ->
            val names = upscaleModelNames(c.on(c.create, "/api/upscaling/models") { upscaleModels() }.data)
            _state.update { it.copy(models = names, modelsLoaded = true, model = it.model ?: names.firstOrNull()) }
        }
    }

    fun pick(uri: Uri) {
        val f = runCatching { describe(context, uri) }.getOrNull() ?: return
        _state.update { UpscaleState(source = UpscaleSource(f.name, uri = uri), models = it.models, modelsLoaded = it.modelsLoaded, model = it.model) }
    }

    fun setModel(m: String?) = _state.update { it.copy(model = m) }

    fun run() = viewModelScope.launch {
        val src = _state.value.source ?: return@launch
        if (common.value.submitting) return@launch
        common.update { it.copy(submitting = true, failure = null, error = null, notice = null) }
        _state.update { it.copy(progress = 0f, resultUrl = null, queued = false, saved = false) }
        val progress = com.guaardvark.mobile.net.TransferProgress { d, t -> if (t != null && t > 0) _state.update { it.copy(progress = d.toFloat() / t) } }
        val answer = guarded { c -> asGxError {
            // A machine file comes down to the phone and goes back up, as the web page uploads what it upscales.
            val uri = src.uri ?: HandOff.fetch(context, c, downloadPath(src.documentId!!), src.name, null)
            val len = runCatching { describe(context, uri).size }.getOrNull()
            c.upscale(src.name, null, len, _state.value.model, progress) { context.contentResolver.openInputStream(uri) ?: error("cannot read ${src.name}") }
        } }
        common.update { it.copy(submitting = false) }
        _state.update { s ->
            if (answer == null) s.copy(progress = null)
            else s.copy(
                progress = null,
                resultUrl = (answer["url"] as? JsonPrimitive)?.contentOrNull,
                resultName = (answer["output_file"] as? JsonPrimitive)?.contentOrNull,
                queued = src.video,
            )
        }
    }

    fun saveResult() = viewModelScope.launch {
        val s = _state.value
        val url = s.resultUrl ?: return@launch
        guarded { c -> asGxError { saveToPhone(context, c, url, s.resultName ?: "upscaled.png", "image", null) } } ?: return@launch
        _state.update { it.copy(saved = true) }
    }
}

/** A full phone, a refused folder or an unreadable file, as the error the screen already shows. */
internal suspend fun <T> asGxError(block: suspend () -> T): T = try {
    block()
} catch (e: CancellationException) {
    throw e
} catch (e: Exception) {
    throw GxError.from(e)
}

@Composable
fun UpscaleScreen(nav: CreateNav, vm: UpscaleViewModel = hiltViewModel()) {
    val common by vm.commonState.collectAsStateWithLifecycle()
    val state by vm.state.collectAsStateWithLifecycle()
    val (camera, _) = rememberPhotoInputs { vm.pick(it) }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { it?.let(vm::pick) }
    val save = com.guaardvark.mobile.ui.library.rememberSaveWithPermission { _: Unit -> vm.saveResult() }
    UpscaleContent(common, state, nav, UpscaleActions(
        photos = { pick.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo)) },
        camera = camera, model = vm::setModel, run = { vm.run() }, save = { save(Unit) },
        common = CommonActions(startPlugin = { vm.startPlugin(it) }, dismiss = vm::dismiss, refresh = { vm.pull() }),
    ))
}

data class UpscaleActions(
    val photos: () -> Unit = {},
    val camera: () -> Unit = {},
    val model: (String?) -> Unit = {},
    val run: () -> Unit = {},
    val save: () -> Unit = {},
    val common: CommonActions = CommonActions(),
)

@Composable
fun UpscaleContent(common: CreateCommon, state: UpscaleState, nav: CreateNav, actions: UpscaleActions) {
    Column(Modifier.fillMaxSize().padding(horizontal = 12.dp)) {
        com.guaardvark.mobile.ui.common.RefreshBox(common.refreshing, actions.common.refresh, Modifier.weight(1f)) {
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Spacer(Modifier.size(4.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = actions.camera) { Icon(Icons.Outlined.PhotoCamera, null, Modifier.size(18.dp)); Spacer(Modifier.width(4.dp)); Text(stringResource(R.string.create_camera)) }
                OutlinedButton(onClick = actions.photos, modifier = Modifier.testTag("upscalePick")) { Icon(Icons.Outlined.PhotoLibrary, null, Modifier.size(18.dp)); Spacer(Modifier.width(4.dp)); Text(stringResource(R.string.create_photos)) }
            }
            state.source?.let { Text(stringResource(R.string.upscale_title, it.name), style = MaterialTheme.typography.titleMedium, modifier = Modifier.testTag("upscaleSource")) }
            if (state.modelsLoaded && state.models.isEmpty()) {
                Text(stringResource(R.string.upscale_no_model), color = MaterialTheme.colorScheme.error)
                TextButton(onClick = { nav.openWeb("/upscaling") }) { Text(stringResource(R.string.create_open_manage_models)) }
            }
            if (state.models.isNotEmpty()) {
                Text(tr("upscaling.settings.model"), style = MaterialTheme.typography.titleSmall)
                state.models.forEach { m ->
                    Row(Modifier.fillMaxWidth()) {
                        androidx.compose.material3.RadioButton(state.model == m, { actions.model(m) })
                        Text(m, Modifier.padding(top = 12.dp))
                    }
                }
            }
            state.progress?.let { LinearProgressIndicator(progress = { it }, modifier = Modifier.fillMaxWidth()) }
            common.failure?.let { FailureCard(it, common.startingPlugin, actions.common, nav) }
            common.error?.let { e -> if (e is GxError.Refused) RefusalNotice(e, nav.addKey) else Text(errorText(e), color = MaterialTheme.colorScheme.error) }
            common.notice?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            state.resultName?.takeIf { !state.queued }?.let { name ->
                Text(stringResource(R.string.upscale_done, name), modifier = Modifier.testTag("upscaleDone"))
                if (state.saved) Text(stringResource(R.string.upscale_saved)) else TextButton(onClick = actions.save) { Text(stringResource(R.string.save_to_phone)) }
            }
            if (state.queued) {
                Text(stringResource(R.string.upscale_queued), modifier = Modifier.testTag("upscaleQueued"))
                TextButton(onClick = { nav.openWeb("/upscaling") }) { Text(stringResource(R.string.upscale_open_page)) }
            }
        }
        }
        Button(
            onClick = actions.run,
            enabled = state.source != null && !common.submitting && !(state.modelsLoaded && state.models.isEmpty()),
            modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp).testTag("upscaleRun"),
        ) {
            if (common.submitting) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp) else Text(stringResource(R.string.media_upscale))
        }
    }
}
