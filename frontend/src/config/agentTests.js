// The ready-made tests the Agents page offers for each built-in agent.
//
// A test is a real request the agent is made for, plus the tools it should
// reach for (`expect`): the test passes when the run succeeds and calls at
// least one of them. Each one reads, or writes only a small file in the
// outputs folder; none changes a setting, source code or anything outside
// the machine. The orchestrator is tested on the plan it makes (no `expect`).
// Titles and messages live in locales/<lang>/agents.json under `tests`.
import { translate } from "../i18n";

const TESTS = {
  content_creator: [
    { id: "onePage", expect: ["generate_wordpress_content", "generate_enhanced_wordpress_content", "generate_csv", "generate_bulk_csv"] },
  ],
  code_assistant: [
    { id: "listRepositories", expect: ["list_code_repositories", "get_repository_map"] },
    { id: "findInCode", expect: ["search_code", "search_codebase"] },
  ],
  data_analyst: [{ id: "writeCsv", expect: ["generate_csv", "generate_file"] }],
  research_agent: [{ id: "webAnswer", expect: ["web_search"] }],
  browser_automation: [{ id: "readPage", expect: ["browser_navigate", "fetch_url"] }],
  agent_vision_control: [{ id: "screenStatus", expect: ["agent_status", "agent_screen_capture"] }],
  desktop_automation: [{ id: "openApps", expect: ["app_list"] }],
  media_control: [{ id: "playbackStatus", expect: ["media_status"] }],
  general_assistant: [
    { id: "searchMemory", expect: ["search_memory"] },
    { id: "searchDocuments", expect: ["search_knowledge_base"] },
  ],
  orchestrator_agent: [{ id: "planSteps" }],
};

/** The tests for one agent, worded in the interface language. Empty for an agent with none. */
export const agentTestsFor = (agentId) =>
  (TESTS[agentId] || []).map((test) => ({
    ...test,
    title: translate(`agents.tests.${agentId}.${test.id}.title`),
    message: translate(`agents.tests.${agentId}.${test.id}.message`),
  }));

/** The names of the tools a finished run called, in order, without repeats. */
export const toolsCalled = (response) => {
  const names = [];
  (response?.result?.steps || []).forEach((step) =>
    (step.tool_calls || []).forEach((call) => {
      const name = typeof call === "string" ? call : call?.tool_name || call?.name || call?.tool;
      if (name && !names.includes(name)) names.push(name);
    }),
  );
  return names;
};

/**
 * How a finished run stands against its test.
 * @returns {{passed: boolean, called: string[], expected: string[]}}
 */
export const judgeAgentTest = (test, response, { planOnly = false } = {}) => {
  const expected = test?.expect || [];
  const called = toolsCalled(response);
  const ran = Boolean(response?.success) && (planOnly || Boolean(response?.result?.success));
  return { passed: ran && (expected.length === 0 || expected.some((tool) => called.includes(tool))), called, expected };
};
