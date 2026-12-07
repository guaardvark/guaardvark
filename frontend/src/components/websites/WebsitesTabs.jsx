// The three views of the Websites page, as tabs under its header: the
// websites themselves, the WordPress sites connected for pulling and pushing
// content, and the pages pulled from them. Each tab is its own route, so a
// link can open any of them.
import React from "react";
import { Tab, Tabs } from "@mui/material";
import { useLocation, useNavigate } from "react-router-dom";
import { useUiTranslation } from "../../i18n";

export const WORDPRESS_SITES_PATH = "/websites/wordpress";
export const WORDPRESS_PAGES_PATH = "/websites/wordpress/pages";

/** Where a WordPress site's pulled pages are listed. */
export const wordpressPagesPath = (siteId) => `${WORDPRESS_PAGES_PATH}?site_id=${siteId}`;

const WebsitesTabs = () => {
  const { t } = useUiTranslation();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const current = pathname.startsWith(WORDPRESS_PAGES_PATH)
    ? WORDPRESS_PAGES_PATH
    : pathname.startsWith(WORDPRESS_SITES_PATH)
      ? WORDPRESS_SITES_PATH
      : "/websites";
  return (
    <Tabs value={current} onChange={(_event, path) => navigate(path)} sx={{ minHeight: 36, px: 1 }}>
      <Tab value="/websites" label={t("websites.tabs.websites")} sx={{ minHeight: 36, textTransform: "none" }} />
      <Tab value={WORDPRESS_SITES_PATH} label={t("websites.tabs.wordpressSites")} sx={{ minHeight: 36, textTransform: "none" }} />
      <Tab value={WORDPRESS_PAGES_PATH} label={t("websites.tabs.wordpressPages")} sx={{ minHeight: 36, textTransform: "none" }} />
    </Tabs>
  );
};

export default WebsitesTabs;
