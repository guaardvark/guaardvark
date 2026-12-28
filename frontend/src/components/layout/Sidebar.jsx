import { useUiTranslation } from "../../i18n";
import { navigationLabel } from "../../i18n/navigation";

import React, { useState, useEffect, useMemo } from "react";
import { NavLink, useLocation } from "react-router-dom";
import {
  Badge,
  Drawer,
  Box,
  List,
  ListItem,
  ListItemButton,
  ListItemIcon,
  ListItemText,
  Tooltip,
  Typography,
  useTheme,
  useMediaQuery,
  Avatar,
  IconButton,
  Divider,
} from "@mui/material";
import { useAppStore } from "../../stores/useAppStore";
import { activateResourceManager } from "../../utils/resource_manager";
import { spacing } from "../../theme/tokens";

import { BrandLogo } from "../branding";
import brand from "../../config/brand";
import { filterNavGroups, hasStudio, landingRouteFor } from "../../config/profile";
import { longestActivePath, mergeSidebarGroups } from "../../config/navCatalog";
import { extensionNavGroups } from "../../extensions";
import { usePendingApprovals } from "../../hooks/usePendingApprovals";
import { useNavBadgeCounts } from "../../config/navBadges";
import NavCount from "./NavCount";
import BarChartIcon from "@mui/icons-material/BarChart";
import DesktopWindowsIcon from "@mui/icons-material/DesktopWindows";
import ChevronLeftIcon from "@mui/icons-material/ChevronLeft";
import ChevronRightIcon from "@mui/icons-material/ChevronRight";
import SearchIcon from "@mui/icons-material/Search";

import SystemMetricsModal from "../modals/SystemMetricsModal";
import AgentScreenViewer from "../agent/AgentScreenViewer";
import GlobalMicButton from "../voice/GlobalMicButton";
import { openGlobalSearch, useGlobalSearchStore } from "../search/searchSources";

const COLLAPSED_WIDTH = spacing.sidebarCollapsed;
const EXPANDED_WIDTH = spacing.sidebarExpanded;
// How far outside a collapsed rail icon a click still counts as on the icon.
const ICON_REACH_PX = 8;
// Search shows when the brand's catalog carries it, as on the workspace bar.
const hasSearch = brand.navCatalog.some((item) => item.id === "global-search");

