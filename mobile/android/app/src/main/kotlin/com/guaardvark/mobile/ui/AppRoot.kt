package com.guaardvark.mobile.ui

import androidx.compose.ui.platform.testTag
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.background
import com.guaardvark.mobile.data.isDemo
import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import kotlinx.coroutines.launch
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.navigation.NavHostController
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.MachineStatusEntity
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.AwayInvite
import com.guaardvark.mobile.pair.PairInbox
import com.guaardvark.mobile.ui.agent.AgentScreen
import com.guaardvark.mobile.ui.approvals.ApprovalsScreen
import com.guaardvark.mobile.ui.chat.ChatScreen
import com.guaardvark.mobile.ui.chat.ChatsScreen
import com.guaardvark.mobile.ui.create.CreateNav
import com.guaardvark.mobile.ui.create.ImageCreateScreen
import com.guaardvark.mobile.ui.create.SoundCreateScreen
import com.guaardvark.mobile.ui.create.ImageTo3dScreen
import com.guaardvark.mobile.ui.create.UpscaleScreen
import com.guaardvark.mobile.ui.create.VideoCreateScreen
import com.guaardvark.mobile.ui.gallery.GalleryScreen
import com.guaardvark.mobile.ui.home.HomeScreen
import com.guaardvark.mobile.ui.jobs.JobsScreen
import com.guaardvark.mobile.ui.library.DocumentsScreen
import com.guaardvark.mobile.ui.library.ProjectDetailScreen
import com.guaardvark.mobile.ui.library.ProjectsScreen
import com.guaardvark.mobile.ui.machines.AddMachineScreen
import com.guaardvark.mobile.ui.machines.CurrentMachineViewModel
import com.guaardvark.mobile.ui.machines.MachineDetailScreen
import com.guaardvark.mobile.ui.machines.MachinesScreen
import com.guaardvark.mobile.ui.machines.MachinesViewModel
import com.guaardvark.mobile.ui.machines.StatusDot
import com.guaardvark.mobile.ui.nav.WebPages
import com.guaardvark.mobile.ui.settings.AppSettingsScreen
import com.guaardvark.mobile.ui.shell.BottomTab
import com.guaardvark.mobile.ui.shell.CreateKind
import com.guaardvark.mobile.ui.shell.CreateSheet
import com.guaardvark.mobile.ui.shell.FastDrawer
import com.guaardvark.mobile.ui.shell.ShellBottomBar
import com.guaardvark.mobile.ui.shell.ShellMenu
import com.guaardvark.mobile.ui.shell.ShellTab
import com.guaardvark.mobile.ui.shell.ShellTopBar
import com.guaardvark.mobile.ui.shell.ShellTopTabs
import com.guaardvark.mobile.ui.shell.Workspace
import com.guaardvark.mobile.ui.shell.Workspaces
import com.guaardvark.mobile.ui.status.StatusScreen
import com.guaardvark.mobile.ui.web.WebPageScreen

object Routes {
    const val HOME = "home"
    const val MACHINES = "machines"
    const val ADD = "machines/add"
    const val PAIR = "machines/pair"
    const val PAIR_CONFIRM = "machines/pair/confirm"
    const val MACHINE = "machine/{id}"
    const val WEB = "web/{page}"
    const val SETTINGS = "settings"
    const val CHATS = "chats"
    const val CHAT = "chat/{session}?prefill={prefill}&plan={plan}"
    const val APPROVALS = "approvals"
    /** Chat's Voice tool: the chat with a large mic (VoiceChatPage). */
    const val VOICE = "voice"
    fun chat(session: String, prefill: String? = null, plan: Boolean = false): String {
        val query = listOfNotNull(prefill?.let { "prefill=" + android.net.Uri.encode(it) }, "plan=true".takeIf { plan })
        return "chat/$session" + if (query.isEmpty()) "" else query.joinToString("&", prefix = "?")
    }
    const val JOBS = "jobs/{scope}"
    const val AGENT = "agent"
    const val STATUS = "status"
    const val DOCUMENTS = "documents"
    const val PROJECTS = "projects"
    const val PROJECT = "project/{id}"
    const val GALLERY = "gallery"
    const val PLUGINS = "plugins"
    const val FILM_CREW = "film-crew"
    const val SWARM = "swarm"
    const val NOTES = "notes"
    const val TRAINING = "training"
    const val MUSIC_VIDEO = "music-video"
    const val CONNECTIONS = "connections"
    const val SYSTEM_DASHBOARD = "system-dashboard"
    /** Library's Bulk Import (BulkImportDocumentsPage). */
    const val BULK_IMPORT = "bulk-import"
    /** System's Settings: the machine's settings (SettingsPage), not the app's own ([SETTINGS]). */
    const val MACHINE_SETTINGS = "machine-settings"
    /** Library's CSV Gen tool (ContentLibraryPage): bulk CSV outputs. */
    const val CSVGEN = "csvgen"
    const val SELF_IMPROVEMENT = "self-improvement"
    const val AUTORESEARCH = "autoresearch"
    const val SYSTEM_MAP = "system-map"
    const val CODE_EDITOR = "code-editor"
    const val INFOGRAPHIC = "infographic"
    const val AGENT_MEMORY = "agent-memory"
    const val AGENTS = "agents"
    const val AGENT_TOOLS = "agent-tools"
    const val MCP_SERVERS = "mcp-servers"
    const val RULES = "rules"
    const val FILE_GEN = "filegen"
    const val CLIENTS = "clients"
    const val WEBSITES = "websites"
    const val WORDPRESS_SITES = "wordpress-sites"
    const val SOCIAL_ACCOUNTS = "social-accounts"
    const val OUTREACH = "outreach"
    const val SOCIAL_POSTS = "social-posts?connection={connection}"
    fun socialPosts(connection: Int?) = if (connection == null) "social-posts" else "social-posts?connection=$connection"
    const val WORDPRESS_PAGES = "wordpress-pages?site={site}"
    fun wordpressPages(site: Int) = "wordpress-pages?site=$site"
    const val WEBSITE = "website/{id}"
    fun website(id: Int) = "website/$id"
    const val CAST = "cast"
    const val VIDEO_EDITOR = "video-editor"
    const val VIDEO_TEXT = "video-text"
    const val CREATE_IMAGE = "create/image?prompt={prompt}&go={go}"
    const val CREATE_VIDEO = "create/video?image={image}&name={name}&prompt={prompt}&go={go}"
    const val CREATE_SOUND = "create/sound?prompt={prompt}&doc={doc}"
    const val CREATE_UPSCALE = "create/upscale?doc={doc}&name={name}"
    /** Studio's 3D page; [cast] is an approved Cast sample to start from, "<subject id>:<sample id>". */
    const val CREATE_3D = "create/3d?cast={cast}"
    fun create3d(cast: String) = "create/3d?cast=" + android.net.Uri.encode(cast)
    /** Make a video from a Media picture: that document is the start frame. */
    fun createVideo(imageDoc: Int, name: String) = "create/video?image=$imageDoc&name=" + android.net.Uri.encode(name)

