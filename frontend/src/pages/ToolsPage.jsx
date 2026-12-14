// frontend/src/pages/ToolsPage.jsx
// Tools Management Page - View, test, and manage agent tools
// Version 1.1 - Added list view with sortable table
/* eslint-env browser */

import React, { useEffect, useState } from "react";
import PageLayout from "../components/layout/PageLayout";
import {
  Box,
  Typography,
  Grid,
  Button,
  CircularProgress,
  Card,
  CardContent,
  CardActions,
  IconButton,
  Tooltip,
  Chip,
  Alert,
  TextField,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Paper,
  Divider,
  InputAdornment,
  ToggleButtonGroup,
  ToggleButton,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TableSortLabel,
} from "@mui/material";
import {
  Refresh,
  PlayArrow,
  Search,
  ContentCopy,
  CheckCircle,
  Error as ErrorIcon,
  Build,
  Category,
  ViewList,
  ViewModule,
} from "@mui/icons-material";
import {
  getTools,
  executeTool,
  getToolSchemas,
  getToolCategories,
} from "../api/toolsService";
import AlertSnackbar from "../components/common/AlertSnackbar";
import EntityContextMenu from "../components/common/EntityContextMenu";
import useContextMenu from "../hooks/useContextMenu";
import copyText from "../utils/copyText";
import { ApiKeyRefusalAlert } from "../components/common/ApiKeyRefusalNotice";
import { useStatus } from "../contexts/StatusContext";
import { ContextualLoader } from "../components/common/LoadingStates";
import { CardWorkspace } from "../components/board";
import AlwaysApprovedToolsPanel from "../components/tools/AlwaysApprovedToolsPanel";
import { useUiTranslation } from "../i18n";

// A parameter the test dialog has no value for yet. A false checkbox or a
// 0 counts as a value; only an empty field does not.
const isBlank = (value) => value === "" || value === null || value === undefined;

// Names of the tool's required parameters still blank in the dialog; Execute
// stays off while any remain, so the API's "missing parameters" refusal is
// never the first the person hears of them.
const missingRequiredParams = (tool, params) =>
  Object.entries(tool?.parameters || {})
    .filter(([name, param]) => param.required && isBlank(params?.[name]))
    .map(([name]) => name);

