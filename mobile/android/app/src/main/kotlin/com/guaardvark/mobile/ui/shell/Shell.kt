package com.guaardvark.mobile.ui.shell

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectVerticalDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.ChatBubble
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Notifications
import androidx.compose.material.icons.filled.PhotoLibrary
import androidx.compose.material.icons.outlined.ChatBubbleOutline
import androidx.compose.material.icons.outlined.Computer
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material.icons.outlined.Home
import androidx.compose.material.icons.outlined.Image
import androidx.compose.material.icons.outlined.Language
import androidx.compose.material.icons.outlined.MusicNote
import androidx.compose.material.icons.outlined.Notifications
import androidx.compose.material.icons.outlined.PhotoLibrary
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material.icons.outlined.Task
import androidx.compose.material.icons.outlined.Videocam
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import com.guaardvark.mobile.ui.theme.GxAccent
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.isTraversalGroup
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.traversalIndex
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.ui.machines.StatusDot
import kotlinx.coroutines.launch

private val MenuWidth = 300.dp
private const val MenuOpenMs = 170
private const val MenuCloseMs = 140
private val Scrim = Color(0x99000000)

@Composable
private fun Hairline() = HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)

@Composable
fun GxLogo(size: Dp, modifier: Modifier = Modifier) {
    Image(
        painterResource(R.drawable.gx_logo), null,
        modifier.size(size).clip(CircleShape).background(MaterialTheme.colorScheme.surfaceContainerHigh),
    )
}

/** The logo opens the menu; a screen deeper than the bars shows a back arrow instead. */
@Composable
fun ShellTopBar(title: String, onBack: (() -> Unit)?, onMenu: () -> Unit, trailing: @Composable () -> Unit) {
    val menuLabel = tr("navigation.toggleDrawer")
    val backLabel = stringResource(R.string.back)
    Row(
        Modifier.fillMaxWidth().statusBarsPadding().heightIn(min = 52.dp).padding(horizontal = 6.dp)
            .semantics { isTraversalGroup = true; traversalIndex = -1f },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) {
            if (onBack != null) {
                IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, backLabel) }
            } else {
                Box(
                    Modifier.size(48.dp).clip(CircleShape).clickable(role = Role.Button, onClick = onMenu)
                        .semantics { contentDescription = menuLabel }.testTag("logoMenu"),
                    contentAlignment = Alignment.Center,
                ) { GxLogo(34.dp) }
            }
        }
        // A long title (a sentence-like one, or a long translation) wraps to two smaller lines instead of being cut.
        val long = title.length > 22
        Text(
            title, Modifier.weight(1f).semantics { heading() }, textAlign = TextAlign.Center, maxLines = if (long) 2 else 1, overflow = TextOverflow.Ellipsis,
            style = androidx.compose.ui.text.TextStyle(
                brush = GxAccent.brush(), fontWeight = FontWeight.Bold, letterSpacing = 0.3.sp,
                fontSize = if (long) 15.sp else 18.sp, lineHeight = if (long) 18.sp else 22.sp,
            ),
        )
        Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) { trailing() }
    }
}

/** The current workspace's menu: shared evenly when a few fit, otherwise a strip that scrolls. */
@Composable
fun ShellTopTabs(tabs: List<ShellTab>, selected: String, onSelect: (ShellTab) -> Unit) {
    if (tabs.size < 2) {
        Hairline()
        return
    }
    if (tabs.size <= 3) {
        Row(Modifier.fillMaxWidth().height(IntrinsicSize.Min).heightIn(min = 48.dp).selectableGroup()) {
            tabs.forEach { TabCell(it, it.id == selected, { onSelect(it) }, Modifier.weight(1f)) }
        }
    } else {
        val strip = rememberLazyListState()
        LaunchedEffect(selected) {
            val i = tabs.indexOfFirst { it.id == selected }
            if (i >= 0) strip.animateScrollToItem((i - 1).coerceAtLeast(0))
        }
        LazyRow(Modifier.fillMaxWidth().heightIn(min = 48.dp).selectableGroup(), state = strip) {
            itemsIndexed(tabs, key = { _, t -> t.id }) { _, t ->
                TabCell(t, t.id == selected, { onSelect(t) }, Modifier.padding(horizontal = 4.dp))
            }
        }
    }
    Hairline()
}

