import React, { useState } from "react";
import PropTypes from "prop-types";
import { Box, Typography } from "@mui/material";
import { ActionButton } from "../settings/ui";
import { notifyNetworkAccessChanged } from "../../api/networkAccess";
import { getNetworkAccess, updateNetworkAccess } from "../../api/settingsService";
import { describeChangeFailure } from "../common/NetworkAccessNotice";
import {
  enabledText,
  enableLabel,
  enableTooltip,
  searchLabel,
  searchSentTooltip,
  searchTooltip,
  WEB_SEARCH_OFFER_SEARCH,
} from "./webSearchOffer";
import { useUiTranslation } from "../../i18n";

/**
 * The offer under a reply. Taking it is an action, so it is the kit's neutral
 * ActionButton rather than a SettingChip (a pill reads as on/off state).
 *
 * "search": calls onSearch(query) once and then stays disabled; onSearch
 * returns false when the chat could not send, which leaves it available.
 * Without onSearch there is no way to send, so nothing is shown.
 * "enable_web_access": web search cannot run here. One click sets Network
 * Access to Internet with Web search on, then sends the search the "search"
 * offer would have sent (when the chat can send).
 */
const WebSearchOfferChip = ({ offer, onSearch }) => {
  useUiTranslation();
  const [sent, setSent] = useState(false);
  // { busy } while changing it, { done, sent } after, { error } when refused.
  const [enabling, setEnabling] = useState(null);

  if (offer.action === WEB_SEARCH_OFFER_SEARCH) {
    if (!onSearch) return null;
    return (
      <Box sx={{ mt: 0.75 }}>
        <ActionButton
          data-testid="web-search-offer"
          disabled={sent}
          tooltip={sent ? searchSentTooltip() : searchTooltip()}
          onClick={() => {
            if (sent) return;
            setSent(onSearch(offer.query) !== false);
          }}
        >
          {searchLabel()}
        </ActionButton>
      </Box>
    );
  }

  const enable = async () => {
    if (enabling?.busy || enabling?.done) return;
    setEnabling({ busy: true });
    try {
      const current = await getNetworkAccess();
      const changes = { web_search: true };
      if (current?.mode !== "internet") changes.mode = "internet";
      const next = await updateNetworkAccess(changes);
      notifyNetworkAccessChanged(next);
    } catch (error) {
      setEnabling({ error: describeChangeFailure(error) });
      return;
    }
    const searched = onSearch ? onSearch(offer.query) !== false : false;
    setEnabling({ done: true, sent: searched });
  };

  const note = enabling?.error || (enabling?.done ? enabledText(enabling.sent) : null);

  return (
    <Box sx={{ mt: 0.75 }}>
      <ActionButton
        data-testid="web-search-offer"
        onClick={enable}
        loading={Boolean(enabling?.busy)}
        disabled={Boolean(enabling?.done)}
        tooltip={enableTooltip()}
      >
        {enableLabel()}
      </ActionButton>
      {note && (
        <Typography
          variant="caption"
          data-testid="web-search-offer-hint"
          sx={{
            color: enabling?.error ? "error.main" : "text.secondary",
            display: "block",
            mt: 0.5,
            fontSize: "0.7rem",
          }}
        >
          {note}
        </Typography>
      )}
    </Box>
  );
};

WebSearchOfferChip.propTypes = {
  offer: PropTypes.shape({
    action: PropTypes.string.isRequired,
    query: PropTypes.string.isRequired,
  }).isRequired,
  onSearch: PropTypes.func,
};

export default WebSearchOfferChip;