    /**
     * A create screen opened from a finished item: the prompt in its box, and with [go] sent at once.
     * A sound also carries its Library document, whose metadata gives back the song's words and settings.
     */
    fun remake(kind: String, prompt: String, go: Boolean, doc: Int? = null): String {
        val q = "prompt=" + android.net.Uri.encode(prompt) + if (go) "&go=true" else ""
        return when (kind) {
            "video" -> "create/video?$q"
            "audio" -> "create/sound?prompt=" + android.net.Uri.encode(prompt) + (doc?.let { "&doc=$it" } ?: "")
            else -> "create/image?$q"
        }
    }
    fun upscale(doc: Int, name: String) = "create/upscale?doc=$doc&name=" + android.net.Uri.encode(name)
    fun project(id: Int) = "project/$id"
    fun jobs(scope: String) = "jobs/$scope"
    fun machine(id: String) = "machine/$id"
    fun web(page: String) = "web/$page"
    /** Any web UI path (a project's own page), for links from native screens. */
    const val WEB_PATH = "webpath?path={path}"
    fun webPath(path: String) = "webpath?path=" + android.net.Uri.encode(path)

    /** One level below the bars: a back arrow, no top menu, no bottom bar. */
    val DEEP = setOf(CHAT, ADD, PAIR, PAIR_CONFIRM, MACHINE, MACHINES, SETTINGS, PROJECT, WEBSITE, WEB_PATH)
}

/** Sections stay one step from Home, so Back leads home instead of through every tab. */
private fun NavHostController.showSection(route: String) {
    if (route == Routes.HOME) popBackStack(Routes.HOME, inclusive = false)
    else navigate(route) { popUpTo(Routes.HOME) }
}