@Composable
fun tabLabel(tab: ShellTab): String =
    tab.labelKey?.let { tr(it) }?.takeIf { it != tab.labelKey } ?: tab.fallback

@Composable
private fun TabCell(tab: ShellTab, selected: Boolean, onClick: () -> Unit, modifier: Modifier) {
    val colors = MaterialTheme.colorScheme
    Box(
        modifier.heightIn(min = 48.dp).selectable(selected = selected, role = Role.Tab, onClick = onClick).padding(horizontal = 10.dp).testTag("tab-${tab.id}"),
        contentAlignment = Alignment.BottomCenter,
    ) {
        Column(Modifier.width(IntrinsicSize.Max), horizontalAlignment = Alignment.CenterHorizontally) {
            // A tool with no native screen yet opens the web UI: a small globe says so before the tap.
            val web = tab.route.startsWith("web/")
            Row(
                Modifier.heightIn(min = 45.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                Text(
                    tabLabel(tab), maxLines = 1, fontSize = 15.sp,
                    fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                    color = if (selected) colors.onSurface else colors.onSurfaceVariant,
                )
                if (web) Icon(Icons.Outlined.Language, stringResource(R.string.tab_opens_web), Modifier.size(13.dp), tint = colors.onSurfaceVariant)
            }
            Box(
                Modifier.fillMaxWidth().height(3.dp).then(
                    if (selected) Modifier.background(GxAccent.brush(), RoundedCornerShape(2.dp)) else Modifier,
                ),
            )
        }
    }
}

enum class BottomTab { HOME, CHAT, MEDIA, ACTIVITY }

/** Four sections and, in the middle, the Plus that starts something new. */
@Composable
fun ShellBottomBar(selected: BottomTab?, onSelect: (BottomTab) -> Unit, onCreate: () -> Unit, activityCount: Int = 0) {
    val colors = MaterialTheme.colorScheme
    val haptics = LocalHapticFeedback.current
    val createLabel = tr("dialogs.shared.create")
    Column(Modifier.background(colors.background).semantics { isTraversalGroup = true; traversalIndex = 1f }) {
        Hairline()
        Row(Modifier.fillMaxWidth().navigationBarsPadding().height(56.dp).selectableGroup(), verticalAlignment = Alignment.CenterVertically) {
            BarButton(BottomTab.HOME, selected, Icons.Filled.Home, Icons.Outlined.Home, "navigation.workspaces.home", onSelect)
            BarButton(BottomTab.CHAT, selected, Icons.Filled.ChatBubble, Icons.Outlined.ChatBubbleOutline, "navigation.items.chat", onSelect)
            Box(Modifier.weight(1f), contentAlignment = Alignment.Center) {
                // The one lit control on the screen: the accent sweep, with its own colour as the glow under it.
                Box(
                    Modifier.size(50.dp)
                        .shadow(14.dp, CircleShape, clip = false, ambientColor = colors.primary, spotColor = colors.primary)
                        .clip(CircleShape).background(GxAccent.brush())
                        .clickable(role = Role.Button) { haptics.performHapticFeedback(HapticFeedbackType.ContextClick); onCreate() }
                        .semantics { contentDescription = createLabel }.testTag("create"),
                    contentAlignment = Alignment.Center,
                ) { Icon(Icons.Filled.Add, null, Modifier.size(28.dp), tint = colors.onPrimary) }
            }
            BarButton(BottomTab.MEDIA, selected, Icons.Filled.PhotoLibrary, Icons.Outlined.PhotoLibrary, "navigation.items.media", onSelect)
            BarButton(BottomTab.ACTIVITY, selected, Icons.Filled.Notifications, Icons.Outlined.Notifications, "navigation.items.activity", onSelect, activityCount)
        }
    }
}

@Composable
private fun RowScope.BarButton(
    tab: BottomTab,
    selected: BottomTab?,
    on: ImageVector,
    off: ImageVector,
    labelKey: String,
    onSelect: (BottomTab) -> Unit,
    /** Shown as a number on the icon when above zero. */
    count: Int = 0,
) {
    val active = tab == selected
    val name = tr(labelKey)
    val text = if (count > 0) pluralStringResource(R.plurals.bar_running, count, name, count) else name
    Box(
        Modifier.weight(1f).fillMaxHeight().selectable(selected = active, role = Role.Tab) { onSelect(tab) }
            .semantics { contentDescription = text }.testTag("bar-${tab.name}"),
        contentAlignment = Alignment.Center,
    ) {
        BadgedBox(badge = {
            if (count > 0) Badge(containerColor = MaterialTheme.colorScheme.primary, contentColor = MaterialTheme.colorScheme.onPrimary) {
                Text(if (count > 99) "99+" else count.toString(), Modifier.clearAndSetSemantics { })
            }
        }) {
            Icon(
                if (active) on else off, null, Modifier.size(26.dp),
                tint = if (active) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

/**
 * The logo menu. It stays composed and only moves, so it has nothing to build when it
 * opens, and it opens faster than the platform drawer's animation. Only the logo opens
 * it; a drag closes it.
 */
@Composable
fun FastDrawer(open: Boolean, onClose: () -> Unit, drawer: @Composable () -> Unit, content: @Composable () -> Unit) {
    val widthPx = with(LocalDensity.current) { MenuWidth.toPx() }
    val shown = remember { Animatable(0f) }
    val scope = rememberCoroutineScope()
    val visible by remember { derivedStateOf { shown.value > 0f } }
    LaunchedEffect(open) {
        shown.animateTo(if (open) 1f else 0f, tween(if (open) MenuOpenMs else MenuCloseMs, easing = FastOutSlowInEasing))
    }
    Box(Modifier.fillMaxSize()) {
        content()
        if (visible) {
            Box(
                Modifier.fillMaxSize().graphicsLayer { alpha = shown.value }.background(Scrim)
                    .pointerInput(Unit) { detectTapGestures { onClose() } },
            )
        }
        Box(
            Modifier.fillMaxHeight().width(MenuWidth)
                .graphicsLayer { translationX = -widthPx * (1f - shown.value) }
                .background(MaterialTheme.colorScheme.background)
                .then(if (open) Modifier else Modifier.clearAndSetSemantics {})
                .pointerInput(Unit) {
                    detectHorizontalDragGestures(
                        onDragEnd = {
                            if (shown.value < 0.75f) onClose()
                            else scope.launch { shown.animateTo(1f, tween(100)) }
                        },
                        onHorizontalDrag = { _, dx ->
                            scope.launch { shown.snapTo((shown.value + dx / widthPx).coerceIn(0f, 1f)) }
                        },
                    )
                },
        ) { drawer() }
    }
}

@Composable
fun ShellMenu(
    machineName: String?,
    reachable: Boolean?,
    selected: String,
    onWorkspace: (Workspace) -> Unit,
    onMachines: () -> Unit,
    onSettings: () -> Unit,
) {
    val colors = MaterialTheme.colorScheme
    Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().verticalScroll(rememberScrollState())) {
        Column(Modifier.padding(horizontal = 20.dp, vertical = 14.dp)) {
            GxLogo(52.dp)
            Spacer(Modifier.height(10.dp))
            Text(stringResource(R.string.app_name), fontWeight = FontWeight.Bold, fontSize = 20.sp)
            if (machineName != null) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    StatusDot(reachable)
                    Spacer(Modifier.width(6.dp))
                    Text(machineName, color = colors.onSurfaceVariant, fontSize = 14.sp)
                }
            }
        }
        Hairline()
        Spacer(Modifier.height(4.dp))
        Workspaces.menu.forEach { ws ->
            val active = ws.id == selected
            MenuRow(ws.icon, tr("navigation.workspaces.${ws.id}"), active, Modifier.testTag("workspace-${ws.id}")) { onWorkspace(ws) }
        }
        Spacer(Modifier.height(4.dp))
        Hairline()
        Spacer(Modifier.height(4.dp))
        MenuRow(Icons.Outlined.Computer, stringResource(R.string.machines_title), false, Modifier, small = true, onClick = onMachines)
        MenuRow(Icons.Outlined.Settings, stringResource(R.string.app_settings), false, Modifier, small = true, onClick = onSettings)
    }
}

@Composable
private fun MenuRow(icon: ImageVector, label: String, active: Boolean, modifier: Modifier, small: Boolean = false, onClick: () -> Unit) {
    Row(
        modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(role = Role.Button, onClick = onClick).semantics { selected = active }.padding(horizontal = 20.dp, vertical = if (small) 12.dp else 13.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(18.dp),
    ) {
        Icon(icon, null, Modifier.size(if (small) 22.dp else 25.dp))
        Text(label, fontSize = if (small) 16.sp else 20.sp, fontWeight = if (active) FontWeight.Bold else FontWeight.Medium)
    }
}

/** What the Plus can start, each under the app's own word for it. */
enum class CreateKind(val icon: ImageVector, @param:androidx.annotation.StringRes val label: Int) {
    CHAT(Icons.Outlined.ChatBubbleOutline, R.string.create_chat),
    IMAGE(Icons.Outlined.Image, R.string.create_image),
    VIDEO(Icons.Outlined.Videocam, R.string.create_video),
    SONG(Icons.Outlined.MusicNote, R.string.create_song),
    PLAN(Icons.Outlined.Task, R.string.create_plan),
    DOCUMENT(Icons.Outlined.Description, R.string.create_document),
}

@Composable
fun CreateSheet(visible: Boolean, onClose: () -> Unit, onPick: (CreateKind) -> Unit) {
    val colors = MaterialTheme.colorScheme
    AnimatedVisibility(visible, enter = fadeIn(tween(120)), exit = fadeOut(tween(100))) {
        Box(Modifier.fillMaxSize().background(Scrim).pointerInput(Unit) { detectTapGestures { onClose() } })
    }
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.BottomCenter) {
        AnimatedVisibility(
            visible,
            enter = slideInVertically(tween(170, easing = FastOutSlowInEasing)) { it },
            exit = slideOutVertically(tween(130)) { it },
        ) {
            Column(
                Modifier.fillMaxWidth().clip(RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp))
                    .background(colors.surfaceContainer)
                    .pointerInput(Unit) {
                        var pulled = 0f
                        detectVerticalDragGestures(
                            onDragStart = { pulled = 0f },
                            onDragEnd = { if (pulled > 48.dp.toPx()) onClose() },
                        ) { _, dy -> pulled += dy }
                    }
                    .navigationBarsPadding().padding(horizontal = 16.dp, vertical = 12.dp)
                    .testTag("createSheet"),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Box(Modifier.width(36.dp).height(4.dp).background(colors.outlineVariant, CircleShape))
                Spacer(Modifier.height(12.dp))
                Text(tr("dialogs.shared.create"), Modifier.semantics { heading() }, fontWeight = FontWeight.Bold, fontSize = 18.sp)
                Spacer(Modifier.height(10.dp))
                CreateKind.entries.chunked(3).forEach { row ->
                    Row(Modifier.fillMaxWidth()) {
                        row.forEach { kind ->
                            Column(
                                Modifier.weight(1f).clip(RoundedCornerShape(14.dp)).clickable(role = Role.Button) { onPick(kind) }
                                    .padding(vertical = 12.dp).testTag("create-${kind.name}"),
                                horizontalAlignment = Alignment.CenterHorizontally,
                            ) {
                                Box(Modifier.size(52.dp).background(colors.surfaceContainerHigh, CircleShape), contentAlignment = Alignment.Center) {
                                    Icon(kind.icon, null, Modifier.size(25.dp))
                                }
                                Spacer(Modifier.height(6.dp))
                                Text(stringResource(kind.label), fontSize = 14.sp)
                            }
                        }
                    }
                }
            }
        }
    }
}
