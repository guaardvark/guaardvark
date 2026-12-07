// frontend/src/components/settings/ReportProblemSection.jsx
// Settings → About → Report a problem. Builds the report zip, saves it as a
// download and says what to do with it. Nothing is sent: the person opens the
// issue and attaches the file themselves.

import React, { useState } from "react";
import { Box, Typography } from "@mui/material";
import { downloadProblemReport, issueUrl } from "../../api/reportService";
import { SUPPORT_LINKS } from "../../config/constants";
import { ActionButton, Cluster, Hint, Line } from "./ui";
import { useUiTranslation } from "../../i18n";

const K = "settingsSections.reportProblem";

const ReportProblemSection = ({ showMessage }) => {
  const { t } = useUiTranslation();
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(null);
  const link = issueUrl(SUPPORT_LINKS?.githubRepo);

  const build = async () => {
    setBusy(true);
    try {
      setSaved(await downloadProblemReport());
    } catch (err) {
      showMessage?.(t(`${K}.failed`, { error: err.message }), "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Cluster label={t(`${K}.label`)} help={t(`${K}.help`)}>
      <Line>
        <ActionButton onClick={build} loading={busy} disabled={busy} data-testid="report-problem-build">
          {t(`${K}.button`)}
        </ActionButton>
      </Line>
      {saved && (
        <Box data-testid="report-problem-steps">
          <Typography variant="body2">{t(`${K}.saved`, { file: saved })}</Typography>
          <Box component="ol" sx={{ pl: 2.5, my: 0.5, fontSize: "0.8125rem" }}>
            <li>{t(`${K}.stepRead`)}</li>
            <li>
              {t(`${K}.stepOpen`)}{" "}
              {link && (
                <a href={link} target="_blank" rel="noopener noreferrer" data-testid="report-problem-issue">
                  {t(`${K}.openIssue`)}
                </a>
              )}
            </li>
            <li>{t(`${K}.stepAttach`)}</li>
          </Box>
          <Hint>{t(`${K}.nothingSent`)}</Hint>
        </Box>
      )}
    </Cluster>
  );
};

export default ReportProblemSection;