@Composable
fun AppRoot(
    pendingRoute: String? = null,
    onRouteHandled: () -> Unit = {},
    current: CurrentMachineViewModel = hiltViewModel(),
    machinesVm: MachinesViewModel = hiltViewModel(),
    shellVm: com.guaardvark.mobile.ui.shell.ShellViewModel = hiltViewModel(),
) {
    val shell by shellVm.status.collectAsStateWithLifecycle()
    val nav = rememberNavController()
    val machine by current.current.collectAsStateWithLifecycle()
    val machines by current.machines.collectAsStateWithLifecycle()
    val statuses by current.statuses.collectAsStateWithLifecycle()
    val backStack by nav.currentBackStackEntryAsState()
    val route = backStack?.destination?.route
    val pageId = backStack?.arguments?.getString("page")

    var workspaceId by rememberSaveable { mutableStateOf(Workspaces.HOME) }
    var tabId by rememberSaveable { mutableStateOf("dashboard") }
    var menuOpen by rememberSaveable { mutableStateOf(false) }
    var createOpen by rememberSaveable { mutableStateOf(false) }
    var pairConfirmIsAway by rememberSaveable(backStack?.id) {
        mutableStateOf(
            route == Routes.PAIR_CONFIRM &&
                PairInbox.peek()?.let { AwayInvite.isAwayCode(it) && AwayInvite.parse(it).isSuccess } == true
        )
    }
    var getOpen by rememberSaveable { mutableStateOf(false) }
    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val workspace = Workspaces.byId(workspaceId)
    val deep = route in Routes.DEEP

    fun show(ws: Workspace, tab: ShellTab) {
        menuOpen = false
        val same = ws.id == workspaceId && tab.id == tabId && !deep
        workspaceId = ws.id
        tabId = tab.id
        if (!same) nav.showSection(tab.route)
    }

    fun show(wsId: String, tab: String? = null) {
        val ws = Workspaces.byId(wsId)
        show(ws, ws.tabs.firstOrNull { it.id == tab } ?: ws.landing)
    }

    fun open(target: String) {
        menuOpen = false
        nav.navigate(target)
    }

    // A notification's tap names the screen to open (MainActivity passes it through).
    LaunchedEffect(pendingRoute) {
        pendingRoute?.let { r ->
            when {
                r == "jobs" -> show(Workspaces.ACTIVITY, "jobs")
                r == "approvals" -> show(Workspaces.ACTIVITY, "approvals")
                r == "agent" -> show(Workspaces.AGENTS, "agent-screen")
                r == "documents" -> show(Workspaces.LIBRARY, "files")
                r == Routes.VOICE -> show(Workspaces.CHAT, "voice-chat")
                r == "create" -> { show(Workspaces.HOME); createOpen = true }
                r == Routes.ADD -> open(Routes.ADD)
                r == Routes.PAIR_CONFIRM -> open(Routes.PAIR_CONFIRM)
                r.startsWith("project/") && r.substringAfter('/').toIntOrNull() != null -> open(r)
                // Shared content waits for the chat in ShareInbox; the route only names the chat.
                r.startsWith("chat/") -> open(r)
                else -> open(Routes.MACHINES)
            }
            onRouteHandled()
        }
    }

    // Back pops a section to Home without passing through show(): the bars follow the screen.
    LaunchedEffect(route) {
        if (route == Routes.HOME && workspaceId != Workspaces.HOME) {
            workspaceId = Workspaces.HOME
            tabId = Workspaces.byId(Workspaces.HOME).tabs.first().id
        }
    }

    val focusPrompt = remember { mutableStateOf(false) }
    val prefillDocument = stringResource(R.string.create_prefill_document)
    val needComputer = stringResource(R.string.need_computer)

    /** Chat and Create need a computer: with none saved, Home shows the ways to get one instead. True when it did. */
    fun sentHomeForComputer(): Boolean {
        if (machines?.isEmpty() != true) return false
        menuOpen = false
        show(Workspaces.HOME)
        scope.launch { snackbar.showSnackbar(needComputer) }
        return true
    }

    fun create(kind: CreateKind) {
        createOpen = false
        focusPrompt.value = kind == CreateKind.IMAGE || kind == CreateKind.VIDEO || kind == CreateKind.SONG
        // Image, Video and Song open their native create screens under Studio's menu.
        when (kind) {
            CreateKind.IMAGE -> show(Workspaces.STUDIO, "image-gen")
            CreateKind.VIDEO -> show(Workspaces.STUDIO, "video-gen")
            CreateKind.SONG -> show(Workspaces.STUDIO, "audio")
            CreateKind.CHAT -> nav.navigate(Routes.chat("new"))
            CreateKind.PLAN -> nav.navigate(Routes.chat("new", plan = true))
            CreateKind.DOCUMENT -> nav.navigate(Routes.chat("new", prefillDocument))
        }
    }

    /** A Studio tool opened with arguments (from a Media item), its tab selected in the top menu. */
    fun openStudio(tab: String, route: String) {
        menuOpen = false
        workspaceId = Workspaces.STUDIO
        tabId = tab
        nav.navigate(route) { popUpTo(Routes.HOME) }
    }

    /** A Work tool opened with arguments (a site's pages, an account's posts), its tab selected in the top menu. */
    fun openWork(tab: String, route: String) {
        menuOpen = false
        workspaceId = "work"
        tabId = tab
        nav.navigate(route) { popUpTo(Routes.HOME) }
    }

    FastDrawer(
        open = menuOpen,
        onClose = { menuOpen = false },
        drawer = {
            ShellMenu(
                machineName = machine?.name,
                reachable = machine?.let { shell.reachable ?: statuses[it.id]?.reachable },
                selected = workspaceId,
                onWorkspace = { show(it, it.landing) },
                onMachines = { open(Routes.MACHINES) },
                onSettings = { open(Routes.SETTINGS) },
            )
        },
    ) {
        Scaffold(
            containerColor = MaterialTheme.colorScheme.background,
            snackbarHost = { SnackbarHost(snackbar) },
            topBar = {
                Column {
                    ShellTopBar(
                        title = screenTitle(route, workspace, pairConfirmIsAway),
                        onBack = if (deep) ({ nav.popBackStack(); Unit }) else null,
                        onMenu = { createOpen = false; menuOpen = true },
                        trailing = {
                            MachineSwitcher(
                                machine, machines.orEmpty(), statuses, shell.reachable,
                                onSelect = { id ->
                                    machinesVm.select(id)
                                    // Reload the page on the newly selected machine.
                                    if (route == Routes.WEB && pageId != null) nav.showSection(Routes.web(pageId))
                                },
                                onDetails = { open(Routes.machine(it)) },
                                onAdd = { open(Routes.ADD) },
                            )
                        },
                    )
                    // Leaving goes Home: the screen underneath was showing the demo's samples.
                    if (machine?.isDemo == true) DemoBar(onGet = { getOpen = true }, onLeave = {
                        current.leaveDemo()
                        nav.popBackStack(Routes.HOME, inclusive = false)
                    })
                    if (!deep) ShellTopTabs(workspace.tabs, tabId) { show(workspace, it) }
                    else HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
                }
            },
            bottomBar = {
                if (!deep) {
                    ShellBottomBar(
                        selected = when (workspaceId) {
                            Workspaces.HOME -> BottomTab.HOME
                            Workspaces.CHAT -> BottomTab.CHAT
                            Workspaces.LIBRARY -> BottomTab.MEDIA
                            Workspaces.ACTIVITY -> BottomTab.ACTIVITY
                            else -> null
                        },
                        onSelect = { tab ->
                            when (tab) {
                                BottomTab.HOME -> show(Workspaces.HOME)
                                BottomTab.CHAT -> if (!sentHomeForComputer()) show(Workspaces.CHAT)
                                BottomTab.MEDIA -> show(Workspaces.LIBRARY, "media")
                                BottomTab.ACTIVITY -> show(Workspaces.ACTIVITY)
                            }
                        },
                        onCreate = { if (!sentHomeForComputer()) { menuOpen = false; createOpen = true } },
                        activityCount = shell.runningJobs,
                    )
                }
            },
        ) { padding ->
            Box(Modifier.padding(padding).fillMaxSize()) {
                androidx.compose.runtime.CompositionLocalProvider(
                    com.guaardvark.mobile.ui.create.LocalFocusPromptOnce provides { focusPrompt.value.also { focusPrompt.value = false } },
                    // Adjust and Retry under any finished picture, video or sound open its create screen in Studio.
                    com.guaardvark.mobile.ui.gallery.LocalRemake provides com.guaardvark.mobile.ui.gallery.Remake { kind, prompt, go, doc ->
                        openStudio(if (kind == "video") "video-gen" else if (kind == "audio") "audio" else "image-gen", Routes.remake(kind, prompt, go, doc))
                    },
                ) {
                    AppNavHost(
                        nav,
                        showWorkspace = { ws, tab -> show(ws, tab) },
                        openStudio = ::openStudio,
                        openWork = ::openWork,
                        addKeyCurrent = { machine?.let { nav.navigate(Routes.machine(it.id)) } },
                        onPairConfirmAway = { pairConfirmIsAway = it },
                        onShowMessage = { msg -> scope.launch { snackbar.showSnackbar(msg) } },
                    )
                }
            }
        }
        CreateSheet(createOpen, onClose = { createOpen = false }, onPick = ::create)
    }
    // Composed only while open, so each registers after the NavHost's own handler and takes Back first.
    if (menuOpen) BackHandler { menuOpen = false }
    if (createOpen) BackHandler { createOpen = false }
    if (getOpen) com.guaardvark.mobile.ui.home.GetGuaardvarkDialog(onDismiss = { getOpen = false })
}

