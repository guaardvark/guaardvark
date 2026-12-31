package com.guaardvark.mobile.ui.nav

/**
 * Every page of the web UI (frontend/src/App.jsx routes, grouped as
 * frontend/src/config/navCatalog.jsx groups them), for the drawer. [labelKey] is
 * the web UI's own translation key where it has one; [nativeRoute] names the
 * native screen that covers the page, null while it opens in the WebView.
 * PARITY.md lists the same pages with their plans.
 */
data class WebPage(
    val id: String,
    val path: String,
    val group: String,
    val labelKey: String?,
    val fallbackLabel: String,
    val nativeRoute: String? = null,
)

object WebPages {
    /** navigation.groups.<id> in the web UI's translations. */
    val groups = listOf("Main", "Studio", "Work", "Code", "Agents", "System")

    private fun p(id: String, path: String, group: String, label: String, key: String? = "navigation.items.$id") =
        WebPage(id, path, group, key, label)

    val all: List<WebPage> = listOf(
        p("dashboard", "/dashboard", "Main", "Dashboard"),
        p("chat", "/chat", "Main", "Chat").copy(nativeRoute = "chats"),
        p("files", "/documents", "Main", "Files").copy(nativeRoute = "documents"),
        p("media", "/images", "Main", "Media").copy(nativeRoute = "gallery"),
        p("notes", "/notes", "Main", "Notes").copy(nativeRoute = "notes"),
        p("voice-chat", "/voice-chat", "Main", "Voice", key = "common.voice").copy(nativeRoute = "voice"),
        p("upload", "/upload", "Main", "Upload").copy(nativeRoute = "documents"),
        p("bulk-import", "/documents/bulk-import", "Main", "Bulk Import").copy(nativeRoute = "bulk-import"),
        p("code-editor", "/code-editor", "Code", "Code Editor").copy(nativeRoute = "code-editor"),
        p("swarm", "/swarm", "Code", "Swarm").copy(nativeRoute = "swarm"),
        p("system-map", "/system-map", "Code", "System Map").copy(nativeRoute = "system-map"),
        p("self-improvement", "/self-improvement", "Code", "Self-improvement").copy(nativeRoute = "self-improvement"),
        p("film-crew", "/film-crew", "Studio", "Film Crew").copy(nativeRoute = "film-crew"),
        p("cast", "/cast", "Studio", "Cast & LoRA").copy(nativeRoute = "cast"),
        p("music-video", "/music-video", "Studio", "Music Video").copy(nativeRoute = "music-video"),
        p("video-editor", "/video-editor", "Studio", "Video Editor").copy(nativeRoute = "video-editor"),
        p("video-gen", "/video", "Studio", "Video Gen").copy(nativeRoute = "create/video"),
        p("image-gen", "/batch-images", "Studio", "Image Gen").copy(nativeRoute = "create/image"),
        p("infographic", "/infographic", "Studio", "Infographic").copy(nativeRoute = "infographic"),
        p("upscaling", "/upscaling", "Studio", "Upscaling").copy(nativeRoute = "create/upscale"),
        p("audio", "/audio", "Studio", "Audio Studio").copy(nativeRoute = "create/sound"),
        p("video-text", "/video-text-overlay", "Studio", "Video Text").copy(nativeRoute = "video-text"),
        p("image-edit", "/image-edit", "Studio", "Image Edit"),
        p("varkvid", "/varkvid", "Studio", "VarkVid"),
        p("long-take", "/long-take", "Studio", "Long Take"),
        p("video-gif", "/video-to-gif", "Studio", "Video to GIF"),
        p("image-to-3d", "/image-to-3d", "Studio", "3D").copy(nativeRoute = "create/3d"),
        p("clients", "/clients", "Work", "Clients").copy(nativeRoute = "clients"),
        p("projects", "/projects", "Work", "Projects").copy(nativeRoute = "projects"),
        p("websites", "/websites", "Work", "Websites").copy(nativeRoute = "websites"),
        p("jobs", "/tasks", "Work", "Jobs").copy(nativeRoute = "jobs/jobs"),
        p("activity", "/activity", "Work", "Activity").copy(nativeRoute = "jobs/activity"),
        p("outreach", "/outreach", "Work", "Outreach").copy(nativeRoute = "outreach"),
        p("social-accounts", "/social/accounts", "Work", "Social Accounts", key = "social.accounts.title").copy(nativeRoute = "social-accounts"),
        p("social-posts", "/social/posts", "Work", "Social Posts", key = "social.posts.title").copy(nativeRoute = "social-posts"),
        p("wordpress-sites", "/websites/wordpress", "Work", "WordPress Sites", key = "wordpress.sites.title").copy(nativeRoute = "wordpress-sites"),
        p("wordpress-pages", "/websites/wordpress/pages", "Work", "WordPress Pages", key = "wordpress.pages.title").copy(nativeRoute = "wordpress-pages"),
        p("rules", "/rules", "Agents", "Rules & Prompts").copy(nativeRoute = "rules"),
        p("agent-tools", "/tools", "Agents", "Agent Tools").copy(nativeRoute = "agent-tools"),
        p("agents", "/agents", "Agents", "Agents").copy(nativeRoute = "agents"),
        p("agent-memory", "/agents/memory", "Agents", "Agent Memory").copy(nativeRoute = "agent-memory"),
        p("mcp-servers", "/agents/mcp", "Agents", "MCP Servers", key = "mcp.title").copy(nativeRoute = "mcp-servers"),
        p("agent-screen", "/agent-screen", "Agents", "Agent Screen"),
        p("filegen", "/file-generation", "Work", "FileGen").copy(nativeRoute = "filegen"),
        p("csvgen", "/content-library", "Work", "CSVGen").copy(nativeRoute = "csvgen"),
        p("autoresearch", "/autoresearch", "Agents", "Autoresearch").copy(nativeRoute = "autoresearch"),
        p("plugins", "/plugins", "System", "Plugins").copy(nativeRoute = "plugins"),
        p("connections", "/connections", "System", "Connections").copy(nativeRoute = "connections"),
        p("remote-access", "/remote-access", "System", "Remote Access", key = "remoteAccess.title"),
        p("approvals", "/approvals", "Agents", "Approvals").copy(nativeRoute = "approvals"),
        p("training", "/training", "System", "Training").copy(nativeRoute = "training"),
        p("dev-tools", "/dev-tools", "System", "System Dashboard").copy(nativeRoute = "system-dashboard"),
        p("settings", "/settings", "System", "Settings").copy(nativeRoute = "machine-settings"),
        p("progress-test", "/progress-test", "System", "Progress test", key = null),
    )

    fun byId(id: String): WebPage? = all.firstOrNull { it.id == id }
}
