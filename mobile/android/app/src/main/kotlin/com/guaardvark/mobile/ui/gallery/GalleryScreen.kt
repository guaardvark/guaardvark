package com.guaardvark.mobile.ui.gallery

import com.guaardvark.mobile.ui.common.SearchField
import android.content.ActivityNotFoundException
import androidx.annotation.OptIn
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.rememberTransformableState
import androidx.compose.foundation.gestures.transformable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.runtime.snapshots.Snapshot
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.ui.draw.clip
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.border
import androidx.compose.foundation.combinedClickable
import androidx.compose.material.icons.outlined.BrokenImage
import androidx.compose.material.icons.automirrored.filled.OpenInNew
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.PlayCircle
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Share
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.media3.common.MediaItem
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.ui.PlayerView
import coil3.ImageLoader
import coil3.compose.AsyncImage
import coil3.request.ImageRequest
import com.guaardvark.mobile.data.MediaCaches
import com.guaardvark.mobile.net.CacheKeys
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.downloadPath
import com.guaardvark.mobile.net.upscalable
import com.guaardvark.mobile.net.kindOf
import com.guaardvark.mobile.net.thumbnailPath
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.SavedCopyBar
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.library.Transfers
import com.guaardvark.mobile.ui.library.formatSize
import com.guaardvark.mobile.ui.library.kindIcon
import com.guaardvark.mobile.ui.library.msgText
import com.guaardvark.mobile.ui.library.rememberSaveWithPermission

/**
 * How a screen turns a backend path into a URL and loads it: through the machine's
 * own client and its one app-wide ImageLoader ([MediaCaches.imageLoader]). [model]
 * gives Coil a request whose cache keys carry the machine id.
 */
data class MachineMedia(
    val loader: ImageLoader?,
    val url: (String) -> String,
    val client: GxClient?,
    val machineId: String? = null,
    val model: (String) -> Any = url,
    val caches: MediaCaches? = null,
)

val LocalMachineMedia = staticCompositionLocalOf { MachineMedia(null, { it }, null) }

@dagger.hilt.EntryPoint
@dagger.hilt.InstallIn(dagger.hilt.components.SingletonComponent::class)
interface MediaCachesEntryPoint {
    fun mediaCaches(): MediaCaches
}

fun mediaCaches(context: android.content.Context): MediaCaches =
    dagger.hilt.android.EntryPointAccessors.fromApplication(context.applicationContext, MediaCachesEntryPoint::class.java).mediaCaches()

/** The machine's shared loader and cache keys; nothing is built per screen. */
@Composable
fun rememberMachineMedia(machineId: String?, client: GxClient?): MachineMedia {
    val context = LocalContext.current
    return remember(machineId, client) {
        if (machineId == null || client == null) return@remember MachineMedia(null, { p -> client?.resolve(p) ?: p }, client)
        val caches = mediaCaches(context)
        MachineMedia(
            loader = caches.imageLoader(machineId, client),
            url = { p -> client.resolve(p) },
            client = client,
            machineId = machineId,
            model = { p ->
                val u = client.resolve(p)
                val key = CacheKeys.image(machineId, u)
                ImageRequest.Builder(context).data(u).memoryCacheKey(key).diskCacheKey(key).build()
            },
            caches = caches,
        )
    }
}

data class GalleryActions(
    val toggleKind: (String) -> Unit = {},
    val allKinds: () -> Unit = {},
    val search: (String) -> Unit = {},
    val view: (FileDto?) -> Unit = {},
    val save: (FileDto) -> Unit = {},
    val share: (FileDto) -> Unit = {},
    /** The file together with the prompt it was made from, as the share's text. */
    val shareWithPrompt: (FileDto) -> Unit = {},
    /** Long press picks tiles; these act on all that are picked. */
    val toggleSelect: (FileDto) -> Unit = {},
    val clearSelection: () -> Unit = {},
    val shareSelected: () -> Unit = {},
    val saveSelected: () -> Unit = {},
    val loadMore: () -> Unit = {},
    val refresh: () -> Unit = {},
    val dismiss: () -> Unit = {},
    val dismissTransfer: (String) -> Unit = {},
    val addKey: () -> Unit = {},
    val openWeb: () -> Unit = {},
    /** Upscale (UpscalingPage) a picture or video; Make a video (VideoGeneratorPage image mode) from a picture. */
    val upscale: (FileDto) -> Unit = {},
    val makeVideo: (FileDto) -> Unit = {},
    /** Whether the machine has more than the grid has loaded (the viewer's count shows a plus). */
    val hasMore: () -> Boolean = { false },
)

