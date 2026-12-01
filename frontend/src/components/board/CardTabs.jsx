// Several parts of a page behind the tabs of one card, for pages with more
// parts than fit a screen as cards of their own.

import React, { useState } from "react";
import PropTypes from "prop-types";
import { Box, Tab, Tabs } from "@mui/material";

/**
 * Every part stays mounted, so one that polls or holds a draft keeps going
 * while another tab is shown.
 * @param {Array<{id: string, label: string, body: node}>} tabs
 */
const CardTabs = ({ tabs }) => {
  const [active, setActive] = useState(tabs[0]?.id);
  const current = tabs.some((tab) => tab.id === active) ? active : tabs[0]?.id;
  return (
    <Box sx={{ display: "flex", flexDirection: "column", height: "100%", minHeight: 0 }}>
      <Tabs
        value={current}
        onChange={(_, id) => setActive(id)}
        variant="scrollable"
        scrollButtons="auto"
        sx={{
          flexShrink: 0,
          minHeight: 34,
          borderBottom: 1,
          borderColor: "divider",
          "& .MuiTab-root": { minHeight: 34, py: 0.5, px: 1.5, fontSize: "0.75rem" },
        }}
      >
        {tabs.map((tab) => (
          <Tab key={tab.id} value={tab.id} label={tab.label} />
        ))}
      </Tabs>
      {tabs.map((tab) => (
        <Box
          key={tab.id}
          role="tabpanel"
          hidden={tab.id !== current}
          sx={{ flex: 1, minHeight: 0, overflowY: "auto", overflowX: "hidden" }}
        >
          {tab.body}
        </Box>
      ))}
    </Box>
  );
};

CardTabs.propTypes = {
  tabs: PropTypes.arrayOf(
    PropTypes.shape({
      id: PropTypes.string.isRequired,
      label: PropTypes.string.isRequired,
      body: PropTypes.node,
    }),
  ).isRequired,
};

/**
 * The board's cards for a page whose parts are grouped. A group with `tabs`
 * (part ids) is one card with those parts behind tabs, each labelled with its
 * part's title; a group without is the part of the same id as a card of its own.
 * @param {Array<{id: string, title: string, body: node}>} parts
 * @param {Array<{id: string, title?: string, layout: object, tabs?: string[]}>} groups
 */
export function groupCards(parts, groups) {
  const byId = new Map(parts.map((part) => [part.id, part]));
  return groups.map((group) => {
    if (!group.tabs) return { ...byId.get(group.id), layout: group.layout };
    const tabs = group.tabs
      .filter((id) => byId.has(id))
      .map((id) => ({ id, label: byId.get(id).title, body: byId.get(id).body }));
    return { id: group.id, title: group.title, layout: group.layout, body: <CardTabs tabs={tabs} /> };
  });
}

export default CardTabs;
