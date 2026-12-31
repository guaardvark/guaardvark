package com.guaardvark.mobile.ui.preview

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import com.guaardvark.mobile.net.BrowseDto
import com.guaardvark.mobile.net.ConnectionsDto
import com.guaardvark.mobile.net.Envelope
import com.guaardvark.mobile.net.HistoryDto
import com.guaardvark.mobile.net.ImageModelsDto
import com.guaardvark.mobile.net.ImagePresetsDto
import com.guaardvark.mobile.net.JobDto
import com.guaardvark.mobile.net.JobsDto
import com.guaardvark.mobile.net.PublishesDto
import com.guaardvark.mobile.net.SocketState
import com.guaardvark.mobile.net.VideoModelsDto
import com.guaardvark.mobile.ui.approvals.ApprovalActions
import com.guaardvark.mobile.ui.approvals.ApprovalsContent
import com.guaardvark.mobile.ui.approvals.ApprovalsState
import com.guaardvark.mobile.ui.approvals.Section
import com.guaardvark.mobile.ui.chat.ChatActions
import com.guaardvark.mobile.ui.chat.ChatContent
import com.guaardvark.mobile.ui.chat.ChatUiState
import com.guaardvark.mobile.ui.chat.historyToItems
import com.guaardvark.mobile.ui.create.CommonActions
import com.guaardvark.mobile.ui.create.CreateCommon
import com.guaardvark.mobile.ui.create.CreateNav
import com.guaardvark.mobile.ui.create.ImageCreateContent
import com.guaardvark.mobile.ui.create.ImageCreateState
import com.guaardvark.mobile.ui.create.StartImage
import com.guaardvark.mobile.ui.create.VideoCreateContent
import com.guaardvark.mobile.ui.create.VideoCreateState
import com.guaardvark.mobile.ui.gallery.GalleryActions
import com.guaardvark.mobile.ui.gallery.GalleryContent
import com.guaardvark.mobile.ui.gallery.GalleryUiState
import com.guaardvark.mobile.ui.home.HomeActions
import com.guaardvark.mobile.ui.home.HomeContent
import com.guaardvark.mobile.ui.home.HomeUiState
import com.guaardvark.mobile.ui.home.buildFeed
import com.guaardvark.mobile.ui.jobs.JobsActions
import com.guaardvark.mobile.ui.jobs.JobsContent
import com.guaardvark.mobile.ui.jobs.JobsUiState
import com.guaardvark.mobile.ui.shell.BottomTab
import com.guaardvark.mobile.ui.shell.CreateSheet
import com.guaardvark.mobile.ui.shell.Workspaces

/*
 * The app's main screens on sample data, for `android preview render` and Android Studio.
 * They live in the debug source set, so no release build contains them. README.md, Previews,
 * has the command.
 */

/** Work under way, which the demo starts only when asked. */
private val rendering = JobDto(id = "video_gen:preview", kind = "video_gen", status = "running", label = "The roadster pulls away from the diner at dusk", progress = 62.0)

private fun PreviewMachine.media() =
    get<Envelope<BrowseDto>>("api/files/browse?path=/&fields=media&recursive=1&media_only=1&sort_by=date&sort_dir=desc&limit=30").data!!.documents

private fun PreviewMachine.jobs() = listOf(rendering) + get<JobsDto>("api/jobs/").jobs

@PhonePreviews
@Composable
fun HomePreview() = PreviewShell(Workspaces.HOME, "dashboard", BottomTab.HOME) { m ->
    val state = remember { HomeUiState(machine = m.machine, checked = true, items = buildFeed(m.media(), m.jobs())) }
    HomeContent(state, System.currentTimeMillis(), HomeActions())
}

@PhonePreviews
@Composable
fun WelcomePreview() = PreviewApp { HomeContent(HomeUiState(checked = true), 0L, HomeActions()) }

@PhonePreviews
@Composable
fun ChatPreview() = PreviewShell(Workspaces.CHAT, "chat", BottomTab.CHAT) { m ->
    val state = remember {
        ChatUiState(
            machine = m.machine, sessionId = "demo-tree", items = historyToItems(m.get<HistoryDto>("api/enhanced-chat/demo-tree/history").messages),
            socket = SocketState.Connected, models = listOf("gemma4:12b"), currentModel = "gemma4:12b", planModeAvailable = true,
        )
    }
    ChatContent(state, ChatActions())
}

@PhonePreviews
@Composable
fun CreateSheetPreview() = PreviewShell(Workspaces.HOME, "dashboard", BottomTab.HOME) { CreateSheet(true, {}, {}) }

@PhonePreviews
@Composable
fun ImageCreatePreview() = PreviewShell(Workspaces.STUDIO, "image-gen", null) { m ->
    val state = remember {
        val models = m.get<Envelope<ImageModelsDto>>("api/batch-image/models").data!!
        val presets = m.get<Envelope<ImagePresetsDto>>("api/batch-image/presets").data!!
        ImageCreateState(models = models.models, unavailable = models.unavailable, autoModel = models.autoModel, styles = presets.styles, presets = presets.presets.values.toList())
    }
    ImageCreateContent(CreateCommon(m.machine, prompt = "Neon Harbor at night, rain on the promenade, a tram passing"), state, CommonActions(), {}, {}, CreateNav())
}

@PhonePreviews
@Composable
fun VideoCreatePreview() = PreviewShell(Workspaces.STUDIO, "video-gen", null) { m ->
    val state = remember {
        val models = m.get<Envelope<VideoModelsDto>>("api/batch-video/models").data!!
        VideoCreateState(models = models.models, activeT2v = models.activeT2v, activeI2v = models.activeI2v, startImages = listOf(StartImage("diner-at-dusk.jpg", 1, false)))
    }
    VideoCreateContent(CreateCommon(m.machine, prompt = "The red roadster drives a desert road at dusk"), state, CommonActions(), {}, {}, {}, {}, CreateNav())
}

@PhonePreviews
@Composable
fun MediaPreview() = PreviewShell(Workspaces.LIBRARY, "media", BottomTab.MEDIA) { m ->
    GalleryContent(remember { GalleryUiState(machine = m.machine, items = m.media()) }, GalleryActions())
}

@PhonePreviews
@Composable
fun JobsPreview() = PreviewShell(Workspaces.ACTIVITY, "jobs", BottomTab.ACTIVITY) { m ->
    JobsContent(remember { JobsUiState(machine = m.machine, active = m.jobs()) }, JobsActions())
}

@PhonePreviews
@Composable
fun ApprovalsPreview() = PreviewShell(Workspaces.ACTIVITY, "approvals", BottomTab.ACTIVITY) { m ->
    val state = remember {
        ApprovalsState(
            machine = m.machine, publishes = Section(m.get<PublishesDto>("api/connections/publishes?status=awaiting_approval").publishes, loading = false),
            connections = m.get<ConnectionsDto>("api/connections").connections,
            outreach = Section(loading = false), held = Section(loading = false), chatTools = Section(loading = false),
        )
    }
    ApprovalsContent(state, ApprovalActions())
}