@Composable
fun GalleryScreen(
    onAddKey: (String) -> Unit,
    onOpenWeb: () -> Unit,
    onUpscale: (Int, String) -> Unit = { _, _ -> },
    onMakeVideo: (Int, String) -> Unit = { _, _ -> },
    vm: GalleryViewModel = hiltViewModel(),
) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val launch by vm.launch.collectAsStateWithLifecycle()
    val context = LocalContext.current
    LaunchedEffect(launch) {
        launch?.let { runCatching { context.startActivity(it) }.onFailure { e -> if (e !is ActivityNotFoundException) throw e }; vm.consumeLaunch() }
    }
    val save = rememberSaveWithPermission { f: FileDto -> vm.save(f) }
    val media = rememberMachineMedia(state.machine?.id, state.machine?.let { vm.client() })
    CompositionLocalProvider(LocalMachineMedia provides media) {
        GalleryContent(state, GalleryActions(
            toggleKind = vm::toggleKind, allKinds = vm::allKinds, search = vm::setSearch, view = vm::view, save = save,
            share = { vm.share(it) }, shareWithPrompt = { vm.share(it, withPrompt = true) },
            toggleSelect = vm::toggleSelect, clearSelection = vm::clearSelection, shareSelected = vm::shareSelected,
            saveSelected = { vm.selectedFiles().forEach(save) ; vm.clearSelection() }, loadMore = vm::loadMore, refresh = { vm.pull() }, dismiss = vm::dismiss,
            dismissTransfer = vm::dismissTransfer, addKey = { state.machine?.let { onAddKey(it.id) } }, openWeb = onOpenWeb,
            upscale = { f -> f.intId?.let { vm.view(null); onUpscale(it, f.filename) } },
            makeVideo = { f -> f.intId?.let { vm.view(null); onMakeVideo(it, f.filename) } },
        ), refreshing = refreshing)
    }
}