const ToolsPage = () => {
  const { t } = useUiTranslation();
  const { activeModel, isLoadingModel, modelError } = useStatus();
  // State
  const [tools, setTools] = useState([]);
  const [categories, setCategories] = useState({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [selectedTool, setSelectedTool] = useState(null);
  const [testDialogOpen, setTestDialogOpen] = useState(false);
  const [testParams, setTestParams] = useState({});
  const [testResult, setTestResult] = useState(null);
  const [testLoading, setTestLoading] = useState(false);
  const [schemaFormat, setSchemaFormat] = useState("xml");
  const [schemas, setSchemas] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [snackbar, setSnackbar] = useState({
    open: false,
    message: "",
    severity: "info",
  });
  const [viewMode, setViewMode] = useState(() => {
    return localStorage.getItem("toolsPageViewMode") || "card";
  });
  const [orderBy, setOrderBy] = useState("name");
  const toolMenu = useContextMenu();
  const [order, setOrder] = useState("asc");

  // Load tools on mount
  useEffect(() => {
    loadTools();
    loadCategories();
  }, []);

  const loadTools = async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await getTools();
      if (response.success) {
        setTools(response.tools || []);
      } else {
        setError(response.error || t("tools.loadFailed"));
      }
    } catch (err) {
      setError(err.message || t("tools.loadFailed"));
    } finally {
      setLoading(false);
    }
  };

  const loadCategories = async () => {
    try {
      const response = await getToolCategories();
      if (response.success) {
        setCategories(response.categories || {});
      }
    } catch (err) {
      console.error("Failed to load categories:", err);
    }
  };

  const loadSchemas = async (format, isCurrent = () => true) => {
    try {
      const response = await getToolSchemas(format);
      if (response.success && isCurrent()) {
        setSchemas(response.schemas || "");
      }
    } catch (err) {
      console.error("Failed to load schemas:", err);
    }
  };

  // XML then JSON clicked quickly: a late XML answer must not show under JSON.
  useEffect(() => {
    let current = true;
    loadSchemas(schemaFormat, () => current);
    return () => { current = false; };
  }, [schemaFormat]);

  const handleTestTool = (tool) => {
    setSelectedTool(tool);
    // Initialize params with defaults
    const initialParams = {};
    Object.entries(tool.parameters || {}).forEach(([name, param]) => {
      if (param.default !== null && param.default !== undefined) {
        initialParams[name] = param.default;
      } else if (param.type === "int") {
        initialParams[name] = param.required ? 1 : "";
      } else if (param.type === "bool") {
        initialParams[name] = false;
      } else {
        initialParams[name] = "";
      }
    });
    setTestParams(initialParams);
    setTestResult(null);
    setTestDialogOpen(true);
  };

  const handleExecuteTest = async () => {
    if (!selectedTool) return;

    setTestLoading(true);
    setTestResult(null);

    try {
      // Convert string numbers to actual numbers
      const processedParams = {};
      Object.entries(testParams).forEach(([key, value]) => {
        const paramDef = selectedTool.parameters[key];
        if (paramDef?.type === "int" && value !== "") {
          processedParams[key] = parseInt(value, 10);
        } else if (paramDef?.type === "bool") {
          processedParams[key] = value === true || value === "true";
        } else if (value !== "" && value !== null && value !== undefined) {
          processedParams[key] = value;
        }
      });

      const response = await executeTool(selectedTool.name, processedParams);
      setTestResult(response);

      if (response.success && response.result?.success) {
        setSnackbar({
          open: true,
          message: t("tools.test.succeeded"),
          severity: "success",
        });
      } else {
        setSnackbar({
          open: true,
          message: response.result?.error || t("tools.test.executionFailed"),
          severity: "error",
        });
      }
    } catch (err) {
      // err.authRefused: running a tool here needs the Guaardvark machine or
      // this install's API key; err.message says which.
      setTestResult({ success: false, error: err.message, authRefused: err.authRefused || null });
      if (!err.authRefused) {
        setSnackbar({
          open: true,
          message: err.message || t("tools.test.executionFailed"),
          severity: "error",
        });
      }
    } finally {
      setTestLoading(false);
    }
  };

  const copyToClipboard = async (text) => {
    // copyText falls back to execCommand: navigator.clipboard is absent over plain http on the LAN.
    const ok = await copyText(text);
    setSnackbar({
      open: true,
      message: ok ? t("tools.copied") : t("tools.copyFailed"),
      severity: ok ? "success" : "error",
    });
  };

  const getCategoryColor = (category) => {
    const colors = {
      content: "primary",
      generation: "secondary",
      code: "warning",
      other: "default",
    };
    return colors[category] || "default";
  };

  const getToolCategory = (toolName) => {
    for (const [cat, toolList] of Object.entries(categories)) {
      if (toolList.includes(toolName)) return cat;
    }
    return "other";
  };

  const handleViewModeChange = (event, newView) => {
    if (newView) {
      setViewMode(newView);
      localStorage.setItem("toolsPageViewMode", newView);
    }
  };

  const handleSortRequest = (property) => {
    const isAsc = orderBy === property && order === "asc";
    setOrder(isAsc ? "desc" : "asc");
    setOrderBy(property);
  };

  const sortTools = (toolsArray) => {
    return [...toolsArray].sort((a, b) => {
      let aValue, bValue;
      if (orderBy === "name") {
        aValue = a.name.toLowerCase();
        bValue = b.name.toLowerCase();
      } else if (orderBy === "category") {
        aValue = getToolCategory(a.name);
        bValue = getToolCategory(b.name);
      } else if (orderBy === "params") {
        aValue = Object.keys(a.parameters || {}).length;
        bValue = Object.keys(b.parameters || {}).length;
      } else {
        aValue = a[orderBy] || "";
        bValue = b[orderBy] || "";
      }
      if (order === "asc") {
        return aValue < bValue ? -1 : aValue > bValue ? 1 : 0;
      }
      return aValue > bValue ? -1 : aValue < bValue ? 1 : 0;
    });
  };

  const filteredTools = tools.filter(
    (tool) =>
      tool.name.toLowerCase().includes(searchQuery.toLowerCase()) ||
      tool.description.toLowerCase().includes(searchQuery.toLowerCase())
  );

  const sortedFilteredTools = sortTools(filteredTools);
  const missingParams = missingRequiredParams(selectedTool, testParams);

  // Render tool card
  const renderToolCard = (tool) => {
    const category = getToolCategory(tool.name);
    const requiredParams = Object.entries(tool.parameters || {}).filter(
      ([, p]) => p.required
    );
    const optionalParams = Object.entries(tool.parameters || {}).filter(
      ([, p]) => !p.required
    );

    return (
      <Card
        key={tool.name}
        onContextMenu={(e) => toolMenu.open(e, tool)}
        sx={{
          height: "100%",
          display: "flex",
          flexDirection: "column",
          "&:hover": { boxShadow: 4 },
        }}
      >
        <CardContent sx={{ flexGrow: 1 }}>
          <Box sx={{ display: "flex", alignItems: "center", gap: 1, mb: 1 }}>
            <Build fontSize="small" color="action" />
            <Typography variant="h6" component="div" sx={{ flexGrow: 1, minWidth: 0, overflowWrap: "anywhere" }}>
              {/* A long name wraps after an underscore rather than mid-word. */}
              {tool.name.split("_").map((part, idx) => (
                <React.Fragment key={idx}>
                  {idx > 0 && (
                    <>
                      _<wbr />
                    </>
                  )}
                  {part}
                </React.Fragment>
              ))}
            </Typography>
            <Chip
              label={category}
              size="small"
              color={getCategoryColor(category)}
              sx={{ flexShrink: 0 }}
            />
          </Box>

          <Typography
            variant="body2"
            sx={{ color: "text.secondary", mb: 2, minHeight: 40 }}
          >
            {tool.description}
          </Typography>

          <Divider sx={{ my: 1 }} />

          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {t("tools.parameters")}:
          </Typography>

          <Box sx={{ mt: 1 }}>
            {requiredParams.length > 0 && (
              <Box sx={{ mb: 1 }}>
                {requiredParams.map(([name]) => (
                  <Chip
                    key={name}
                    label={`${name}*`}
                    size="small"
                    sx={{ mr: 0.5, mb: 0.5 }}
                    color="error"
                    variant="outlined"
                  />
                ))}
              </Box>
            )}
            {optionalParams.length > 0 && (
              <Box>
                {optionalParams.map(([name]) => (
                  <Chip
                    key={name}
                    label={name}
                    size="small"
                    sx={{ mr: 0.5, mb: 0.5 }}
                    variant="outlined"
                  />
                ))}
              </Box>
            )}
          </Box>
        </CardContent>

        <CardActions sx={{ justifyContent: "space-between", px: 2, pb: 2 }}>
          <Button
            size="small"
            startIcon={<PlayArrow />}
            onClick={() => handleTestTool(tool)}
            variant="contained"
          >
            {t("tools.card.test")}
          </Button>
          <Tooltip title={t("tools.copyName")}>
            <IconButton size="small" onClick={() => copyToClipboard(tool.name)}>
              <ContentCopy fontSize="small" />
            </IconButton>
          </Tooltip>
        </CardActions>
      </Card>
    );
  };

  // Render tools table (list view)
  const renderToolTable = () => {
    return (
      <TableContainer component={Paper} sx={{ maxHeight: 600 }}>
        <Table stickyHeader size="small">
          <TableHead>
            <TableRow>
              <TableCell sx={{ fontWeight: "bold", width: 200 }}>
                <TableSortLabel
                  active={orderBy === "name"}
                  direction={orderBy === "name" ? order : "asc"}
                  onClick={() => handleSortRequest("name")}
                >
                  {t("tools.table.name")}
                </TableSortLabel>
              </TableCell>
              <TableCell sx={{ fontWeight: "bold", width: 120 }}>
                <TableSortLabel
                  active={orderBy === "category"}
                  direction={orderBy === "category" ? order : "asc"}
                  onClick={() => handleSortRequest("category")}
                >
                  {t("tools.table.category")}
                </TableSortLabel>
              </TableCell>
              <TableCell sx={{ fontWeight: "bold" }}>{t("tools.table.description")}</TableCell>
              <TableCell sx={{ fontWeight: "bold", width: 100 }}>
                <TableSortLabel
                  active={orderBy === "params"}
                  direction={orderBy === "params" ? order : "asc"}
                  onClick={() => handleSortRequest("params")}
                >
                  {t("tools.table.params")}
                </TableSortLabel>
              </TableCell>
              <TableCell sx={{ fontWeight: "bold", width: 120 }} align="right">
                {t("tools.table.actions")}
              </TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {sortedFilteredTools.map((tool) => {
              const category = getToolCategory(tool.name);
              const requiredParams = Object.entries(tool.parameters || {}).filter(
                ([, p]) => p.required
              );
              const optionalParams = Object.entries(tool.parameters || {}).filter(
                ([, p]) => !p.required
              );
              const totalParams = Object.keys(tool.parameters || {}).length;

              return (
                <TableRow
                  key={tool.name}
                  hover
                  onContextMenu={(e) => toolMenu.open(e, tool)}
                  sx={{ "&:hover": { cursor: "pointer" } }}
                >
                  <TableCell>
                    <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
                      <Build fontSize="small" color="action" />
                      <Typography variant="body2" sx={{ fontWeight: "medium" }}>
                        {tool.name}
                      </Typography>
                    </Box>
                  </TableCell>
                  <TableCell>
                    <Chip
                      label={category}
                      size="small"
                      color={getCategoryColor(category)}
                    />
                  </TableCell>
                  <TableCell>
                    <Typography
                      variant="body2"
                      sx={{
                        color: "text.secondary",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                        maxWidth: 400
                      }}
                    >
                      {tool.description}
                    </Typography>
                  </TableCell>
                  <TableCell>
                    <Tooltip
                      title={
                        <Box>
                          {requiredParams.length > 0 && (
                            <Box>
                              {t("tools.table.requiredList", { params: requiredParams.map(([n]) => n).join(", ") })}
                            </Box>
                          )}
                          {optionalParams.length > 0 && (
                            <Box>
                              {t("tools.table.optionalList", { params: optionalParams.map(([n]) => n).join(", ") })}
                            </Box>
                          )}
                        </Box>
                      }
                    >
                      <Box sx={{ display: "flex", gap: 0.5 }}>
                        {requiredParams.length > 0 && (
                          <Chip
                            label={t("tools.table.requiredCount", { count: requiredParams.length })}
                            size="small"
                            color="error"
                            variant="outlined"
                          />
                        )}
                        {optionalParams.length > 0 && (
                          <Chip
                            label={t("tools.table.optionalCount", { count: optionalParams.length })}
                            size="small"
                            variant="outlined"
                          />
                        )}
                        {totalParams === 0 && (
                          <Typography variant="body2" sx={{ color: "text.secondary" }}>
                            {t("tools.table.noParams")}
                          </Typography>
                        )}
                      </Box>
                    </Tooltip>
                  </TableCell>
                  <TableCell align="right">
                    <Box sx={{ display: "flex", justifyContent: "flex-end", gap: 0.5 }}>
                      <Tooltip title={t("tools.table.testTool")}>
                        <IconButton
                          size="small"
                          color="primary"
                          onClick={() => handleTestTool(tool)}
                        >
                          <PlayArrow fontSize="small" />
                        </IconButton>
                      </Tooltip>
                      <Tooltip title={t("tools.copyName")}>
                        <IconButton
                          size="small"
                          onClick={() => copyToClipboard(tool.name)}
                        >
                          <ContentCopy fontSize="small" />
                        </IconButton>
                      </Tooltip>
                    </Box>
                  </TableCell>
                </TableRow>
              );
            })}
            {sortedFilteredTools.length === 0 && (
              <TableRow>
                <TableCell colSpan={5} align="center" sx={{ py: 4 }}>
                  <Typography sx={{ color: "text.secondary" }}>
                    {t("tools.noMatch", { query: searchQuery })}
                  </Typography>
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </TableContainer>
    );
  };

  return (
    <PageLayout
      title={t("tools.title")}
      variant="standard"
      actions={
        <Button
          size="small"
          startIcon={<Refresh />}
          onClick={loadTools}
          disabled={loading}
        >
          {t("common.refresh")}
        </Button>
      }
      modelStatus
      activeModel={isLoadingModel ? t("common.loading") : modelError ? t("common.error") : activeModel}
    >
      {/* Error Display */}
      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
          {error}
        </Alert>
      )}

      {/* The three sections are cards on the shared board. */}
      <CardWorkspace
        boardKey="tools"
        version={2}
        cards={[
          {
            id: "tools",
            title: t("tools.tabs.tools", { count: tools.length }),
            layout: { x: 0, y: 0, w: 110, h: 90 },
            body: (
              <Box sx={{ p: 1.5 }}>
          {/* Search and View Toggle */}
          <Box sx={{ display: "flex", gap: 2, mb: 3, alignItems: "center" }}>
            <TextField
              fullWidth
              placeholder={t("tools.searchPlaceholder")}
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              slotProps={{
                input: {
                  startAdornment: (
                    <InputAdornment position="start">
                      <Search />
                    </InputAdornment>
                  ),
                }
              }}
            />
            <ToggleButtonGroup
              value={viewMode}
              exclusive
              onChange={handleViewModeChange}
              size="small"
              aria-label={t("tools.view.label")}
            >
              <ToggleButton value="card" aria-label={t("tools.view.cardLabel")}>
                <Tooltip title={t("tools.view.card")}>
                  <ViewModule />
                </Tooltip>
              </ToggleButton>
              <ToggleButton value="list" aria-label={t("tools.view.listLabel")}>
                <Tooltip title={t("tools.view.list")}>
                  <ViewList />
                </Tooltip>
              </ToggleButton>
            </ToggleButtonGroup>
          </Box>

          {/* Tools Display */}
          {loading ? (
            <Box sx={{ display: "flex", justifyContent: "center", py: 4 }}>
              <ContextualLoader loading message={t("tools.loading")} showProgress={false} inline />
            </Box>
          ) : viewMode === "card" ? (
            <Grid container spacing={3}>
              {sortedFilteredTools.map((tool) => (
                <Grid key={tool.name} size={{ xs: 12, sm: 6, md: 4 }}>
                  {renderToolCard(tool)}
                </Grid>
              ))}
              {sortedFilteredTools.length === 0 && (
                <Grid size={12}>
                  <Typography
                    sx={{ color: "text.secondary", textAlign: "center", py: 4 }}
                  >
                    {t("tools.noMatch", { query: searchQuery })}
                  </Typography>
                </Grid>
              )}
            </Grid>
          ) : (
            renderToolTable()
          )}
              </Box>
            ),
          },
          {
            id: "schemas",
            title: t("tools.tabs.schemas"),
            layout: { x: 110, y: 0, w: 65, h: 30 },
            body: (
              <Box sx={{ p: 1.5 }}>
        <Box>
          <Box sx={{ display: "flex", gap: 2, mb: 2 }}>
            <Button
              variant={schemaFormat === "xml" ? "contained" : "outlined"}
              onClick={() => setSchemaFormat("xml")}
            >
              XML
            </Button>
            <Button
              variant={schemaFormat === "json" ? "contained" : "outlined"}
              onClick={() => setSchemaFormat("json")}
            >
              JSON
            </Button>
            <Box sx={{ flexGrow: 1 }} />
            <Button
              startIcon={<ContentCopy />}
              onClick={() => copyToClipboard(schemas)}
            >
              {t("tools.schemas.copyAll")}
            </Button>
          </Box>
          <Paper
            sx={{
              p: 2,
              bgcolor: "grey.900",
              color: "grey.100",
              fontFamily: "monospace",
              fontSize: 12,
              whiteSpace: "pre-wrap",
              maxHeight: 600,
              overflow: "auto",
            }}
          >
            {schemas || t("tools.schemas.loading")}
          </Paper>
        </Box>
              </Box>
            ),
          },
          {
            id: "categories",
            title: t("tools.tabs.categories"),
            layout: { x: 110, y: 30, w: 65, h: 30 },
            body: (
              <Box sx={{ p: 1.5 }}>
        <Grid container spacing={3}>
          {Object.entries(categories).map(([category, toolList]) => (
            <Grid key={category} size={{ xs: 12, md: 6 }}>
              <Card>
                <CardContent>
                  <Box sx={{ display: "flex", alignItems: "center", gap: 1, mb: 2 }}>
                    <Category />
                    <Typography variant="h6" sx={{ textTransform: "capitalize" }}>
                      {category}
                    </Typography>
                    <Chip label={toolList.length} size="small" />
                  </Box>
                  <Box>
                    {toolList.map((toolName) => (
                      <Chip
                        key={toolName}
                        label={toolName}
                        sx={{ mr: 1, mb: 1 }}
                        onClick={() => {
                          const tool = tools.find((t) => t.name === toolName);
                          if (tool) handleTestTool(tool);
                        }}
                        onContextMenu={(e) => {
                          const tool = tools.find((t) => t.name === toolName);
                          if (tool) toolMenu.open(e, tool);
                        }}
                        clickable
                      />
                    ))}
                  </Box>
                </CardContent>
              </Card>
            </Grid>
          ))}
        </Grid>
              </Box>
            ),
          },
          {
            id: "chat_tools",
            title: t("approvals.tabs.chatTools"),
            layout: { x: 110, y: 60, w: 65, h: 30 },
            body: (
              <AlwaysApprovedToolsPanel
                showMessage={(message, severity = "success") => setSnackbar({ open: true, message, severity })}
              />
            ),
          },
        ]}
      />

      <EntityContextMenu
        anchorPosition={toolMenu.anchorPosition}
        onClose={toolMenu.close}
        actions={
          toolMenu.payload
            ? [
                { label: t("tools.menu.test"), onClick: () => handleTestTool(toolMenu.payload) },
                {
                  label: t("tools.copyName"),
                  onClick: () =>
                    copyText(toolMenu.payload.name).then(
                      (ok) => ok && setSnackbar({ open: true, message: t("tools.copied"), severity: "success" }),
                    ),
                },
              ]
            : []
        }
      />

      {/* Test Dialog */}
      <Dialog
        open={testDialogOpen}
        onClose={() => setTestDialogOpen(false)}
        maxWidth="md"
        fullWidth
      >
        <DialogTitle>
          {t("tools.test.title", { name: selectedTool?.name })}
        </DialogTitle>
        <DialogContent>
          {selectedTool && (
            <>
              <Typography variant="body2" sx={{ color: "text.secondary", mb: 3 }}>
                {selectedTool.description}
              </Typography>

              {selectedTool.requires_approval && (
                <Alert severity="warning" sx={{ mb: 3 }}>
                  {t("tools.test.noApprovalWarning")}
                </Alert>
              )}

              <Typography variant="subtitle2" sx={{ mb: 2 }}>
                {t("tools.parameters")}
              </Typography>

              {Object.entries(selectedTool.parameters || {}).map(
                ([name, param]) => {
                  const missing = missingParams.includes(name);
                  return (
                    <TextField
                      key={name}
                      fullWidth
                      label={`${name}${param.required ? " *" : ""}`}
                      helperText={
                        missing
                          ? t("tools.test.requiredHelper", { description: param.description, type: param.type })
                          : `${param.description} (${param.type})`
                      }
                      error={missing}
                      value={testParams[name] || ""}
                      onChange={(e) =>
                        setTestParams((prev) => ({
                          ...prev,
                          [name]: e.target.value,
                        }))
                      }
                      sx={{ mb: 2 }}
                      required={param.required}
                      type={param.type === "int" ? "number" : "text"}
                      multiline={param.type === "string" && name.includes("content")}
                      rows={param.type === "string" && name.includes("content") ? 3 : 1}
                    />
                  );
                }
              )}

              {testResult?.authRefused && (
                <ApiKeyRefusalAlert message={testResult.error} sx={{ mt: 3 }} />
              )}
              {testResult && !testResult.authRefused && (
                <Box sx={{ mt: 3 }}>
                  <Typography variant="subtitle2" sx={{ mb: 1 }}>
                    {t("tools.test.result")}
                  </Typography>
                  <Alert
                    severity={testResult.result?.success ? "success" : "error"}
                    icon={
                      testResult.result?.success ? (
                        <CheckCircle />
                      ) : (
                        <ErrorIcon />
                      )
                    }
                    sx={{ mb: 2 }}
                  >
                    {testResult.result?.success
                      ? t("tools.test.succeeded")
                      : testResult.result?.error || t("tools.test.failed")}
                  </Alert>
                  <Paper
                    sx={{
                      p: 2,
                      bgcolor: "grey.900",
                      color: "grey.100",
                      fontFamily: "monospace",
                      fontSize: 12,
                      whiteSpace: "pre-wrap",
                      maxHeight: 300,
                      overflow: "auto",
                    }}
                  >
                    {JSON.stringify(testResult, null, 2)}
                  </Paper>
                </Box>
              )}
            </>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setTestDialogOpen(false)}>{t("common.close")}</Button>
          <Button
            variant="contained"
            onClick={handleExecuteTest}
            disabled={testLoading || missingParams.length > 0}
            startIcon={testLoading ? <CircularProgress size={16} /> : <PlayArrow />}
          >
            {t("tools.test.execute")}
          </Button>
        </DialogActions>
      </Dialog>

      {/* Snackbar */}
      <AlertSnackbar
        open={snackbar.open}
        message={snackbar.message}
        severity={snackbar.severity}
        onClose={() => setSnackbar((prev) => ({ ...prev, open: false }))}
      />
    </PageLayout>
  );
};

export default ToolsPage;
