package com.guaardvark.mobile.ui.csvgen

import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.net.OutputDto
import java.time.LocalDateTime
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** The counters above the list choose what it shows. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class CsvGenPeriodTest {
    @get:Rule val rule = createComposeRule()

    private fun made(id: String, at: LocalDateTime?) = OutputDto(filename = "$id.json", jobId = id, createdAt = at?.toString())

    @Test fun aPeriodKeepsWhatWasMadeInIt() {
        val now = LocalDateTime.of(2026, 5, 20, 9, 0)
        val outputs = listOf(made("morning", now.minusHours(1)), made("yesterday", now.minusDays(1)), made("april", now.minusDays(30)), made("undated", null))
        fun shown(p: Period) = madeIn(outputs, p, now).map { it.jobId }
        assertEquals(listOf("morning", "yesterday", "april", "undated"), shown(Period.TOTAL))
        assertEquals(listOf("morning"), shown(Period.TODAY))
        assertEquals(listOf("morning", "yesterday"), shown(Period.WEEK))
    }

    @Test fun tappingACounterFiltersTheListAndTakesClearAllAway() {
        val outputs = listOf(made("old", LocalDateTime.now().minusDays(30)), made("fresh", LocalDateTime.now()))
        rule.setContent { WithWebStrings { CsvGenContent(CsvGenUiState(outputs = outputs, loading = false), CsvGenActions()) } }
        rule.onNodeWithText("old", substring = true).assertExists()
        rule.onNodeWithTag("clearAll").assertExists()

        rule.onNodeWithTag("period-TODAY").performClick()
        rule.onNodeWithText("fresh", substring = true).assertExists()
        rule.onNodeWithText("old", substring = true).assertDoesNotExist()
        rule.onNodeWithTag("clearAll").assertDoesNotExist()

        rule.onNodeWithTag("period-TOTAL").performClick()
        rule.onNodeWithText("old", substring = true).assertExists()
    }
}
