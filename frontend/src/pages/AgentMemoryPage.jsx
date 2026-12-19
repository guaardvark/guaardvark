// frontend/src/pages/AgentMemoryPage.jsx
// Agent Memory page — the memory table that used to live only inside Settings.

import React from "react";
import { useSearchParams } from "react-router-dom";
import PageLayout from "../components/layout/PageLayout";
import MemoryManagementSection from "../components/settings/MemoryManagementSection";
import AboutYouCard from "../components/settings/AboutYouCard";
import { useUiTranslation } from "../i18n";

// The section is self-contained (it fetches /api/memory and owns its dialogs),
// so the page is only the chrome. title={null} suppresses the section's own
// heading — PageLayout's header already carries "Agent Memory".
// ?search= (global search's memory hits) opens the list searched for it.
const AgentMemoryPage = () => {
  const { t } = useUiTranslation();
  const search = useSearchParams()[0].get("search") || "";
  return (
    <PageLayout title={t("agents.memoryPage.title")} variant="standard">
      <AboutYouCard />
      <MemoryManagementSection key={search} title={null} icon={null} initialSearch={search} />
    </PageLayout>
  );
};

export default AgentMemoryPage;
