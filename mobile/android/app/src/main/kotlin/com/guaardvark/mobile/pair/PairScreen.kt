package com.guaardvark.mobile.pair

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import android.util.Size
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.view.CameraController
import androidx.camera.view.LifecycleCameraController
import androidx.camera.view.PreviewView
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.R
import com.guaardvark.mobile.net.PairingInvite
import com.guaardvark.mobile.ui.common.errorText
import kotlinx.coroutines.flow.MutableSharedFlow
import java.util.concurrent.Executors

internal const val LOCAL_NETWORK_PERMISSION = "android.permission.ACCESS_LOCAL_NETWORK"
internal const val API_37 = 37

internal fun granted(context: Context, permission: String) =
    ContextCompat.checkSelfPermission(context, permission) == PackageManager.PERMISSION_GRANTED

/** The name the machine lists this phone under: the one its owner gave it, else the model. */
fun deviceName(context: Context): String =
    runCatching { Settings.Global.getString(context.contentResolver, Settings.Global.DEVICE_NAME) }.getOrNull()
        ?.takeIf { it.isNotBlank() }
        ?: listOf(Build.MANUFACTURER, Build.MODEL).filter { !it.isNullOrBlank() }.joinToString(" ").ifBlank { "Android phone" }

/**
 * "Scan the QR code on your machine". The camera permission is asked for here, when the
 * person chose to scan, under a line that says what the camera is used for. Frames are
 * read on the phone and dropped; typing the address stays available throughout.
 */
@Composable
fun PairScreen(
    onPaired: (String) -> Unit,
    onTypeInstead: () -> Unit,
    onAwayAdded: (String) -> Unit = onPaired,
    vm: PairViewModel = hiltViewModel(),
) {
    val context = LocalContext.current
    val state by vm.state.collectAsStateWithLifecycle()
    var cameraAllowed by remember { mutableStateOf(granted(context, Manifest.permission.CAMERA)) }
    var cameraRefused by remember { mutableStateOf(false) }
    val name = remember { deviceName(context) }

    val cameraLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        cameraAllowed = ok
        cameraRefused = !ok
    }
    val localNetworkLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {
        vm.continueAfterLocalNetwork(name)
    }
    fun localNetworkAllowed() = Build.VERSION.SDK_INT < API_37 || granted(context, LOCAL_NETWORK_PERMISSION)

    // Debug builds can hand in a code's text in place of the camera (ScanFeed); the rest of the screen runs as usual.
    LaunchedEffect(Unit) {
        ScanFeed.texts.collect { vm.onScanned(it, name, localNetworkAllowed()) }
    }
    LaunchedEffect(state) {
        when (val s = state) {
            is PairViewModel.State.Done -> if (s.awayAdded) onAwayAdded(s.machineId) else onPaired(s.machineId)
            is PairViewModel.State.NeedsLocalNetwork -> localNetworkLauncher.launch(LOCAL_NETWORK_PERMISSION)
            else -> Unit
        }
    }

    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        when (val s = state) {
            is PairViewModel.State.Scanning -> {
                Text(stringResource(R.string.pair_scan_intro), style = MaterialTheme.typography.bodyMedium)
                if (cameraAllowed) {
                    QrCamera(
                        Modifier.fillMaxWidth().aspectRatio(1f).clip(RoundedCornerShape(16.dp)).testTag("pairCamera"),
                        onText = { vm.onScanned(it, name, localNetworkAllowed()) },
                    )
                    s.notice?.let { Text(problemText(it), color = MaterialTheme.colorScheme.error) }
                } else {
                    Text(stringResource(R.string.pair_camera_reason), style = MaterialTheme.typography.bodyMedium)
                    if (cameraRefused) {
                        Text(stringResource(R.string.pair_camera_refused), color = MaterialTheme.colorScheme.error)
                        OutlinedButton(onClick = {
                            context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null)))
                        }) { Text(stringResource(R.string.open_system_settings)) }
                    }
                    Button(onClick = { cameraLauncher.launch(Manifest.permission.CAMERA) }, modifier = Modifier.testTag("pairAllowCamera")) {
                        Text(stringResource(R.string.pair_camera_allow))
                    }
                }
                TextButton(onClick = onTypeInstead) { Text(stringResource(R.string.pair_type_instead)) }
            }
            is PairViewModel.State.AddingAway -> {
                CircularProgressIndicator()
                Text(stringResource(R.string.pair_away_adding))
            }
            is PairViewModel.State.NeedsLocalNetwork, is PairViewModel.State.Pairing, is PairViewModel.State.Done -> {
                CircularProgressIndicator()
                val machine = (s as? PairViewModel.State.Pairing)?.machineName.orEmpty()
                Text(if (machine.isBlank()) stringResource(R.string.pair_working) else stringResource(R.string.pair_working_with, machine))
            }
            is PairViewModel.State.Failed, is PairViewModel.State.KeyNotSaved -> {
                Text(failureText(s), color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("pairError"))
                Button(onClick = vm::scanAgain) { Text(stringResource(R.string.pair_scan_again)) }
                TextButton(onClick = onTypeInstead) { Text(stringResource(R.string.pair_type_instead)) }
            }
        }
    }
}

