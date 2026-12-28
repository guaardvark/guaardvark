package com.guaardvark.mobile.ui

import com.guaardvark.mobile.ui.nav.WebPages
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * Every route in the web UI's App.jsx is reachable from the drawer: a listed
 * page, the page a listed path redirects to, or a detail page (":param") opened
 * from its list page inside the WebView. A route that only redirects (an old
 * address kept for links) is reached through the page it lands on.
 */
class WebPagesParityTest {
    private val appJsx = generateSequence(File("").absoluteFile) { it.parentFile }
        .map { File(it, "frontend/src/App.jsx") }
        .first { it.isFile }

    @Test fun everyRouteIsReachable() {
        val source = appJsx.readText()
        val routes = Regex("""path="([^"]+)"(?!\s*element=\{\s*<(?:Navigate|RedirectKeepingQuery)\b)""")
            .findAll(source).map { it.groupValues[1] }.toSet()
        val listed = WebPages.all.map { it.path }.toSet()
        // <Route path="/old" element={<Navigate to="/new?x=1" />} />: a drawer entry for /old lands on /new.
        val redirects = Regex("""path="([^"]+)"\s+element=\{<\w+\s+to="([^"?]+)""").findAll(source)
            .associate { it.groupValues[1] to it.groupValues[2] }
        val reached = listed + listed.mapNotNull(redirects::get)
        val missing = routes.filterNot { it in reached || it.contains(':') || it == "*" || it == "/" }
        assertTrue("App.jsx routes missing from the drawer: $missing", missing.isEmpty())
        assertTrue(routes.size > 40)
        // The pages that render on the machine are in the Studio menu, not only in the list.
        val studio = com.guaardvark.mobile.ui.shell.Workspaces.byId(com.guaardvark.mobile.ui.shell.Workspaces.STUDIO).tabs.map { it.id }
        assertTrue(studio.containsAll(listOf("varkvid", "long-take", "video-gif", "image-edit", "image-to-3d")))
    }

    @Test fun idsAreUnique() {
        assertTrue(WebPages.all.map { it.id }.toSet().size == WebPages.all.size)
    }
}