const Sidebar = () => {
  const { t } = useUiTranslation();
  const location = useLocation();
  const theme = useTheme();
  // Navigation layout is catalog-owned (config/navCatalog.jsx); brand.navGroups
  // is the sidebar projection. The active profile decides which items are listed.
  const profile = useAppStore((state) => state.profile);
  const navGroups = useMemo(
    () => filterNavGroups(mergeSidebarGroups(brand.navGroups, extensionNavGroups()), profile?.hidden_routes),
    [profile],
  );
  const activePath = longestActivePath(
    navGroups.flatMap((group) => group.items.map((item) => item.path)),
    location.pathname,
  );
  const homeRoute = landingRouteFor(profile) || "/dashboard";
  const systemName = useAppStore((state) => state.systemName);
  const systemLogo = useAppStore((state) => state.systemLogo);
  const isExpanded = useAppStore((state) => state.sidebarExpanded);
  const toggleSidebar = useAppStore((state) => state.toggleSidebar);
  const setSidebarExpanded = useAppStore((state) => state.setSidebarExpanded);
  const [metricsModalOpen, setMetricsModalOpen] = useState(false);
  // Store-backed so slash commands (/agent, /chat) can flip the viewer
  // alongside session mode. Previously this was local useState, which made
  // the viewer state non-shareable and lost on every reload.
  const agentScreenOpen = useAppStore((s) => s.agentScreenOpen);
  const setAgentScreenOpen = useAppStore((s) => s.setAgentScreenOpen);
  const toggleAgentScreen = useAppStore((s) => s.toggleAgentScreen);
  const isBelowMd = useMediaQuery(theme.breakpoints.down("md"));
  // Live counts for nav items that declare a `badge` key, as the Workspaces bar has them.
  const { outreachCount, heldCount } = usePendingApprovals();
  const navCounts = useNavBadgeCounts();
  // Held code changes are decided on the Self-Improvement page, with its fixes.
  const badgeCounts = { ...navCounts, pendingOutreach: outreachCount, pendingFixes: (navCounts.pendingFixes || 0) + heldCount };
  const searchOpen = useGlobalSearchStore((state) => state.open);

  useEffect(() => {
    if (isBelowMd && isExpanded) {
      setSidebarExpanded(false);
    }
  }, [isBelowMd, isExpanded, setSidebarExpanded]);

  const drawerWidth = isExpanded ? EXPANDED_WIDTH : COLLAPSED_WIDTH;

  // A click on the rail that is not on an icon or a menu item expands or
  // collapses it. Collapsed, a row is only its icon, so a click in the row
  // beside the icon (within ICON_REACH_PX of it still counts as the icon)
  // toggles the rail instead of following the link. Below md the rail stays
  // collapsed.
  const handleRailClickCapture = (event) => {
    if (isBelowMd) return;
    const control = event.target.closest("a, button, input, [role='button']");
    if (control) {
      if (isExpanded) return;
      const icon = control.querySelector("svg, img");
      if (!icon) return;
      const box = icon.getBoundingClientRect();
      const onIcon =
        event.clientX >= box.left - ICON_REACH_PX &&
        event.clientX <= box.right + ICON_REACH_PX &&
        event.clientY >= box.top - ICON_REACH_PX &&
        event.clientY <= box.bottom + ICON_REACH_PX;
      if (onIcon) return;
      event.preventDefault();
      event.stopPropagation();
    }
    toggleSidebar();
  };

  useEffect(() => {
    activateResourceManager();
  }, []);

  // Each nav item can carry its area's hue from the theme's `moduleAccents`
  // map, so the sidebar is scannable by colour. Themes without one fall back to
  // the primary/secondary pair and look exactly as before.
  const getNavLinkStyle = (isActive, accent) => {
    const activeColor = accent || theme.palette.primary.main;
    return {
      backgroundColor: isActive ? theme.palette.action.selected : "transparent",
      color: "inherit",
      width: "100%",
      minHeight: 40,
      justifyContent: isExpanded ? "flex-start" : "center",
      px: isExpanded ? 2 : 1.5,
      py: 0.75,
      mb: 0.25,
      borderRadius: "6px",
      borderLeft: "2px solid",
      borderLeftColor: isActive && accent ? accent : "transparent",
      "&:hover": {
        backgroundColor: isActive
          ? theme.palette.action.selected
          : theme.palette.action.hover,
        "& .MuiListItemIcon-root svg": { color: activeColor },
      },
      "& .MuiListItemIcon-root": {
        minWidth: isExpanded ? 36 : 0,
        justifyContent: "center",
        // Inactive icons keep a muted tint of their own hue rather than a flat
        // grey, which is what makes the collapsed rail readable.
        color: isActive ? activeColor : accent || theme.palette.text.secondary,
        opacity: isActive ? 1 : 0.75,
        "& svg": { fontSize: 22 },
      },
    };
  };

  return (
    <>
      <Drawer
        variant="permanent"
        sx={{
          width: drawerWidth,
          flexShrink: 0,
          "& .MuiDrawer-paper": {
            width: drawerWidth,
            boxSizing: "border-box",
            overflowX: "hidden",
            borderRight: "none",
            transition: theme.transitions.create("width", {
              duration: 200,
              easing: theme.transitions.easing.easeInOut,
            }),
          },
        }}
      >
        <Box
          onClickCapture={handleRailClickCapture}
          sx={{
            display: "flex",
            flexDirection: "column",
            height: "100%",
          }}
        >
          {}
          <Box
            sx={{
              display: "flex",
              alignItems: "center",
              gap: 1.5,
              px: isExpanded ? 2 : 0,
              py: 1.5,
              justifyContent: isExpanded ? "flex-start" : "center",
              minHeight: 56,
            }}
          >
            <Avatar
              component={NavLink}
              // Brand home: the profile's landing route, else the dashboard.
              to={homeRoute}
              src={systemLogo ? `/api/uploads/${systemLogo}` : undefined}
              sx={{
                width: 36,
                height: 36,
                border: "1px solid rgba(255, 255, 255, 0.24)",
                bgcolor: "#000",
                color: "#fff",
                flexShrink: 0,
                textDecoration: "none",
                p: systemLogo ? 0.5 : 0,
                transition: theme.transitions.create(["border-color", "box-shadow"], {
                  duration: 150,
                }),
                "&:hover": {
                  borderColor: "rgba(255, 255, 255, 0.6)",
                  boxShadow: "0 0 0 2px rgba(255, 255, 255, 0.08)",
                },
                "& .MuiAvatar-img": {
                  width: "100%",
                  height: "100%",
                  objectFit: "contain",
                },
              }}
            >
              {!systemLogo && <BrandLogo size={24} color="#fff" />}
            </Avatar>
            {isExpanded && (
              <Typography
                variant="subtitle2"
                noWrap
                sx={{
                  fontWeight: 600,
                  color: "text.primary",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                }}
              >
                {systemName || brand.appName}
              </Typography>
            )}
          </Box>

          <Divider />

          {}
          <Box sx={{ flexGrow: 1, overflow: "auto", px: 0.75, pt: 1 }}>
            {navGroups.map((group, groupIdx) => (
              <React.Fragment key={group.label}>
                {groupIdx > 0 && <Divider sx={{ my: 0.75 }} />}
                {isExpanded && (
                  <Typography
                    variant="caption"
                    sx={{
                      px: 1.5,
                      py: 0.5,
                      display: "block",
                      color: "text.secondary",
                      fontWeight: 600,
                      fontSize: "0.65rem",
                      textTransform: "uppercase",
                      letterSpacing: "0.08em",
                    }}
                  >
                    {navigationLabel(group.label)}
                  </Typography>
                )}
                <List disablePadding>
                  {group.items.map((item) => {
                    const isActive = item.path === activePath;

                    // A nav item may carry a live count. Expanded, it follows the
                    // label (a badge on the icon spilled over the text); collapsed,
                    // the icon is all there is, so it rides the icon's corner.
                    const badgeCount = item.badge ? badgeCounts[item.badge] || 0 : 0;

                    const button = (
                      <ListItemButton
                        component={NavLink}
                        to={item.path}
                        sx={() => getNavLinkStyle(isActive, theme.palette.moduleAccents?.[item.path])}
                      >
                        <ListItemIcon>
                          {badgeCount > 0 && !isExpanded ? (
                            <Badge
                              badgeContent={badgeCount}
                              color="warning"
                              sx={{ "& .MuiBadge-badge": { fontSize: "0.6rem", minWidth: 16, height: 16, px: 0.5 } }}
                            >
                              {item.icon}
                            </Badge>
                          ) : (
                            item.icon
                          )}
                        </ListItemIcon>
                        {isExpanded && (
                          <ListItemText
                            primary={navigationLabel(item.text, item)}
                            slotProps={{
                              primary: {
                                noWrap: true,
                                sx: { fontSize: "0.825rem", fontWeight: isActive ? 600 : 400 },
                              }
                            }}
                          />
                        )}
                        {isExpanded && badgeCount > 0 && <NavCount count={badgeCount} />}
                      </ListItemButton>
                    );

                    return (
                      <ListItem key={item.text} disablePadding sx={{ display: "block" }}>
                        {isExpanded ? (
                          button
                        ) : (
                          <Tooltip title={navigationLabel(item.text, item)} placement="right" arrow>
                            {button}
                          </Tooltip>
                        )}
                      </ListItem>
                    );
                  })}
                </List>
              </React.Fragment>
            ))}
          </Box>

          {}
          <Box sx={{ borderTop: 1, borderColor: "divider", p: 0.75 }}>
            {hasSearch && (
              <Tooltip title={isExpanded ? "" : t("navigation.searchTooltip")} placement="right" arrow>
                <IconButton
                  onClick={openGlobalSearch}
                  aria-label={t("navigation.search")}
                  aria-haspopup="dialog"
                  sx={{
                    width: "100%",
                    height: 36,
                    borderRadius: "6px",
                    justifyContent: isExpanded ? "flex-start" : "center",
                    px: isExpanded ? 2 : 0,
                    gap: 1.5,
                    color: searchOpen ? theme.palette.primary.main : theme.palette.text.secondary,
                    backgroundColor: searchOpen ? theme.palette.action.selected : "transparent",
                    "&:hover": {
                      backgroundColor: searchOpen
                        ? theme.palette.action.selected
                        : theme.palette.action.hover,
                      color: theme.palette.primary.main,
                    },
                  }}
                >
                  <SearchIcon sx={{ fontSize: 22 }} />
                  {isExpanded && (
                    <Typography variant="body2" sx={{ fontSize: "0.825rem" }}>
                      {t("navigation.search")}
                    </Typography>
                  )}
                </IconButton>
              </Tooltip>
            )}

            {}
            <Tooltip title={isExpanded ? "" : t("navigation.systemMetrics")} placement="right" arrow>
              <IconButton
                onClick={() => setMetricsModalOpen(!metricsModalOpen)}
                sx={{
                  width: "100%",
                  height: 36,
                  borderRadius: "6px",
                  justifyContent: isExpanded ? "flex-start" : "center",
                  px: isExpanded ? 2 : 0,
                  gap: 1.5,
                  color: metricsModalOpen ? theme.palette.primary.main : theme.palette.text.secondary,
                  backgroundColor: metricsModalOpen ? theme.palette.action.selected : "transparent",
                  "&:hover": {
                    backgroundColor: metricsModalOpen
                      ? theme.palette.action.selected
                      : theme.palette.action.hover,
                    color: theme.palette.primary.main,
                  },
                }}
              >
                <BarChartIcon sx={{ fontSize: 22 }} />
                {isExpanded && (
                  <Typography variant="body2" sx={{ fontSize: "0.825rem" }}>
                    {t("navigation.systemMetrics")}
                  </Typography>
                )}
              </IconButton>
            </Tooltip>

            {/* Agent Screen toggle */}
            {hasStudio(profile) && (
              <Tooltip title={isExpanded ? "" : t("navigation.agentScreen")} placement="right" arrow>
                <IconButton
                  onClick={toggleAgentScreen}
                  sx={{
                    width: "100%",
                    height: 36,
                    borderRadius: "6px",
                    justifyContent: isExpanded ? "flex-start" : "center",
                    px: isExpanded ? 2 : 0,
                    gap: 1.5,
                    color: agentScreenOpen ? theme.palette.success.main : theme.palette.text.secondary,
                    backgroundColor: agentScreenOpen ? theme.palette.action.selected : "transparent",
                    "&:hover": {
                      backgroundColor: agentScreenOpen
                        ? theme.palette.action.selected
                        : theme.palette.action.hover,
                      color: theme.palette.success.main,
                    },
                  }}
                >
                  <DesktopWindowsIcon sx={{ fontSize: 22 }} />
                  {isExpanded && (
                    <Typography variant="body2" sx={{ fontSize: "0.825rem" }}>
                      {t("navigation.agentScreen")}
                    </Typography>
                  )}
                </IconButton>
              </Tooltip>
            )}

            <GlobalMicButton variant="rail" expanded={isExpanded} label={t("common.voice")} primary />

            {}
            <IconButton
              onClick={toggleSidebar}
              sx={{
                width: "100%",
                height: 36,
                borderRadius: "6px",
                mt: 0.5,
                justifyContent: isExpanded ? "flex-start" : "center",
                px: isExpanded ? 2 : 0,
                gap: 1.5,
                color: theme.palette.text.secondary,
                "&:hover": {
                  backgroundColor: theme.palette.action.hover,
                  color: theme.palette.primary.main,
                },
              }}
            >
              {isExpanded ? (
                <>
                  <ChevronLeftIcon sx={{ fontSize: 22 }} />
                  <Typography variant="body2" sx={{ fontSize: "0.825rem" }}>
                    {t("common.collapse")}
                  </Typography>
                </>
              ) : (
                <ChevronRightIcon sx={{ fontSize: 22 }} />
              )}
            </IconButton>
          </Box>
        </Box>
      </Drawer>

      <SystemMetricsModal
        open={metricsModalOpen}
        onClose={() => setMetricsModalOpen(false)}
      />

      <AgentScreenViewer
        open={agentScreenOpen}
        onClose={() => setAgentScreenOpen(false)}
      />
    </>
  );
};

export default Sidebar;
