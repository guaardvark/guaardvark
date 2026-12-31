package com.guaardvark.mobile.ui.common

import androidx.compose.foundation.gestures.ScrollableState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp

private val FadeWidth = 28.dp

/** Fades the side of a sideways strip that has more to scroll to, so a cut-off item reads as "more this way". */
fun Modifier.edgeFade(state: ScrollableState): Modifier = this
    .graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }
    .drawWithContent {
        drawContent()
        val ltr = layoutDirection == LayoutDirection.Ltr
        val w = FadeWidth.toPx().coerceAtMost(size.width / 2)
        if (if (ltr) state.canScrollBackward else state.canScrollForward) {
            drawRect(Brush.horizontalGradient(listOf(Color.Transparent, Color.Black), 0f, w), size = Size(w, size.height), blendMode = BlendMode.DstIn)
        }
        if (if (ltr) state.canScrollForward else state.canScrollBackward) {
            val x = size.width - w
            drawRect(Brush.horizontalGradient(listOf(Color.Black, Color.Transparent), x, size.width), Offset(x, 0f), Size(w, size.height), blendMode = BlendMode.DstIn)
        }
    }

/** A row of chips or buttons that scrolls sideways when it does not fit, with [edgeFade]. */
fun Modifier.sideScroll(): Modifier = composed {
    val state = rememberScrollState()
    edgeFade(state).horizontalScroll(state)
}