@Composable
internal fun failureText(state: PairViewModel.State): String =
    (state as? PairViewModel.State.Failed)?.let { errorText(it.error) } ?: stringResource(R.string.conn_pair_not_saved)

@Composable
internal fun problemText(problem: PairingInvite.Problem): String = stringResource(
    when (problem) {
        PairingInvite.Problem.NOT_A_PAIRING_CODE -> R.string.pair_not_a_code
        PairingInvite.Problem.NEWER_VERSION -> R.string.pair_newer_version
        PairingInvite.Problem.NO_ADDRESS -> R.string.pair_no_address
        PairingInvite.Problem.AWAY_NO_MACHINE -> R.string.pair_away_no_machine
        PairingInvite.Problem.AWAY_NOT_PROVEN -> R.string.pair_away_not_proven
    }
)

/**
 * Texts given to the scan screen as if its camera had read them. Nothing in a release build
 * emits here; the debug build's PairProbeActivity does, to test the screen on a phone that
 * sits on a cable and cannot be pointed at the machine.
 */
object ScanFeed {
    val texts = MutableSharedFlow<String>(extraBufferCapacity = 1)
}

/** The camera preview with every frame's brightness plane handed to [QrDecoder]. */
@Composable
private fun QrCamera(modifier: Modifier, onText: (String) -> Unit) {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val executor = remember { Executors.newSingleThreadExecutor() }
    val controller = remember {
        val decoder = QrDecoder()
        var buffer = ByteArray(0)
        LifecycleCameraController(context).apply {
            setEnabledUseCases(CameraController.IMAGE_ANALYSIS)
            imageAnalysisResolutionSelector = ResolutionSelector.Builder()
                .setResolutionStrategy(ResolutionStrategy(Size(1280, 720), ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER))
                .build()
            setImageAnalysisAnalyzer(executor) { image ->
                image.use {
                    val plane = it.planes[0]
                    val needed = plane.rowStride * (it.height - 1) + it.width
                    val bytes = plane.buffer
                    if (bytes.remaining() >= needed) {
                        if (buffer.size < needed) buffer = ByteArray(needed)
                        bytes.get(buffer, 0, needed)
                        decoder.decode(buffer, plane.rowStride, it.width, it.height)?.let(onText)
                    }
                }
            }
        }
    }
    DisposableEffect(owner) {
        controller.bindToLifecycle(owner)
        onDispose {
            controller.clearImageAnalysisAnalyzer()
            controller.unbind()
            executor.shutdown()
        }
    }
    AndroidView(
        modifier = modifier,
        factory = { PreviewView(it).apply { scaleType = PreviewView.ScaleType.FILL_CENTER; this.controller = controller } },
    )
}