/** The outputs gallery, stateless. */
@Composable
fun GalleryContent(state: GalleryUiState, actions: GalleryActions, refreshing: Boolean = false) {
    Column(Modifier.fillMaxSize()) {
        if (state.selected.isNotEmpty()) {
            Row(
                Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.primaryContainer).padding(horizontal = 4.dp).testTag("gallerySelection"),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = actions.clearSelection) { Icon(Icons.Default.Close, tr("common.close")) }
                Text(stringResource(R.string.media_selected, state.selected.size), Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                IconButton(onClick = actions.saveSelected) { Icon(Icons.Default.Download, stringResource(R.string.save_to_phone)) }
                IconButton(onClick = actions.shareSelected, modifier = Modifier.testTag("galleryShareSelected")) { Icon(Icons.Default.Share, stringResource(R.string.share)) }
            }
        }
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            FilterChip(state.kinds.isEmpty(), actions.allKinds, label = { Text(tr("documents.page.kindAll")) })
            MEDIA_KINDS.forEach { k ->
                FilterChip(k in state.kinds, { actions.toggleKind(k) }, modifier = Modifier.testTag("kind-$k"), label = {
                    Text(tr(when (k) { "image" -> "documents.page.kindImage"; "video" -> "documents.page.kindVideo"; else -> "documents.page.kindAudio" }))
                })
            }
        }
        Row(Modifier.fillMaxWidth().padding(start = 12.dp, end = 4.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            SearchField(state.search, actions.search, tr("documents.page.search"), Modifier.weight(1f).testTag("gallerySearch"))
            IconButton(onClick = actions.refresh) { Icon(Icons.Default.Refresh, tr("common.refresh")) }
            IconButton(onClick = actions.openWeb) { Icon(Icons.AutoMirrored.Filled.OpenInNew, stringResource(R.string.media_more_in_web)) }
        }
        Transfers(state.transfers, actions.dismissTransfer)
        state.savedAt?.let { SavedCopyBar(it, actions.refresh) }
        state.error?.let { e ->
            Column(Modifier.padding(8.dp)) {
                if (e is GxError.Refused) RefusalNotice(e, actions.addKey) else Text(errorText(e), color = MaterialTheme.colorScheme.error)
                TextButton(onClick = actions.dismiss) { Text(tr("common.dismiss")) }
            }
        }
        state.message?.let { m ->
            Row(Modifier.padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(msgText(m), Modifier.weight(1f).testTag("galleryMessage"))
                TextButton(onClick = actions.dismiss) { Text(tr("common.dismiss")) }
            }
        }
        val grid = rememberLazyGridState()
        // The grid is newest first, as the web UI's Media page. A lazy grid keeps its first visible
        // tile in place by key when the list under it changes, so switching from Videos to All would
        // open All on the video that was showing, far down among older work, and the machine's answer
        // replacing the saved copy would put the newest tiles above the screen. A new filter or
        // search opens at the top, and while the grid is at the top it stays there.
        val filter = state.kinds to state.search
        val shownFilter = remember { arrayOf(filter) }
        if (shownFilter[0] != filter) {
            shownFilter[0] = filter
            grid.requestScrollToItem(0)
        } else if (Snapshot.withoutReadObservation { grid.firstVisibleItemIndex == 0 && grid.firstVisibleItemScrollOffset == 0 }) {
            grid.requestScrollToItem(0)
        }
        // The count is read through a State: a plain capture would keep the first list's size
        // and call for every following page as soon as each one arrived.
        val loaded by rememberUpdatedState(state.items.size)
        val nearEnd by remember { derivedStateOf { (grid.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: 0) >= loaded - 12 } }
        LaunchedEffect(nearEnd, state.items.size) { if (nearEnd && state.items.isNotEmpty()) actions.loadMore() }
        if (!state.loading && state.items.isEmpty() && state.error == null) {
            Text(stringResource(R.string.gallery_empty), Modifier.padding(16.dp))
        }
        RefreshBox(refreshing, actions.refresh, Modifier.weight(1f)) {
        LazyVerticalGrid(GridCells.Adaptive(112.dp), Modifier.fillMaxSize().testTag("galleryGrid"), state = grid,
            contentPadding = PaddingValues(8.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            items(state.items, key = { it.id.toString() }) { f ->
                val id = f.id.toString()
                Tile(
                    f, picked = id in state.selected,
                    onLongClick = { actions.toggleSelect(f) },
                    onClick = { if (state.selected.isEmpty()) actions.view(f) else actions.toggleSelect(f) },
                )
            }
            if (state.loading && !refreshing && (state.appending || state.items.isEmpty())) item { Box(Modifier.aspectRatio(1f), contentAlignment = Alignment.Center) { CircularProgressIndicator() } }
        }
        }
    }
    state.viewing?.let { MediaViewer(state.items, it, actions.copy(hasMore = { state.hasMore })) }
}

