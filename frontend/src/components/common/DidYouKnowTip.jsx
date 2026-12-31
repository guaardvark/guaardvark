// frontend/src/components/common/DidYouKnowTip.jsx
import React, { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Box, Button, IconButton, Typography } from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import LightbulbOutlinedIcon from "@mui/icons-material/LightbulbOutlined";
import StarBorderIcon from "@mui/icons-material/StarBorder";
import { useShallow } from "zustand/react/shallow";
import { useAppStore } from "../../stores/useAppStore";
import { useFloatingChatStore } from "../../stores/useFloatingChatStore";
import { chatSurfacesFor } from "../../config/profile";
import { isFloatingChatHiddenRoute } from "../../config/floatingChat";
import { brand } from "../../config/brand";
import { TIPS } from "../../config/tips";
import { SHOW_SHORTCUTS_EVENT } from "./KeyboardShortcutsOverlay";
import {
  markTipSeen,
  markTipShownThisSession,
  pickTip,
  readSeenTips,
  tipShownThisSession,
} from "./didYouKnowModel";
import {
  STAR_ASK_WIN_EVENT,
  markStarAskDone,
  markStarAsked,
  recordDayOpened,
  starAskDue,
} from "./starAskModel";
import { useUiTranslation } from "../../i18n";

// Long enough for the page to settle before anything else asks for attention.
export const TIP_DELAY_MS = 6000;
// After the person leaves the page a render finished on, long enough for the
// next page to settle first.
export const STAR_ASK_AFTER_WIN_MS = 4000;
const DIALOG_RETRY_MS = 5000;
// The theme's wide letter spacing would break each label onto two lines; in
// longer languages the row wraps instead, between buttons.
const starButtonSx = { textTransform: "none", whiteSpace: "nowrap", letterSpacing: 0.2, minWidth: 0, px: 1 };

// Only the stock brand asks; a downstream brand.jsx leaves the flag out.
const STOCK_STAR_REPO = brand.askForGithubStar ? brand.supportLinks?.githubRepo || null : null;

const dialogOpen = () =>
  typeof document !== "undefined" && Boolean(document.querySelector(".MuiDialog-root:not(.MuiModal-hidden)"));

/** What a tip's "Show me" does when it is not a page link. */
export const TIP_ACTIONS = {
  shortcuts: () => window.dispatchEvent(new Event(SHOW_SHORTCUTS_EVENT)),
  "floating-chat": () => useFloatingChatStore.getState().setIsOpen(true),
};

// A row of its own in the page layout. Floating over the page it covered whatever
// was at the bottom left there, such as Image Gen's Install.
const stripSx = {
  flexShrink: 0,
  display: "flex",
  flexWrap: "wrap",
  alignItems: "center",
  columnGap: 1.5,
  rowGap: 0.25,
  px: 2,
  py: 0.5,
  borderTop: 1,
  borderColor: "divider",
  bgcolor: "background.paper",
};

/** The row, which tells the floating chat button how far to move up (--tip-row-height). */
const Strip = ({ label, children }) => {
  const ref = useRef(null);
  useEffect(() => {
    const { style } = document.documentElement;
    const measure = () => style.setProperty("--tip-row-height", `${ref.current?.offsetHeight || 0}px`);
    const observer = new ResizeObserver(measure);
    observer.observe(ref.current);
    measure();
    return () => {
      observer.disconnect();
      style.removeProperty("--tip-row-height");
    };
  }, []);
  return (
    <Box ref={ref} role="region" aria-label={label} sx={stripSx}>
      {children}
    </Box>
  );
};

/** The icon, title and sentence; the sentence takes the width that is left. */
const StripText = ({ icon: Icon, title, children }) => (
  <Box sx={{ display: "flex", alignItems: "center", gap: 1, flex: "1 1 260px", minWidth: 0 }}>
    <Icon sx={{ fontSize: 16, color: "primary.main", flexShrink: 0 }} />
    <Typography variant="body2" sx={{ color: "text.primary", lineHeight: 1.4, minWidth: 0 }}>
      <Box component="span" sx={{ fontWeight: 700, mr: 1 }}>
        {title}
      </Box>
      {children}
    </Typography>
  </Box>
);

