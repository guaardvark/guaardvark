package com.guaardvark.mobile.ui.shell

import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.AccountTree
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.outlined.ChatBubbleOutline
import androidx.compose.material.icons.outlined.Code
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.outlined.Home
import androidx.compose.material.icons.outlined.Movie
import androidx.compose.material.icons.outlined.Notifications
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material.icons.outlined.SmartToy
import androidx.compose.material.icons.outlined.WorkOutline
import androidx.compose.ui.graphics.vector.ImageVector
import com.guaardvark.mobile.ui.Routes
import com.guaardvark.mobile.ui.nav.WebPages

/** One item of a workspace's top menu. */
data class ShellTab(val id: String, val route: String, val labelKey: String?, val fallback: String)

/** A section of the app: what the logo menu lists, and the top menu it shows. */
data class Workspace(val id: String, val icon: ImageVector, val tabs: List<ShellTab>, private val landingId: String? = null) {
    /** The tab the logo menu opens: a native screen where the first tab is still the web UI. */
    val landing: ShellTab get() = tabs.firstOrNull { it.id == landingId } ?: tabs.first()
}

/**
 * The web UI's workspaces and the tools in each (WORKSPACES and CORE_NAV_CATALOG in
 * frontend/src/config/navCatalog.jsx), so the top menu matches what the web UI calls
 * things. A tool with no native screen yet opens in the WebView.
 */
object Workspaces {
    const val HOME = "home"
    const val CHAT = "chat"
    const val LIBRARY = "library"
    const val AGENTS = "agents"
    const val STUDIO = "studio"

    /** Reached from the bottom bar, not the logo menu. */
    const val ACTIVITY = "activity"

    private fun page(id: String): ShellTab {
        val p = requireNotNull(WebPages.byId(id)) { "no web page $id" }
        return ShellTab(id, p.nativeRoute ?: Routes.web(id), p.labelKey, p.fallbackLabel)
    }

    private fun pages(vararg ids: String) = ids.map(::page)

    private val dashboard = ShellTab("dashboard", Routes.HOME, "navigation.items.dashboard", "Dashboard")
    private val agentScreen = ShellTab("agent-screen", Routes.AGENT, "navigation.items.agent-screen", "Agent Screen")
    private val systemMetrics = ShellTab("system-metrics", Routes.STATUS, "navigation.items.system-metrics", "System Metrics")

    /** In the logo menu's order. */
    val menu: List<Workspace> = listOf(
        Workspace(HOME, Icons.Outlined.Home, listOf(dashboard) + pages("notes")),
        Workspace(CHAT, Icons.Outlined.ChatBubbleOutline, pages("chat", "voice-chat")),
        Workspace(
            STUDIO, Icons.Outlined.Movie,
            pages("video-gen", "image-gen", "image-edit", "image-to-3d", "infographic", "upscaling", "audio", "video-editor", "video-text", "film-crew", "cast", "music-video", "long-take", "video-gif", "varkvid"),
        ),
        Workspace(LIBRARY, Icons.Outlined.Folder, pages("files", "media", "csvgen", "upload", "bulk-import")),
        Workspace("code", Icons.Outlined.Code, pages("code-editor", "swarm", "system-map", "self-improvement"), landingId = "swarm"),
        Workspace(
            "work", Icons.Outlined.WorkOutline,
            pages("clients", "projects", "websites", "wordpress-sites", "wordpress-pages", "social-accounts", "social-posts", "jobs", "activity", "outreach"),
            landingId = "projects",
        ),
        Workspace(
            AGENTS, Icons.Outlined.SmartToy,
            listOf(page("agents"), agentScreen) + pages("agent-memory", "agent-tools", "mcp-servers", "training", "autoresearch", "filegen", "approvals", "rules"),
        ),
        Workspace("system", Icons.Outlined.Settings, listOf(page("settings"), systemMetrics) + pages("plugins", "connections", "dev-tools"), landingId = "system-metrics"),
    )

    private val activity = Workspace(ACTIVITY, Icons.Outlined.Notifications, pages("jobs", "activity", "approvals"))

    fun byId(id: String): Workspace = menu.firstOrNull { it.id == id } ?: activity.takeIf { id == ACTIVITY } ?: menu.first()
}