@Composable
internal fun screenTitle(route: String?, workspace: Workspace, pairConfirmIsAway: Boolean = false): String = when (route) {
    Routes.CHAT -> tr("navigation.items.chat")
    Routes.ADD -> stringResource(R.string.machine_add)
    Routes.PAIR -> stringResource(R.string.pair_scan)
    Routes.PAIR_CONFIRM -> stringResource(if (pairConfirmIsAway) R.string.pair_away_title else R.string.machine_add)
    Routes.MACHINES, Routes.MACHINE -> stringResource(R.string.machines_title)
    Routes.SETTINGS -> stringResource(R.string.app_settings)
    Routes.PROJECT -> tr("navigation.items.projects")
    Routes.WEBSITE -> tr("websites.detail.titleFallback")
    else -> when (workspace.id) {
        Workspaces.HOME -> stringResource(R.string.app_name)
        Workspaces.ACTIVITY -> tr("navigation.items.activity")
        else -> tr("navigation.workspaces.${workspace.id}")
    }
}

@Composable
private fun MachineSwitcher(
    machine: SavedMachine?,
    machines: List<SavedMachine>,
    statuses: Map<String, MachineStatusEntity>,
    /** The selected machine as it answers now; the saved statuses are from the last check. */
    liveReachable: Boolean?,
    onSelect: (String) -> Unit,
    onDetails: (String) -> Unit,
    onAdd: () -> Unit,
) {
    val m = machine ?: return
    var open by remember { mutableStateOf(false) }
    val label = stringResource(R.string.switch_machine)
    Box {
        IconButton(onClick = { open = true }, modifier = Modifier.semantics { contentDescription = label }) {
            StatusDot(liveReachable ?: statuses[m.id]?.reachable)
        }
        DropdownMenu(open, { open = false }) {
            machines.forEach { other ->
                DropdownMenuItem(
                    text = {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            StatusDot(if (other.id == m.id) liveReachable ?: statuses[other.id]?.reachable else statuses[other.id]?.reachable)
                            Spacer(Modifier.width(8.dp))
                            Column {
                                Text(other.name)
                                // Two entries can carry one name (the same computer by cable and by Wi-Fi): the address tells them apart.
                                other.addresses.firstOrNull()?.let {
                                    Text(it.host, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                        }
                    },
                    onClick = { open = false; onSelect(other.id) },
                )
            }
            HorizontalDivider()
            DropdownMenuItem(text = { Text(stringResource(R.string.machine_details)) }, onClick = { open = false; onDetails(m.id) })
            DropdownMenuItem(text = { Text(stringResource(R.string.machine_add)) }, onClick = { open = false; onAdd() })
        }
    }
}

private const val SECTION_MS = 100
private const val DEEP_MS = 200

@Composable
private fun AppNavHost(
    nav: NavHostController,
    showWorkspace: (String, String?) -> Unit,
    openStudio: (String, String) -> Unit,
    openWork: (String, String) -> Unit,
    addKeyCurrent: () -> Unit,
    onPairConfirmAway: (Boolean) -> Unit,
    onShowMessage: (String) -> Unit,
) {
    val awayAddedText = stringResource(R.string.pair_away_added)
    val connectedText = stringResource(R.string.connected_message)
    // A computer that just answered is ready to use: Home, with the first things to do, not its technical page.
    val connected = {
        onShowMessage(connectedText)
        nav.popBackStack(Routes.HOME, inclusive = false)
        Unit
    }
    val createNav = CreateNav(
        openMedia = { showWorkspace(Workspaces.LIBRARY, "media") },
        openActivity = { showWorkspace(Workspaces.ACTIVITY, "jobs") },
        openWeb = { path -> nav.navigate(Routes.webPath(path)) },
        addKey = addKeyCurrent,
    )
    // Short on purpose: a section change is a 100 ms fade, a deeper screen slides a quarter
    // of the width in 200 ms. The platform's default fade costs most of a second on every tap.
    NavHost(
        nav, startDestination = Routes.HOME,
        enterTransition = {
            if (targetState.destination.route in Routes.DEEP) {
                slideInHorizontally(tween(DEEP_MS, easing = FastOutSlowInEasing)) { it / 4 } + fadeIn(tween(DEEP_MS))
            } else fadeIn(tween(SECTION_MS))
        },
        exitTransition = { fadeOut(tween(if (targetState.destination.route in Routes.DEEP) DEEP_MS else SECTION_MS)) },
        popEnterTransition = { fadeIn(tween(if (initialState.destination.route in Routes.DEEP) DEEP_MS else SECTION_MS)) },
        popExitTransition = {
            if (initialState.destination.route in Routes.DEEP) {
                slideOutHorizontally(tween(DEEP_MS, easing = FastOutSlowInEasing)) { it / 4 } + fadeOut(tween(DEEP_MS))
            } else fadeOut(tween(SECTION_MS))
        },
    ) {
        composable(Routes.HOME) {
            HomeScreen(
                onAddMachine = { nav.navigate(Routes.ADD) },
                onAddKey = { nav.navigate(Routes.machine(it)) },
                onOpenMedia = { showWorkspace(Workspaces.LIBRARY, "media") },
                onOpenJobs = { showWorkspace(Workspaces.ACTIVITY, "jobs") },
                onStartChat = { nav.navigate(Routes.chat("new")) },
                onMakePicture = { showWorkspace(Workspaces.STUDIO, "image-gen") },
            )
        }
        composable(Routes.MACHINES) {
            MachinesScreen(onOpen = { nav.navigate(Routes.machine(it)) }, onAdd = { nav.navigate(Routes.ADD) })
        }
        composable(Routes.ADD) {
            AddMachineScreen(
                onSaved = { connected() },
                onScan = { nav.navigate(Routes.PAIR) },
            )
        }
        composable(Routes.PAIR_CONFIRM) {
            com.guaardvark.mobile.pair.PairConfirmScreen(
                onPaired = { connected() },
                onAwayAdded = { id ->
                    onShowMessage(awayAddedText)
                    nav.navigate(Routes.machine(id)) { popUpTo(Routes.HOME) }
                },
                onScanAgain = { nav.navigate(Routes.PAIR) { popUpTo(Routes.PAIR_CONFIRM) { inclusive = true } } },
                onCancel = { nav.popBackStack() },
                onAwayMode = onPairConfirmAway,
            )
        }
        composable(Routes.PAIR) {
            com.guaardvark.mobile.pair.PairScreen(
                onPaired = { connected() },
                onAwayAdded = { id ->
                    onShowMessage(awayAddedText)
                    nav.navigate(Routes.machine(id)) { popUpTo(Routes.HOME) }
                },
                // The scan is also opened from Approvals, where there is no address form to go back to.
                onTypeInstead = {
                    if (!nav.popBackStack(Routes.ADD, inclusive = false)) nav.navigate(Routes.ADD) { popUpTo(Routes.PAIR) { inclusive = true } }
                },
            )
        }
        composable(Routes.MACHINE, arguments = listOf(navArgument("id") { type = NavType.StringType })) {
            MachineDetailScreen(
                onOpenWeb = { nav.navigate(Routes.web("dashboard")) },
                onRemoved = { nav.popBackStack(Routes.HOME, inclusive = false) },
            )
        }
        composable(Routes.WEB, arguments = listOf(navArgument("page") { type = NavType.StringType })) { entry ->
            val page = WebPages.byId(entry.arguments?.getString("page") ?: "") ?: WebPages.all.first()
            WebPageScreen(
                path = page.path,
                onAddKey = { id -> nav.navigate(Routes.machine(id)) },
                onNoMachine = { nav.navigate(Routes.ADD) { popUpTo(Routes.HOME) } },
            )
        }
        composable(Routes.WEB_PATH, arguments = listOf(navArgument("path") { type = NavType.StringType; defaultValue = "/" })) { entry ->
            WebPageScreen(
                path = entry.arguments?.getString("path")?.takeIf { it.startsWith("/") } ?: "/",
                onAddKey = { id -> nav.navigate(Routes.machine(id)) },
                onNoMachine = { nav.navigate(Routes.ADD) { popUpTo(Routes.HOME) } },
            )
        }
        composable(Routes.SETTINGS) { AppSettingsScreen() }
        composable(Routes.CHATS) {
            ChatsScreen(onOpen = { nav.navigate(Routes.chat(it)) }, onAddKey = { nav.navigate(Routes.machine(it)) })
        }
        composable(
            Routes.CHAT,
            arguments = listOf(
                navArgument("session") { type = NavType.StringType },
                navArgument("prefill") { type = NavType.StringType; nullable = true; defaultValue = null },
                navArgument("plan") { type = NavType.BoolType; defaultValue = false },
            ),
        ) {
            ChatScreen(onAddKey = { nav.navigate(Routes.machine(it)) })
        }
        composable(Routes.VOICE) {
            ChatScreen(onAddKey = { nav.navigate(Routes.machine(it)) }, voiceMode = true)
        }
        composable(Routes.JOBS, arguments = listOf(navArgument("scope") { type = NavType.StringType })) {
            JobsScreen(onAddKey = { nav.navigate(Routes.machine(it)) }, showScopes = false, onOpen = { place ->
                when (place) {
                    com.guaardvark.mobile.ui.jobs.JobPlace.MEDIA -> showWorkspace(Workspaces.LIBRARY, "media")
                    com.guaardvark.mobile.ui.jobs.JobPlace.MODELS_3D -> showWorkspace(Workspaces.STUDIO, "image-to-3d")
                    com.guaardvark.mobile.ui.jobs.JobPlace.SELF_IMPROVEMENT -> nav.navigate(Routes.SELF_IMPROVEMENT)
                    com.guaardvark.mobile.ui.jobs.JobPlace.AUTORESEARCH -> nav.navigate(Routes.AUTORESEARCH)
                    com.guaardvark.mobile.ui.jobs.JobPlace.MUSIC_VIDEO -> nav.navigate(Routes.MUSIC_VIDEO)
                    com.guaardvark.mobile.ui.jobs.JobPlace.FILM_CREW -> nav.navigate(Routes.FILM_CREW)
                    com.guaardvark.mobile.ui.jobs.JobPlace.TRAINING -> nav.navigate(Routes.TRAINING)
                    com.guaardvark.mobile.ui.jobs.JobPlace.CAST -> nav.navigate(Routes.CAST)
                    com.guaardvark.mobile.ui.jobs.JobPlace.OUTREACH -> nav.navigate(Routes.OUTREACH)
                }
            })
        }
        composable(Routes.DOCUMENTS) {
            DocumentsScreen(onAddKey = { nav.navigate(Routes.machine(it)) }, onOpenWeb = { nav.navigate(Routes.web("files")) })
        }
        composable(Routes.PROJECTS) {
            ProjectsScreen(onOpen = { nav.navigate(Routes.project(it)) }, onAddKey = { nav.navigate(Routes.machine(it)) })
        }
        composable(Routes.PROJECT, arguments = listOf(navArgument("id") { type = NavType.StringType })) {
            ProjectDetailScreen(
                onAddKey = { nav.navigate(Routes.machine(it)) },
                onOpenWeb = { path -> nav.navigate(Routes.webPath(path)) },
                onDeleted = { nav.popBackStack() },
            )
        }
        composable(Routes.GALLERY) {
            GalleryScreen(
                onAddKey = { nav.navigate(Routes.machine(it)) },
                onOpenWeb = { nav.navigate(Routes.web("media")) },
                onUpscale = { id, name -> openStudio("upscaling", Routes.upscale(id, name)) },
                onMakeVideo = { id, name -> openStudio("video-gen", Routes.createVideo(id, name)) },
            )
        }
        val remakeArgs = listOf(
            navArgument("prompt") { type = NavType.StringType; nullable = true; defaultValue = null },
            navArgument("go") { type = NavType.StringType; nullable = true; defaultValue = null },
        )
        composable(Routes.CREATE_IMAGE, arguments = remakeArgs) { ImageCreateScreen(createNav) }
        composable(
            Routes.CREATE_VIDEO,
            arguments = listOf(
                navArgument("image") { type = NavType.StringType; nullable = true; defaultValue = null },
                navArgument("name") { type = NavType.StringType; nullable = true; defaultValue = null },
            ) + remakeArgs,
        ) { VideoCreateScreen(createNav) }
        composable(
            Routes.CREATE_SOUND,
            arguments = remakeArgs.take(1) + navArgument("doc") { type = NavType.StringType; nullable = true; defaultValue = null },
        ) { SoundCreateScreen(createNav) }
        composable(
            Routes.CREATE_UPSCALE,
            arguments = listOf(
                navArgument("doc") { type = NavType.StringType; nullable = true; defaultValue = null },
                navArgument("name") { type = NavType.StringType; nullable = true; defaultValue = null },
            ),
        ) { UpscaleScreen(createNav) }
        composable(
            Routes.CREATE_3D,
            arguments = listOf(navArgument("cast") { type = NavType.StringType; nullable = true; defaultValue = null }),
        ) { ImageTo3dScreen(createNav) }
        composable(Routes.AGENT) { AgentScreen(onAddKey = { nav.navigate(Routes.machine(it)) }) }
        val directorNav = com.guaardvark.mobile.ui.directors.DirectorNav(openWeb = { nav.navigate(Routes.webPath(it)) }, addKey = addKeyCurrent)
        composable(Routes.FILM_CREW) { com.guaardvark.mobile.ui.directors.FilmCrewScreen(directorNav) }
        composable(Routes.MUSIC_VIDEO) { com.guaardvark.mobile.ui.directors.MusicVideoScreen(directorNav) }
        composable(Routes.INFOGRAPHIC) {
            com.guaardvark.mobile.ui.infographic.InfographicScreen(com.guaardvark.mobile.ui.infographic.InfographicNav(openWeb = { nav.navigate(Routes.webPath(it)) }, addKey = addKeyCurrent))
        }
        val castNav = com.guaardvark.mobile.ui.cast.CastNav(
            openWeb = { nav.navigate(Routes.webPath(it)) },
            addKey = addKeyCurrent,
            make3d = { cast -> openStudio("image-to-3d", Routes.create3d(cast)) },
            openStudioTab = { id -> com.guaardvark.mobile.ui.nav.WebPages.byId(id)?.nativeRoute?.let { openStudio(id, it) } },
        )
        composable(Routes.CAST) { com.guaardvark.mobile.ui.cast.CastScreen(castNav) }
        val editorNav = com.guaardvark.mobile.ui.editor.EditorNav(
            openWeb = { nav.navigate(Routes.webPath(it)) }, addKey = addKeyCurrent, upscale = { doc, name -> nav.navigate(Routes.upscale(doc, name)) },
        )
        composable(Routes.VIDEO_TEXT) { com.guaardvark.mobile.ui.editor.VideoTextScreen(editorNav) }
        composable(Routes.VIDEO_EDITOR) { com.guaardvark.mobile.ui.editor.VideoEditorScreen(editorNav) }
        composable(Routes.NOTES) { com.guaardvark.mobile.ui.notes.NotesScreen(onAddKey = addKeyCurrent) }
        composable(Routes.SWARM) { com.guaardvark.mobile.ui.work.WorkScreen(com.guaardvark.mobile.ui.work.WorkKind.SWARM, { nav.navigate(Routes.webPath(it)) }, addKeyCurrent) }
        composable(Routes.TRAINING) { com.guaardvark.mobile.ui.work.WorkScreen(com.guaardvark.mobile.ui.work.WorkKind.TRAINING, { nav.navigate(Routes.webPath(it)) }, addKeyCurrent) }
        composable(Routes.PLUGINS) { com.guaardvark.mobile.ui.plugins.PluginsScreen(onAddKey = { nav.navigate(Routes.machine(it)) }) }
        composable(Routes.CONNECTIONS) {
            com.guaardvark.mobile.ui.system.ConnectionsScreen(
                onAddKey = { nav.navigate(Routes.machine(it)) },
                onOpenApprovals = { showWorkspace(Workspaces.ACTIVITY, "approvals") },
            )
        }
        composable(Routes.SYSTEM_DASHBOARD) {
            com.guaardvark.mobile.ui.system.DashboardScreen(
                onAddKey = { nav.navigate(Routes.machine(it)) },
                onOpenMetrics = { showWorkspace("system", "system-metrics") },
                onOpenWeb = { nav.navigate(Routes.webPath(it)) },
                onOpenSelfImprovement = { showWorkspace("code", "self-improvement") },
            )
        }
        val codeNav = com.guaardvark.mobile.ui.code.CodeNav(
            openWeb = { nav.navigate(Routes.webPath(it)) },
            addKey = addKeyCurrent,
            openSystemMap = { showWorkspace("code", "system-map") },
            openApprovals = { showWorkspace(Workspaces.ACTIVITY, "approvals") },
            openSelfImprovement = { showWorkspace("code", "self-improvement") },
            openChat = { prefill, plan -> nav.navigate(Routes.chat("new", prefill, plan)) },
        )
        composable(Routes.SELF_IMPROVEMENT) { com.guaardvark.mobile.ui.code.SelfImprovementScreen(codeNav) }
        composable(Routes.CODE_EDITOR) { com.guaardvark.mobile.ui.code.CodeEditorScreen(codeNav) }
        composable(Routes.SYSTEM_MAP) { com.guaardvark.mobile.ui.code.SystemMapScreen(codeNav) }
        composable(Routes.AUTORESEARCH) { com.guaardvark.mobile.ui.code.AutoresearchScreen(codeNav) }
        composable(Routes.MACHINE_SETTINGS) {
            com.guaardvark.mobile.ui.msettings.MachineSettingsScreen(
                com.guaardvark.mobile.ui.msettings.SettingsNav(
                    openWeb = { nav.navigate(Routes.webPath(it)) },
                    addKey = addKeyCurrent,
                    openAppSettings = { nav.navigate(Routes.SETTINGS) },
                    openVoice = { showWorkspace(Workspaces.CHAT, "voice-chat") },
                    openStatus = { showWorkspace("system", "system-metrics") },
                    openDashboard = { showWorkspace("system", "dev-tools") },
                    openPlugins = { showWorkspace("system", "plugins") },
                ),
            )
        }
        composable(Routes.BULK_IMPORT) {
            com.guaardvark.mobile.ui.library.BulkImportScreen(
                onAddKey = { nav.navigate(Routes.machine(it)) },
                onOpenFiles = { showWorkspace(Workspaces.LIBRARY, "files") },
            )
        }
        val websitesNav = com.guaardvark.mobile.ui.workpages.WebsitesNav(
            openWebsite = { nav.navigate(Routes.website(it)) },
            openWpPages = { openWork("wordpress-pages", Routes.wordpressPages(it)) },
            addKey = { nav.navigate(Routes.machine(it)) },
            openWeb = { nav.navigate(Routes.webPath(it)) },
        )
        composable(Routes.WEBSITES) { com.guaardvark.mobile.ui.workpages.WebsitesScreen(websitesNav) }
        composable(Routes.WEBSITE, arguments = listOf(navArgument("id") { type = NavType.StringType })) {
            com.guaardvark.mobile.ui.workpages.WebsiteDetailScreen(websitesNav, onDeleted = { nav.popBackStack() })
        }
        composable(Routes.WORDPRESS_PAGES, arguments = listOf(navArgument("site") { type = NavType.StringType; nullable = true; defaultValue = null })) {
            com.guaardvark.mobile.ui.workpages.WordPressPagesScreen(onAddKey = { nav.navigate(Routes.machine(it)) })
        }
        composable(Routes.OUTREACH) {
            com.guaardvark.mobile.ui.workpages.OutreachScreen(
                onAddKey = { nav.navigate(Routes.machine(it)) },
                onOpenApprovals = { showWorkspace(Workspaces.ACTIVITY, "approvals") },
                onOpenJobs = { showWorkspace(Workspaces.ACTIVITY, "jobs") },
                onOpenWeb = { nav.navigate(Routes.webPath(it)) },
            )
        }
        composable(Routes.SOCIAL_POSTS, arguments = listOf(navArgument("connection") { type = NavType.StringType; nullable = true; defaultValue = null })) {
            com.guaardvark.mobile.ui.workpages.SocialPostsScreen(
                com.guaardvark.mobile.ui.workpages.SocialPostsNav(
                    openAccounts = { showWorkspace("work", "social-accounts") },
                    openApprovals = { showWorkspace(Workspaces.ACTIVITY, "approvals") },
                    openWeb = { nav.navigate(Routes.webPath(it)) },
                    addKey = { nav.navigate(Routes.machine(it)) },
                ),
            )
        }
        composable(Routes.SOCIAL_ACCOUNTS) {
            com.guaardvark.mobile.ui.workpages.SocialAccountsScreen(
                onAddKey = { nav.navigate(Routes.machine(it)) },
                onOpenPosts = { openWork("social-posts", Routes.socialPosts(it)) },
                onOpenApprovals = { showWorkspace(Workspaces.ACTIVITY, "approvals") },
                onOpenConnections = { showWorkspace("system", "connections") },
            )
        }
        composable(Routes.WORDPRESS_SITES) {
            com.guaardvark.mobile.ui.workpages.WordPressSitesScreen(onOpenPages = websitesNav.openWpPages, onAddKey = { nav.navigate(Routes.machine(it)) })
        }
        composable(Routes.CLIENTS) { com.guaardvark.mobile.ui.workpages.ClientsScreen(onAddKey = { nav.navigate(Routes.machine(it)) }) }
        composable(Routes.CSVGEN) { com.guaardvark.mobile.ui.csvgen.CsvGenScreen(onAddKey = { nav.navigate(Routes.machine(it)) }) }
        composable(Routes.AGENTS) { com.guaardvark.mobile.ui.agents.AgentsScreen(onAddKey = { nav.navigate(Routes.machine(it)) }) }
        composable(Routes.AGENT_TOOLS) { com.guaardvark.mobile.ui.agents.ToolsScreen(onAddKey = { nav.navigate(Routes.machine(it)) }) }
        composable(Routes.MCP_SERVERS) { com.guaardvark.mobile.ui.agents.McpScreen(onAddKey = { nav.navigate(Routes.machine(it)) }) }
        composable(Routes.RULES) { com.guaardvark.mobile.ui.agents.RulesScreen(onAddKey = { nav.navigate(Routes.machine(it)) }) }
        composable(Routes.FILE_GEN) {
            com.guaardvark.mobile.ui.agents.FileGenScreen(onAddKey = { nav.navigate(Routes.machine(it)) }, onOpenJobs = { showWorkspace(Workspaces.ACTIVITY, "jobs") })
        }
        composable(Routes.AGENT_MEMORY) { com.guaardvark.mobile.ui.agents.AgentMemoryScreen(onAddKey = { nav.navigate(Routes.machine(it)) }) }
        composable(Routes.STATUS) { StatusScreen(onAddKey = { nav.navigate(Routes.machine(it)) }) }
        composable(Routes.APPROVALS) {
            ApprovalsScreen(
                onOpenWeb = { nav.navigate(Routes.web("approvals")) }, onAddKey = { nav.navigate(Routes.machine(it)) },
                onPair = { nav.navigate(Routes.PAIR) },
            )
        }
    }
}

/** Stays under the title on every screen while the demo is the current machine. */
@Composable
private fun DemoBar(onGet: () -> Unit, onLeave: () -> Unit) {
    androidx.compose.foundation.layout.Row(
        Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.tertiaryContainer).padding(start = 12.dp).testTag("demoBar"),
        verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
    ) {
        com.guaardvark.mobile.ui.machines.DemoChip()
        androidx.compose.material3.Text(
            stringResource(R.string.demo_bar_text), Modifier.weight(1f).padding(horizontal = 10.dp),
            color = MaterialTheme.colorScheme.onTertiaryContainer, style = MaterialTheme.typography.bodySmall, maxLines = 2,
        )
        androidx.compose.material3.TextButton(onClick = onGet, modifier = Modifier.testTag("getFromDemoBar")) {
            androidx.compose.material3.Text(stringResource(R.string.get_title))
        }
        androidx.compose.material3.TextButton(onClick = onLeave, modifier = Modifier.testTag("leaveDemoBar")) {
            androidx.compose.material3.Text(stringResource(R.string.demo_bar_leave))
        }
    }
}
