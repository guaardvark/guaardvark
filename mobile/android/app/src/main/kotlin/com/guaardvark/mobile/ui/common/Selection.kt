package com.guaardvark.mobile.ui.common

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.outlined.Archive
import androidx.compose.material.icons.outlined.Unarchive
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SwipeToDismissBox
import androidx.compose.material3.SwipeToDismissBoxValue
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberSwipeToDismissBoxState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr

/*
 * Lists act the way the phone's own apps do: press and hold a row to start picking, tap to pick
 * more, and the actions for everything picked appear in a bar as words (Archive, Delete). A swipe
 * archives one row. No row carries its own delete icon.
 */

/**
 * A row that a press and hold picks. While anything is picked ([picking]) a tap picks or unpicks;
 * otherwise a tap opens. A picked row is tinted.
 */
@OptIn(ExperimentalFoundationApi::class)
fun Modifier.pickable(picked: Boolean, picking: Boolean, onOpen: () -> Unit, onToggle: () -> Unit): Modifier = composed {
    val haptics = LocalHapticFeedback.current
    this
        .combinedClickable(
            onClick = { if (picking) onToggle() else onOpen() },
            onLongClick = { haptics.performHapticFeedback(HapticFeedbackType.LongPress); onToggle() },
            onLongClickLabel = stringResource(R.string.select_item),
        )
        .then(if (picked) Modifier.background(MaterialTheme.colorScheme.secondaryContainer) else Modifier)
}

/**
 * Shown in place of a list's header while rows are picked: X to stop picking, how many are
 * picked, Select all, then the actions for them as words.
 */
@Composable
fun SelectionBar(count: Int, onClose: () -> Unit, onSelectAll: (() -> Unit)?, modifier: Modifier = Modifier, actions: @Composable RowScope.() -> Unit) {
    Row(
        modifier.fillMaxWidth().heightIn(min = 56.dp).background(MaterialTheme.colorScheme.surfaceContainerHigh).padding(end = 4.dp).testTag("selectionBar"),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        IconButton(onClick = onClose, modifier = Modifier.testTag("selectionClose")) { Icon(Icons.Default.Close, stringResource(R.string.selection_done)) }
        Text(stringResource(R.string.media_selected, count), Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
        onSelectAll?.let { TextButton(onClick = it, modifier = Modifier.testTag("selectAll")) { Text(stringResource(R.string.select_all)) } }
        actions()
    }
}

/** A word action for the [SelectionBar]; [danger] shows it in the error color (Delete). */
@Composable
fun SelectionAction(label: String, tag: String, danger: Boolean = false, onClick: () -> Unit) {
    TextButton(onClick = onClick, modifier = Modifier.testTag(tag)) {
        Text(label, color = if (danger) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary)
    }
}

/**
 * A row that a swipe either way archives, or brings back when [archived]. The row leaves the
 * list once the swipe is done; the screen offers Undo.
 */
@Composable
fun SwipeToArchive(archived: Boolean, enabled: Boolean, onSwipe: () -> Unit, content: @Composable RowScope.() -> Unit) {
    val state = rememberSwipeToDismissBoxState()
    SwipeToDismissBox(
        state,
        backgroundContent = {
            val label = stringResource(if (archived) R.string.chat_unarchive else R.string.chat_archive)
            Box(
                Modifier.fillMaxSize().background(MaterialTheme.colorScheme.primaryContainer).padding(horizontal = 24.dp),
                contentAlignment = if (state.dismissDirection == SwipeToDismissBoxValue.EndToStart) Alignment.CenterEnd else Alignment.CenterStart,
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(if (archived) Icons.Outlined.Unarchive else Icons.Outlined.Archive, null, tint = MaterialTheme.colorScheme.onPrimaryContainer)
                    Spacer(Modifier.width(8.dp))
                    Text(label, color = MaterialTheme.colorScheme.onPrimaryContainer, style = MaterialTheme.typography.labelLarge)
                }
            }
        },
        gesturesEnabled = enabled,
        onDismiss = { onSwipe() },
        content = content,
    )
}

/** The words for "Delete" in the web UI, for selection bars and menus. */
@Composable
fun deleteWord(): String = tr("common.delete")