/**
 * A "Did you know" strip between the page and the footer bar, one per browser
 * session. The page gives up the strip's height, so the strip never lies on a
 * control. It waits for the first-run profile choice, stays off while the update
 * notice is up and off chat pages. Settings → General turns it off, as does
 * "Don't show tips".
 *
 * The same strip asks, at most twice ever, for a star on GitHub: after a
 * render finishes when no card is showing, or in place of the session's tip
 * once a render has finished or on the third day of use (starAskModel.js). A
 * render's result is on screen where it finished, so the ask waits until the
 * person moves on from that page.
 *
 * @param {{tips?: Array<object>, delayMs?: number, starRepoUrl?: string|null, starDelayMs?: number}} props
 *   All four are test seams.
 */
const DidYouKnowTip = ({
  tips = TIPS,
  delayMs = TIP_DELAY_MS,
  starRepoUrl = STOCK_STAR_REPO,
  starDelayMs = STAR_ASK_AFTER_WIN_MS,
}) => {
  const { t } = useUiTranslation();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const { tipsEnabled, setTipsEnabled, ready, updateNoticeVisible, profile } = useAppStore(
    useShallow((s) => ({
      tipsEnabled: s.tipsEnabled,
      setTipsEnabled: s.setTipsEnabled,
      ready: s.systemInfoLoaded && !s.profileFirstRun,
      updateNoticeVisible: s.updateNoticeVisible,
      profile: s.profile,
    })),
  );
  const [tip, setTip] = useState(null);
  const [starAsk, setStarAsk] = useState(false);
  // The page a render just finished on; the ask is held while it is open.
  const [heldWinPath, setHeldWinPath] = useState(null);
  const onChatPage = isFloatingChatHiddenRoute(pathname, chatSurfacesFor(profile));
  const hiddenRoutes = profile?.hidden_routes;
  const latest = useRef({});
  latest.current = { tipsEnabled, ready, tip, starAsk, onChatPage, updateNoticeVisible, pathname, heldWinPath };

  const showStarAsk = useCallback(() => {
    markTipShownThisSession();
    markStarAsked();
    setStarAsk(true);
  }, []);

  useEffect(() => {
    if (starRepoUrl) recordDayOpened();
  }, [starRepoUrl]);

  useEffect(() => {
    if (!tipsEnabled || !ready || tip || starAsk || onChatPage || tipShownThisSession()) return undefined;
    let timer = null;
    const attempt = () => {
      if (dialogOpen()) {
        timer = setTimeout(attempt, DIALOG_RETRY_MS);
        return;
      }
      if (starRepoUrl && starAskDue()) {
        if (latest.current.heldWinPath === latest.current.pathname) {
          timer = setTimeout(attempt, DIALOG_RETRY_MS);
          return;
        }
        showStarAsk();
        return;
      }
      const next = pickTip(tips, readSeenTips(), { hiddenRoutes });
      if (!next) return;
      markTipShownThisSession();
      markTipSeen(next.id);
      setTip(next);
    };
    timer = setTimeout(attempt, delayMs);
    return () => clearTimeout(timer);
  }, [tipsEnabled, ready, tip, starAsk, onChatPage, tips, hiddenRoutes, delayMs, starRepoUrl, showStarAsk]);

  // A finished render asks once the person has left the page it finished on
  // (its result is on screen there) and the slot is free; otherwise the next
  // session's card does.
  useEffect(() => {
    if (!starRepoUrl) return undefined;
    const onWin = () => setHeldWinPath(latest.current.pathname);
    window.addEventListener(STAR_ASK_WIN_EVENT, onWin);
    return () => window.removeEventListener(STAR_ASK_WIN_EVENT, onWin);
  }, [starRepoUrl]);

  useEffect(() => {
    if (!starRepoUrl || heldWinPath === null || pathname === heldWinPath) return undefined;
    const timer = setTimeout(() => {
      setHeldWinPath(null);
      const s = latest.current;
      const slotFree = s.tipsEnabled && s.ready && !s.tip && !s.starAsk && !s.onChatPage && !s.updateNoticeVisible;
      if (slotFree && !dialogOpen() && starAskDue()) showStarAsk();
    }, starDelayMs);
    return () => clearTimeout(timer);
  }, [starRepoUrl, heldWinPath, pathname, starDelayMs, showStarAsk]);

  const close = useCallback(() => setTip(null), []);

  const nextTip = useCallback(() => {
    const next = pickTip(tips, readSeenTips(), { hiddenRoutes, excludeId: tip?.id });
    if (!next) return;
    markTipSeen(next.id);
    setTip(next);
  }, [tips, hiddenRoutes, tip]);

  const stopTips = useCallback(() => {
    setTipsEnabled(false);
    setTip(null);
  }, [setTipsEnabled]);

  const showMe = useCallback(() => {
    if (!tip) return;
    if (tip.route) navigate(tip.route);
    TIP_ACTIONS[tip.action]?.();
    setTip(null);
  }, [tip, navigate]);

  const starNow = useCallback(() => {
    window.open(starRepoUrl, "_blank", "noopener,noreferrer");
    markStarAskDone();
    setStarAsk(false);
  }, [starRepoUrl]);

  // "Later" and the close button leave one more ask, a few days of use away.
  const starLater = useCallback(() => setStarAsk(false), []);

  const starNever = useCallback(() => {
    markStarAskDone();
    setStarAsk(false);
  }, []);

  if ((!tip && !starAsk) || !tipsEnabled || updateNoticeVisible || onChatPage) return null;

  if (starAsk) {
    const appName = brand.appName;
    return (
      <Strip label={t("layoutCommon.starAsk.regionLabel")}>
        <StripText icon={StarBorderIcon} title={t("layoutCommon.starAsk.title", { appName })}>
          {t("layoutCommon.starAsk.text", { appName })}
        </StripText>
        <Box sx={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 0.25, ml: "auto" }}>
          <Button
            size="small"
            variant="contained"
            disableElevation
            startIcon={<StarBorderIcon sx={{ fontSize: 16 }} />}
            onClick={starNow}
            sx={starButtonSx}
          >
            {t("layoutCommon.starAsk.star")}
          </Button>
          <Button size="small" onClick={starLater} sx={starButtonSx}>
            {t("layoutCommon.starAsk.later")}
          </Button>
          <Button size="small" color="inherit" onClick={starNever} sx={{ ...starButtonSx, color: "text.secondary" }}>
            {t("layoutCommon.starAsk.never")}
          </Button>
          <IconButton size="small" aria-label={t("layoutCommon.starAsk.close")} onClick={starLater} sx={{ p: 0.25 }}>
            <CloseIcon sx={{ fontSize: 16 }} />
          </IconButton>
        </Box>
      </Strip>
    );
  }

  const hasShowMe = Boolean(tip.route || TIP_ACTIONS[tip.action]);

  return (
    <Strip label={t("layoutCommon.didYouKnow.regionLabel")}>
      <StripText icon={LightbulbOutlinedIcon} title={t("layoutCommon.didYouKnow.title")}>
        <span>{tip.text}</span>
      </StripText>
      <Box sx={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 0.25, ml: "auto" }}>
        {hasShowMe && (
          <Button size="small" onClick={showMe} sx={{ textTransform: "none" }}>
            {t("layoutCommon.didYouKnow.showMe")}
          </Button>
        )}
        <Button size="small" onClick={nextTip} sx={{ textTransform: "none" }}>
          {t("layoutCommon.didYouKnow.nextTip")}
        </Button>
        <Button size="small" color="inherit" onClick={stopTips} sx={{ textTransform: "none", color: "text.secondary" }}>
          {t("layoutCommon.didYouKnow.stopTips")}
        </Button>
        <IconButton size="small" aria-label={t("layoutCommon.didYouKnow.closeTip")} onClick={close} sx={{ p: 0.25 }}>
          <CloseIcon sx={{ fontSize: 16 }} />
        </IconButton>
      </Box>
    </Strip>
  );
};

export default DidYouKnowTip;
