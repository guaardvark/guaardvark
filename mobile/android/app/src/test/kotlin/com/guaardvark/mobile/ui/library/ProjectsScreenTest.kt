package com.guaardvark.mobile.ui.library

import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.decode
import com.guaardvark.mobile.net.ClientDto
import com.guaardvark.mobile.net.DocsPageDto
import com.guaardvark.mobile.net.ProjectDto
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** Projects and a project's documents from fixtures (projects_api.py, docs_api.py:list_documents). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ProjectsScreenTest {
    @get:Rule val rule = createComposeRule()
    private val projects = decode<List<ProjectDto>>("projects.json")
    private val project = decode<ProjectDto>("project.json")
    private val docs = decode<DocsPageDto>("docs_project.json").documents
    private val clients = decode<List<ClientDto>>("clients.json")

    @Test fun listCountsAndDeleteConfirmation() {
        var opened: Int? = null
        var deleted = false
        rule.setContent {
            WithWebStrings {
                ProjectsContent(ProjectsUiState(projects = projects, clients = clients, confirmDelete = projects.first()),
                    ProjectsActions(open = { opened = it.id }, confirmDelete = { deleted = true }))
            }
        }
        rule.onNodeWithText("Client: Neon Harbor").assertExists()
        rule.onNodeWithText("Docs: 4").assertExists()
        rule.onNodeWithText("Total Projects: 1").assertExists()
        rule.onNodeWithText("Are you sure you want to delete the project \"Website relaunch\"? This action cannot be undone.", substring = true).assertExists()
        rule.onNodeWithTag("confirmProjectDelete").performClick()
        assertEquals(true, deleted)
    }

    @Test fun searchFiltersOnNameClientAndDescription() {
        val state = ProjectsUiState(projects = projects + project.copy(id = 9, name = "Other", client = null, description = null), search = "harbor")
        assertEquals(listOf(2), state.shown.map { it.id })
        assertEquals(listOf(2), state.copy(search = "spring").shown.map { it.id })
        assertEquals(2, state.copy(search = "").shown.size)
    }

    @Test fun addFormRequiresNameAndClient() {
        var form: ProjectForm? = null
        rule.setContent {
            WithWebStrings {
                ProjectsContent(ProjectsUiState(projects = projects, clients = clients, form = ProjectForm()), ProjectsActions(updateForm = { form = it }))
            }
        }
        rule.onNodeWithText("Add New Project").assertExists()
        rule.onNodeWithText("Select existing client or type a new name to create one.").assertExists()
        rule.onNodeWithTag("projectName").performTextInput("Spring")
        assertEquals("Spring", form!!.name)
    }

    @Test fun detailDocumentsIndexAndDeleteConfirmation() {
        var indexed: String? = null
        var deleted = false
        rule.setContent {
            WithWebStrings {
                ProjectDetailContent(ProjectsUiState(project = project, documents = docs, confirmDocDelete = docs.first()),
                    ProjectsActions(indexDoc = { indexed = it.filename }, confirmDocDelete = { deleted = true }))
            }
        }
        // The date is shown in the phone's own format (ui/jobs localDate), as every machine time is.
        rule.onNodeWithText("Client: Neon Harbor | ID: 2 | Created: ${com.guaardvark.mobile.ui.jobs.localDate("2026-09-01T10:00:00")}").assertExists()
        rule.onNodeWithText("Are you sure you want to delete document \"brief.md\" (ID: 51)? This will remove it from the database and index.").assertExists()
        rule.onNodeWithTag("confirmDocDelete").performClick()
        assertEquals(true, deleted)
    }

    @Test fun detailIndexButton() {
        var indexed: String? = null
        rule.setContent { WithWebStrings { ProjectDetailContent(ProjectsUiState(project = project, documents = docs), ProjectsActions(indexDoc = { indexed = it.filename })) } }
        rule.onNodeWithTag("indexDoc-brief.md").performClick()
        assertEquals("brief.md", indexed)
        rule.onNodeWithText("Tasks, websites, rules and videos: open in the web UI").assertExists()
    }
}