@Composable
@kotlin.OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
private fun Tile(f: FileDto, picked: Boolean, onLongClick: () -> Unit, onClick: () -> Unit) {
    val media = LocalMachineMedia.current
    val kind = kindOf(f)
    val shape = RoundedCornerShape(12.dp)
    Box(
        Modifier.aspectRatio(1f).clip(shape).background(MaterialTheme.colorScheme.surfaceContainer)
            .border(if (picked) 2.dp else 0.5.dp, if (picked) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outlineVariant, shape)
            .combinedClickable(onClick = onClick, onLongClick = onLongClick).testTag("tile-${f.filename}"),
    ) {
        Box(Modifier.fillMaxSize()) {
            if ((kind == "image" || kind == "video") && media.loader != null) {
                var missing by remember(f.intId) { mutableStateOf(false) }
                AsyncImage(model = media.model(thumbnailPath(f, 320)), contentDescription = f.title ?: f.filename, imageLoader = media.loader,
                    contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize(),
                    onState = { missing = it is coil3.compose.AsyncImagePainter.State.Error })
                // The machine lists the file but could not send a picture of it: say which file, not an empty tile.
                if (missing) Column(Modifier.fillMaxSize().padding(8.dp), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
                    Icon(Icons.Outlined.BrokenImage, null, Modifier.size(36.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(f.title ?: f.filename, style = MaterialTheme.typography.labelSmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
                }
            } else {
                Column(Modifier.fillMaxSize().padding(8.dp), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
                    Icon(kindIcon(kind), null, Modifier.size(36.dp))
                    Text(f.title ?: f.filename, style = MaterialTheme.typography.labelSmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
                }
            }
            if (kind == "video") Icon(Icons.Default.PlayCircle, null, Modifier.align(Alignment.Center).size(32.dp), tint = Color.White)
            f.durationS?.let { d ->
                Text(duration(d), Modifier.align(Alignment.BottomEnd).padding(5.dp).clip(RoundedCornerShape(6.dp)).background(Color(0xB3000000)).padding(horizontal = 5.dp, vertical = 1.dp),
                    color = Color.White, style = MaterialTheme.typography.labelSmall, fontFamily = androidx.compose.ui.text.font.FontFamily.Monospace)
            }
            if (picked) {
                Box(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.primary.copy(alpha = 0.22f)))
                Icon(Icons.Default.CheckCircle, null, Modifier.align(Alignment.TopEnd).padding(6.dp).size(22.dp), tint = MaterialTheme.colorScheme.primary)
            }
        }
    }
}

private fun duration(s: Double): String {
    val t = s.toLong()
    return "%d:%02d".format(t / 60, t % 60)
}

/** [onZoomed] tells the pager to hold still while the picture is enlarged and dragged. */
@Composable
internal fun ZoomableImage(model: Any, alt: String, loader: ImageLoader, onTap: () -> Unit = {}, onZoomed: (Boolean) -> Unit) {
    var scale by remember { mutableFloatStateOf(1f) }
    var offset by remember { mutableStateOf(androidx.compose.ui.geometry.Offset.Zero) }
    val transform = rememberTransformableState { zoom, pan, _ ->
        scale = (scale * zoom).coerceIn(1f, 6f)
        offset = if (scale == 1f) androidx.compose.ui.geometry.Offset.Zero else offset + pan
    }
    val enlarged = scale > 1f
    LaunchedEffect(enlarged) { onZoomed(enlarged) }
    DisposableEffect(Unit) { onDispose { onZoomed(false) } }
    // A full-size picture can take seconds from a busy machine: show that it is coming rather than a black screen.
    var loading by remember(model) { mutableStateOf(true) }
    if (loading) Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
    AsyncImage(model = model, contentDescription = alt, imageLoader = loader, contentScale = ContentScale.Fit,
        onState = { loading = it is coil3.compose.AsyncImagePainter.State.Loading || it is coil3.compose.AsyncImagePainter.State.Empty },
        modifier = Modifier.fillMaxSize()
            .pointerInput(Unit) {
                detectTapGestures(onTap = { onTap() }, onDoubleTap = {
                    if (scale > 1f) { scale = 1f; offset = androidx.compose.ui.geometry.Offset.Zero } else scale = 2.5f
                })
            }
            // At rest a sideways drag belongs to the pager; panning starts once enlarged.
            .transformable(transform, canPan = { scale > 1f })
            .graphicsLayer { scaleX = scale; scaleY = scale; translationX = offset.x; translationY = offset.y })
}

/**
 * Media3 playing [url] through the app-wide media cache over the machine's OkHttp
 * client (key header, cookie, home-network checks; download_document answers Range
 * requests, so seeking works). A replay reads the cache. [version] is the file's
 * updated_at, so an edited file is not served from an old copy.
 * Paused when the app leaves the foreground; released with the viewer.
 */
@OptIn(UnstableApi::class)
@Composable
fun MachinePlayer(media: MachineMedia, url: String, version: String?, audio: Boolean) {
    val context = LocalContext.current
    val client = media.client ?: return
    val player = remember(url, version) {
        val source = if (media.caches != null && media.machineId != null) media.caches.mediaDataSource(media.machineId, client, version)
        else OkHttpDataSource.Factory(client.http)
        ExoPlayer.Builder(context)
            .setMediaSourceFactory(DefaultMediaSourceFactory(source))
            .build().apply {
                setMediaItem(MediaItem.fromUri(url))
                prepare()
                playWhenReady = true
            }
    }
    val owner = LocalLifecycleOwner.current
    DisposableEffect(player, owner) {
        val observer = LifecycleEventObserver { _, e -> if (e == Lifecycle.Event.ON_STOP) player.pause() }
        owner.lifecycle.addObserver(observer)
        onDispose {
            owner.lifecycle.removeObserver(observer)
            player.release()
        }
    }
    AndroidView(
        factory = { PlayerView(it).apply { this.player = player; if (audio) controllerShowTimeoutMs = 0 } },
        modifier = if (audio) Modifier.fillMaxWidth().heightIn(min = 160.dp) else Modifier.fillMaxSize(),
    )
}
