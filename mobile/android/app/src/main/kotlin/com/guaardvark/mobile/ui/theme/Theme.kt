package com.guaardvark.mobile.ui.theme

import android.os.Build
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.SideEffect
import androidx.compose.ui.platform.LocalView
import androidx.core.view.WindowCompat
import com.guaardvark.mobile.ui.common.findActivity
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.guaardvark.mobile.data.AppSettings
import com.guaardvark.mobile.data.ThemeMode

/**
 * Near-black with a cold cast, hairline dividers, and one accent: a bright blue that runs
 * to cyan on one side and violet on the other ([GxAccent]) wherever the app marks "this is
 * the live thing" (the Plus, the tab in view, the title).
 */
private val GxDark = darkColorScheme(
    primary = Color(0xFF6CB8FF),
    onPrimary = Color(0xFF04121F),
    secondary = Color(0xFFB98CFF),
    tertiary = Color(0xFF3FE0F5),
    background = Color(0xFF030507),
    onBackground = Color(0xFFEEF2F6),
    surface = Color(0xFF030507),
    onSurface = Color(0xFFEEF2F6),
    onSurfaceVariant = Color(0xFF8A95A1),
    surfaceVariant = Color(0xFF11161C),
    surfaceContainer = Color(0xFF11161C),
    surfaceContainerHigh = Color(0xFF171D25),
    surfaceContainerLow = Color(0xFF0A0D11),
    outlineVariant = Color(0xFF232B35),
    error = Color(0xFFFF5A52),
    // Every container Material draws by itself (cards, selected chips, bubbles) is named here,
    // so none falls back to the library's purple.
    surfaceContainerHighest = Color(0xFF1E2630),
    surfaceContainerLowest = Color(0xFF000000),
    outline = Color(0xFF4A5663),
    primaryContainer = Color(0xFF0F2C4C),
    onPrimaryContainer = Color(0xFFD6E9FF),
    secondaryContainer = Color(0xFF16304D),
    onSecondaryContainer = Color(0xFFD6E9FF),
)

/**
 * The accent as a sweep of colour, for the few places that carry it. With the phone's own
 * colours chosen (Material You) it runs between that scheme's primary and tertiary instead.
 */
object GxAccent {
    private val dark = listOf(Color(0xFF3FE0F5), Color(0xFF6CB8FF), Color(0xFFB98CFF))
    private val light = listOf(Color(0xFF0091B5), Color(0xFF1565C0), Color(0xFF7B3FD1))

    @Composable
    fun colors(): List<Color> {
        val scheme = MaterialTheme.colorScheme
        return when (scheme.primary) {
            GxDark.primary -> dark
            GxLight.primary -> light
            else -> listOf(scheme.primary, scheme.tertiary)
        }
    }

    @Composable
    fun brush(): androidx.compose.ui.graphics.Brush = androidx.compose.ui.graphics.Brush.linearGradient(colors())
}

/** White with the same hairlines, for daylight. */
private val GxLight = lightColorScheme(
    primary = Color(0xFF1565C0),
    onPrimary = Color(0xFFFFFFFF),
    secondary = Color(0xFF8E24AA),
    background = Color(0xFFFFFFFF),
    onBackground = Color(0xFF0F1419),
    surface = Color(0xFFFFFFFF),
    onSurface = Color(0xFF0F1419),
    onSurfaceVariant = Color(0xFF536471),
    surfaceVariant = Color(0xFFEFF3F4),
    surfaceContainer = Color(0xFFF2F4F5),
    surfaceContainerHigh = Color(0xFFE7EBED),
    surfaceContainerLow = Color(0xFFF7F9F9),
    outlineVariant = Color(0xFFDCE1E4),
    error = Color(0xFFD32F2F),
    surfaceContainerHighest = Color(0xFFE1E6E9),
    surfaceContainerLowest = Color(0xFFFFFFFF),
    outline = Color(0xFF8A949C),
    primaryContainer = Color(0xFFD9E8FB),
    onPrimaryContainer = Color(0xFF0B2A4A),
    secondaryContainer = Color(0xFFD9E8FB),
    onSecondaryContainer = Color(0xFF0B2A4A),
)

/** Status colours that read on both schemes; Material has no slot for "went well" or "working". */
object GxStatus {
    val ok = Color(0xFF4CAF50)
    val working = Color(0xFFFFB300)
}

/**
 * One type scale for every screen: titles carry weight, body text is a size up from
 * Material's default so a prompt or a reply reads at arm's length, and labels stay
 * tight for chips, counts and timestamps.
 */
private val GxTypography = Typography().run {
    copy(
        headlineSmall = headlineSmall.copy(fontWeight = FontWeight.Bold, fontSize = 22.sp, lineHeight = 28.sp),
        titleLarge = titleLarge.copy(fontWeight = FontWeight.Bold, fontSize = 19.sp, lineHeight = 24.sp),
        titleMedium = titleMedium.copy(fontWeight = FontWeight.SemiBold, fontSize = 16.sp, lineHeight = 22.sp),
        titleSmall = titleSmall.copy(fontWeight = FontWeight.SemiBold, fontSize = 15.sp, lineHeight = 20.sp),
        bodyLarge = bodyLarge.copy(fontSize = 16.sp, lineHeight = 23.sp, letterSpacing = 0.1.sp),
        bodyMedium = bodyMedium.copy(fontSize = 15.sp, lineHeight = 21.sp, letterSpacing = 0.1.sp),
        bodySmall = bodySmall.copy(fontSize = 13.sp, lineHeight = 18.sp),
        labelLarge = labelLarge.copy(fontWeight = FontWeight.SemiBold, fontSize = 14.sp),
        labelMedium = labelMedium.copy(fontSize = 13.sp, lineHeight = 17.sp),
        labelSmall = labelSmall.copy(fontSize = 12.sp, lineHeight = 16.sp, letterSpacing = 0.2.sp),
    )
}

private val GxShapes = Shapes(
    extraSmall = RoundedCornerShape(8.dp),
    small = RoundedCornerShape(10.dp),
    medium = RoundedCornerShape(14.dp),
    large = RoundedCornerShape(20.dp),
    extraLarge = RoundedCornerShape(28.dp),
)

@Composable
fun GxTheme(settings: AppSettings, content: @Composable () -> Unit) {
    val dark = when (settings.theme) {
        ThemeMode.DARK -> true
        ThemeMode.LIGHT -> false
        ThemeMode.SYSTEM -> isSystemInDarkTheme()
    }
    val context = LocalContext.current
    val scheme = when {
        settings.dynamicColor && Build.VERSION.SDK_INT >= Build.VERSION_CODES.S ->
            if (dark) dynamicDarkColorScheme(context) else dynamicLightColorScheme(context)
        dark -> GxDark
        else -> GxLight
    }
    // The system bars follow the app's theme, not the phone's: with Light chosen on a dark
    // phone the clock and the navigation buttons would otherwise be white on white.
    val view = LocalView.current
    if (!view.isInEditMode) {
        SideEffect {
            val window = view.context.findActivity()?.window ?: return@SideEffect
            WindowCompat.getInsetsController(window, view).apply {
                isAppearanceLightStatusBars = !dark
                isAppearanceLightNavigationBars = !dark
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) window.isNavigationBarContrastEnforced = false
        }
    }
    MaterialTheme(colorScheme = scheme, typography = GxTypography, shapes = GxShapes, content = content)
}
