// frontend/src/components/modals/TaskActionModal.jsx
// New job and edit dialog for Text, Code file and CSV file jobs. A new job
// starts when created, waits for the night shift or a set time, or is held. A
// waiting job is changed in place, a finished one is saved as a new job, and a
// running one is shown as it is.

import React, { useState, useEffect, useCallback, useRef } from "react";
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  TextField,
  CircularProgress,
  Box,
  Alert,
  Autocomplete,
  Typography,
  IconButton,
  MenuItem,
  Select,
  FormControl,
  InputLabel,
  Stack,
} from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import DownloadIcon from "@mui/icons-material/Download";
import ActionButton from "../settings/ui/ActionButton";
import ChoiceChips from "../settings/ui/ChoiceChips";
import StatusPill from "../settings/ui/StatusPill";
import { Cluster, Hint } from "../settings/ui/SettingsCluster";
import * as apiService from "../../api";
import { getRules } from "../../api/ruleService";
import { getWebsites } from "../../api/websiteService";
import { formatUiError } from "../../utils/uiError";
import { useUnifiedProgress } from "../../contexts/UnifiedProgressContext";
import { translate, uiLocale, useUiTranslation } from "../../i18n";
import { AtTimeDialog } from "../jobs/ScheduleButton";
import { jobPhase } from "../jobs/JobEditorDialog";
import { TEXT_JOB_TYPES } from "../jobs/jobSummary";
import { scheduleJob, WHEN } from "../../api/nightShiftService";

const TEXT_TYPE = "content_generation";

const taskTypes = () => [
  { value: TEXT_TYPE, label: translate("dialogs.taskAction.types.text"), description: translate("dialogs.taskAction.types.textDescription") },
  { value: "code_generation", label: translate("dialogs.taskAction.types.codeGeneration"), description: translate("dialogs.taskAction.types.codeGenerationDescription") },
  { value: "file_generation", label: translate("dialogs.taskAction.types.fileGeneration"), description: translate("dialogs.taskAction.types.fileGenerationDescription") },
];

// Saved jobs of these types run on the same prompt-in, text-out runner as Text,
// so the form shows them as Text and keeps their stored type unless it is changed.
const RUNS_AS_TEXT = TEXT_JOB_TYPES;

/** The type chip a job's stored type is shown under. */
export const formType = (type) => (RUNS_AS_TEXT.has(type) ? TEXT_TYPE : type || "file_generation");

const stamp = () => new Date().toISOString().slice(0, 16).replace("T", "_").replace(/[-:]/g, "");

/** The file a new job of this type writes unless the person names another. */
export const defaultFilename = (type) =>
  type === "code_generation" ? "generated_file.jsx"
    : type === "file_generation" ? `content_${stamp()}.csv`
      : `text_${stamp()}.txt`;

const DEFAULT_FILENAME = /^(generated_file\.jsx|content_\d{8}_\d{4}\.csv|text_\d{8}_\d{4}\.txt)$/;

/** The filename after a type change: a default follows the type, a typed name is kept. */
export const newOutputFilename = (prev, nextType) => {
  const current = (prev.output_filename || "").trim();
  if (current && !DEFAULT_FILENAME.test(current)) return prev.output_filename;
  return defaultFilename(formType(nextType));
};

/** How Page Count and the item list combine, said for the numbers in the form. */
export const pageCountHelp = (t, pageCount, itemsText) => {
  const items = String(itemsText || "").split("\n").filter((line) => line.trim()).length;
  const pages = Number(pageCount) || 0;
  if (!items) return t("dialogs.taskAction.pageCountNoItems");
  if (pages === items) return t("dialogs.taskAction.pageCountOnePerItem");
  if (pages < items) return t("dialogs.taskAction.pageCountFewer", { pages, items });
  return t("dialogs.taskAction.pageCountMore", { pages, items });
};

/**
 * The description to save with a Text or Code file job's prompt. A saved job whose
 * description says something other than its prompt keeps it; otherwise the prompt is used.
 */
export const descriptionToSave = (saved, prompt) => {
  const description = (saved?.description || "").trim();
  const savedPrompt = (saved?.prompt_text || "").trim();
  return savedPrompt && description && description !== savedPrompt ? description : prompt;
};

const TaskActionModal = ({
  open,
  onClose,
  taskData,
  onSave,
  isSaving,
  onTaskCreated, // New callback for when task is created and job started
  defaults = null, // New task only: { project_id, client_id, client_name, website_id } to start from
  header = null, // New Job's choice of what to make, in place of this form's own type chips
  onPromptChange,
}) => {
  const { t } = useUiTranslation();
  const [formData, setFormData] = useState({
    id: null,
    name: "",
    description: "",
    type: "file_generation",
    project_id: "",
    client_name: "",
    target_website: "",
    output_filename: "",
    model_name: "",
    prompt_rule_id: null,
    
    // File generation specific fields
    page_count: 50,
  });

  // When a new job runs: now, in the night shift, at a time ({ when, at }), or held.
  const [runWhen, setRunWhen] = useState({ when: WHEN.NOW });
  const [atOpen, setAtOpen] = useState(false);

  const [formError, setFormError] = useState(null);
  // Lists that could not be loaded (models, rules, websites): their dropdowns
  // are empty then, so say why without blocking the form.
  const [lookupWarnings, setLookupWarnings] = useState({});
  const noteLookup = useCallback((key, text) =>
    setLookupWarnings((prev) => {
      const next = { ...prev };
      if (text) next[key] = text;
      else delete next[key];
      return next;
    }), []);
  const [projects, setProjects] = useState([]);
  const [availableModels, setAvailableModels] = useState([]);
  const [availableRules, setAvailableRules] = useState([]);
  const [availableWebsites, setAvailableWebsites] = useState([]);
  const [isLoadingProjects, setIsLoadingProjects] = useState(false);
  const [isLoadingModels, setIsLoadingModels] = useState(false);
  const [isLoadingRules, setIsLoadingRules] = useState(false);
  const [isLoadingWebsites, setIsLoadingWebsites] = useState(false);
  const [formProjectValue, setFormProjectValue] = useState(null);
  const [formRuleValue, setFormRuleValue] = useState(null);
  const [selectedWebsite, setSelectedWebsite] = useState(null);
  const [isCreatingJob, setIsCreatingJob] = useState(false);
  
  const [fileInfo, setFileInfo] = useState(null);
  const [isLoadingFileInfo, setIsLoadingFileInfo] = useState(false);

  // CSV extras. They still submit when More is closed.
  const [batchItems, setBatchItems] = useState("");
  const [insertContent, setInsertContent] = useState("");
  const [insertPosition, setInsertPosition] = useState("none");
  const [clientWebsite, setClientWebsite] = useState("");

  const [clientNotes, setClientNotes] = useState("");
  const [competitorUrl, setCompetitorUrl] = useState("");
  const [targetWordCount, setTargetWordCount] = useState(1000);
  const [concurrentWorkers, setConcurrentWorkers] = useState(3);
  const [batchSize, setBatchSize] = useState(10);
  const [moreOpen, setMoreOpen] = useState(false);

  // Progress integration
  const { _activeProcesses, getProcess } = useUnifiedProgress();
  
  // Editing needs a saved task. taskData without an id is a template (New Job's
  // quick actions): the form opens in create mode with its values filled in.
  const isEditMode = Boolean(taskData?.id);
  const phase = isEditMode ? jobPhase(taskData) : "draft";
  // Saving makes a new job: from the empty form, or from a finished job's settings.
  const makesNew = phase === "draft" || phase === "finished";
  const isFileGeneration = formData.type === "file_generation";
  const isCodeGeneration = formData.type === "code_generation";
  const isText = formType(formData.type) === TEXT_TYPE;
  // Jobs of other kinds (a scheduled tool, outreach or website job) open here too;
  // the form leaves their prompt and Prompt Rule alone.
  const isFormType = isText || isCodeGeneration || isFileGeneration;
  
  // Get real-time progress data
  const processData = taskData?.job_id ? getProcess(taskData.job_id) : null;
  const realTimeProgress = processData?.progress || 0;
  const realTimeStatus = processData?.status || taskData?.status;
  const isRunning = realTimeStatus === "in-progress" || realTimeStatus === "running" || realTimeStatus === "processing";
  const isCompleted = realTimeStatus === "completed" || realTimeStatus === "complete";
  const isFailed = realTimeStatus === "failed" || realTimeStatus === "error";

  // Fetch data for dropdowns
  const fetchProjects = useCallback(async () => {
    setIsLoadingProjects(true);
    try {
      const projectList = await apiService.getProjects();
      if (projectList.error) {
        throw new Error(projectList.error.message || projectList.error);
      }
      setProjects(Array.isArray(projectList) ? projectList : []);
    } catch (err) {
      console.error("Error fetching projects:", err);
      setProjects([]);
      setFormError(translate("dialogs.taskAction.errors.loadProjects", { error: err.message }));
    } finally {
      setIsLoadingProjects(false);
    }
  }, []);

  const fetchModels = useCallback(async () => {
    setIsLoadingModels(true);
    try {
      const modelList = await apiService.getAvailableModels();
      if (modelList.error) {
        throw new Error(modelList.error.message || modelList.error);
      }
      setAvailableModels(Array.isArray(modelList) ? modelList : []);
      noteLookup("models", null);
    } catch (err) {
      console.error("Error fetching models:", err);
      setAvailableModels([]);
      noteLookup("models", translate("dialogs.taskAction.errors.loadModels", { error: err.message }));
    } finally {
      setIsLoadingModels(false);
    }
  }, []);

  // Fetch rules for dropdown
  const fetchRules = useCallback(async () => {
    setIsLoadingRules(true);
    try {
      const rulesList = await getRules({ active: true }); // Only fetch active rules
      if (rulesList.error) {
        console.error("Failed to fetch rules:", rulesList.error);
        setAvailableRules([]);
        noteLookup("rules", translate("dialogs.taskAction.errors.loadRules", { error: formatUiError(rulesList.error) }));
      } else {
        setAvailableRules(rulesList);
        noteLookup("rules", null);
      }
    } catch (err) {
      console.error("Failed to fetch rules:", err);
      setAvailableRules([]);
      noteLookup("rules", translate("dialogs.taskAction.errors.loadRules", { error: formatUiError(err) }));
    } finally {
      setIsLoadingRules(false);
    }
  }, []);

  // Fetch websites for dropdown
  const fetchWebsites = useCallback(async () => {
    setIsLoadingWebsites(true);
    try {
      const websitesList = await getWebsites();
      if (websitesList.error) {
        console.error("Failed to fetch websites:", websitesList.error);
        setAvailableWebsites([]);
        noteLookup("websites", translate("dialogs.taskAction.errors.loadWebsites", { error: formatUiError(websitesList.error) }));
      } else {
        setAvailableWebsites(Array.isArray(websitesList) ? websitesList : []);
        noteLookup("websites", null);
      }
    } catch (err) {
      console.error("Failed to fetch websites:", err);
      setAvailableWebsites([]);
      noteLookup("websites", translate("dialogs.taskAction.errors.loadWebsites", { error: formatUiError(err) }));
    } finally {
      setIsLoadingWebsites(false);
    }
  }, []);

  // Fetch file info function - declared early to avoid hoisting issues
  const fetchFileInfo = useCallback(async () => {
    if (!taskData?.id || !taskData?.output_filename) return;
    
    setIsLoadingFileInfo(true);
    try {
      const response = await fetch(`/api/tasks/${taskData.id}/file-info`);
      
      if (response.ok) {
        const data = await response.json();
        setFileInfo(data);
      }
    } catch (err) {
      console.error('Failed to fetch file info:', err);
    } finally {
      setIsLoadingFileInfo(false);
    }
  }, [taskData?.id, taskData?.output_filename]);

  // Initialize form data
  useEffect(() => {
    if (open) {
      setRunWhen({ when: WHEN.NOW });
      fetchProjects();
      fetchModels();
      fetchRules();
      fetchWebsites();
      
      if (isEditMode && taskData) {
        // BUG FIX #9: Safely parse workflow config with try-catch
        let workflowConfig = {};
        try {
          if (taskData.workflow_config_parsed && typeof taskData.workflow_config_parsed === 'object') {
            workflowConfig = taskData.workflow_config_parsed;
          } else if (taskData.workflow_config && typeof taskData.workflow_config === 'string') {
            workflowConfig = JSON.parse(taskData.workflow_config);
          }
        } catch (parseError) {
          console.error('Failed to parse workflow_config:', parseError);
          workflowConfig = {};
        }

        setFormData({
          id: taskData.id,
          name: taskData.name || "",
          description: (taskData.type !== "file_generation" && taskData.prompt_text) || taskData.description || "",
          type: taskData.type || "file_generation",
          project_id: taskData.project_id || "",
          client_name: taskData.client_name || workflowConfig.client_name || "",
          target_website: taskData.target_website || workflowConfig.target_website || "",
          output_filename: taskData.output_filename || "",
          model_name: taskData.model_name || "",
          prompt_rule_id: taskData.prompt_rule_id || workflowConfig.prompt_rule_id || null,
          page_count: taskData.page_count || workflowConfig.page_count || 50,
          client_id: taskData.client_id ?? null,
          website_id: taskData.website_id ?? null,
        });

        // Populate FileGenerationPage-specific fields from workflow_config
        // Every one is set, so nothing stays from the job opened before this one.
        setBatchItems(Array.isArray(workflowConfig.items) ? workflowConfig.items.join('\n') : "");
        setInsertContent(workflowConfig.insert_content || "");
        setInsertPosition(workflowConfig.insert_position || "none");
        setClientWebsite(workflowConfig.client_website || "");
        setClientNotes(workflowConfig.client_notes || "");
        setCompetitorUrl(workflowConfig.competitor_url || "");
        setTargetWordCount(workflowConfig.target_word_count || 1000);
        setConcurrentWorkers(workflowConfig.concurrent_workers || 3);
        setBatchSize(workflowConfig.batch_size || 10);
        setMoreOpen(Boolean(
          (workflowConfig.insert_position && workflowConfig.insert_position !== "none")
          || workflowConfig.insert_content
          || workflowConfig.client_notes
          || workflowConfig.competitor_url
          || workflowConfig.client_website,
        ));
      } else {
        // Create mode with smart defaults, or with a quick action's template
        const template = taskData || {};
        const type = template.type || "file_generation";
        setFormData({
          id: null,
          name: template.name || "",
          description: template.description || "",
          type,
          project_id: defaults?.project_id ?? "",
          client_name: defaults?.client_name ?? "",
          target_website: "",
          output_filename: template.output_filename || defaultFilename(formType(type)),
          model_name: "",
          prompt_rule_id: null,
          page_count: 50,
          client_id: defaults?.client_id ?? null,
          website_id: defaults?.website_id ?? null,
        });
        setSelectedWebsite(null);

        // Reset FileGenerationPage-specific fields for new tasks
        setBatchItems("");
        setInsertContent("");
        setInsertPosition("none");
        setClientWebsite("");
        // Reset enhanced CSV parameters
        setClientNotes("");
        setCompetitorUrl("");
        setTargetWordCount(1000);
        setConcurrentWorkers(3);
        setBatchSize(10);
        setMoreOpen(false);
      }
      
      setFormError(null);
      setIsCreatingJob(false);
      
      // Fetch file info for existing tasks
      if (isEditMode && taskData?.output_filename) {
        fetchFileInfo();
      }
    }
  }, [open, taskData, isEditMode, fetchProjects, fetchModels, fetchRules, fetchWebsites, fetchFileInfo, defaults]);

  // Sync dropdown values with form data
  useEffect(() => {
    if (open && projects.length > 0 && formData.project_id) {
      const projObj = projects.find(p => String(p.id) === String(formData.project_id));
      if (projObj && (!formProjectValue || formProjectValue.id !== projObj.id)) {
        setFormProjectValue(projObj);
      }
    } else if (!formData.project_id) {
      setFormProjectValue(null);
    }
  }, [open, projects, formData.project_id, formProjectValue]);

  useEffect(() => {
    if (open && availableRules.length > 0 && formData.prompt_rule_id) {
      const ruleObj = availableRules.find(r => r.id === formData.prompt_rule_id);
      if (ruleObj && (!formRuleValue || formRuleValue.id !== ruleObj.id)) {
        setFormRuleValue(ruleObj);
      }
    } else if (!formData.prompt_rule_id) {
      setFormRuleValue(null);
    }
  }, [open, availableRules, formData.prompt_rule_id, formRuleValue]);

  // Form handlers
  const handleInputChange = (event) => {
    const { name, value, type, checked } = event.target;
    setFormData(prev => ({ 
      ...prev, 
      [name]: type === 'checkbox' ? checked : value 
    }));
  };

  const handleProjectChange = (event, newValue) => {
    setFormProjectValue(newValue);
    if (newValue && typeof newValue === "object" && newValue.id) {
      setFormData(prev => ({ ...prev, project_id: newValue.id }));
    } else if (!newValue) {
      setFormData(prev => ({ ...prev, project_id: "" }));
    }
  };

  const handleRuleChange = (event, newValue) => {
    setFormRuleValue(newValue);
    if (newValue && typeof newValue === "object" && newValue.id) {
      setFormData(prev => ({ ...prev, prompt_rule_id: newValue.id }));
    } else if (!newValue) {
      setFormData(prev => ({ ...prev, prompt_rule_id: null }));
    }
  };

  // Handle website selection with automatic client and filename setting
  const handleWebsiteSelection = (event, newValue) => {
    setSelectedWebsite(newValue);
    
    if (newValue) {
      // Auto-fill target website URL and client name
      setFormData(prev => ({
        ...prev,
        target_website: newValue.url,
        client_name: newValue.client?.name || "",
        project_id: newValue.project?.id || prev.project_id,
        website_id: newValue.id ?? null,
        client_id: newValue.client?.id ?? newValue.client_id ?? prev.client_id ?? null,
      }));
      
      // Auto-set project if available
      if (newValue.project) {
        setFormProjectValue(newValue.project);
      }
      
      // Auto-generate filename based on website URL
      if (!formData.output_filename || formData.output_filename === "") {
        const domain = newValue.url.replace(/https?:\/\/(www\.)?/, '').replace(/\/$/, '');
        const cleanDomain = domain.replace(/^www\./, '');
        const baseFilename = `${cleanDomain}_001.csv`;
        setFormData(prev => ({ ...prev, output_filename: baseFilename }));
      }
    } else {
      setFormData(prev => ({
        ...prev,
        target_website: "",
        client_name: "",
        website_id: null,
      }));
    }
  };

  // A new task started from a website picks that website once the list is in.
  const appliedDefaultWebsiteRef = useRef(null);
  useEffect(() => {
    if (!open) {
      appliedDefaultWebsiteRef.current = null;
      return;
    }
    const wanted = defaults?.website_id;
    if (isEditMode || !wanted || appliedDefaultWebsiteRef.current === wanted) return;
    const site = availableWebsites.find((w) => String(w.id) === String(wanted));
    if (!site) return;
    appliedDefaultWebsiteRef.current = wanted;
    handleWebsiteSelection(null, site);
  }, [open, isEditMode, defaults, availableWebsites]);

  // An existing job keeps the website it was saved with, once the list arrives.
  const appliedEditWebsiteRef = useRef(null);
  useEffect(() => {
    if (!open) {
      appliedEditWebsiteRef.current = null;
      return;
    }
    if (!isEditMode || appliedEditWebsiteRef.current) return;
    const wantedId = taskData?.website_id;
    const wantedUrl = formData.target_website;
    if (!wantedId && !wantedUrl) return;
    const site = availableWebsites.find((w) =>
      (wantedId && String(w.id) === String(wantedId))
      || (wantedUrl && w.url === wantedUrl));
    if (!site) return;
    appliedEditWebsiteRef.current = site.id;
    setSelectedWebsite(site);
  }, [open, isEditMode, taskData, formData.target_website, availableWebsites]);

  // Validation function
  const validateForm = () => {
    if (!formData.name.trim() && !(phase === "draft" && formData.description.trim())) {
      return t("dialogs.taskAction.errors.nameRequired");
    }
    
    // A saved job of a retired type that never had a prompt can still be renamed.
    const promptOptional = phase === "waiting" && RUNS_AS_TEXT.has(formData.type) && formData.type !== TEXT_TYPE
      && !taskData?.prompt_text && !taskData?.description;
    if (isText && !promptOptional && !formData.description.trim()) {
      return t("dialogs.taskAction.errors.promptRequired");
    }

    if (isFileGeneration) {
      if (!formData.output_filename.trim()) {
        return t("dialogs.taskAction.errors.fileOutputRequired");
      }
      if (formData.page_count < 1 || formData.page_count > 1000) {
        return t("dialogs.taskAction.errors.pageCountRange");
      }
    }

    if (isCodeGeneration) {
      if (!formData.output_filename.trim()) {
        return t("dialogs.taskAction.errors.codeOutputRequired");
      }
      if (!formData.description.trim()) {
        return t("dialogs.taskAction.errors.promptRequired");
      }
      // Validate file extension for code generation
      const filename = formData.output_filename.toLowerCase();
      if (!filename.endsWith('.jsx') && !filename.endsWith('.py') && !filename.endsWith('.js') &&
          !filename.endsWith('.ts') && !filename.endsWith('.tsx') && !filename.endsWith('.html') &&
          !filename.endsWith('.css') && !filename.endsWith('.php')) {
        return t("dialogs.taskAction.errors.codeExtension");
      }
    }
    
    return null;
  };

  // Main action handler
  const handleCreateTask = async () => {
    setFormError(null);
    
    const validationError = validateForm();
    if (validationError) {
      setFormError(validationError);
      return;
    }

    let finalProjectId = null;
    if (formProjectValue) {
      if (typeof formProjectValue === "object" && formProjectValue.id) {
        finalProjectId = formProjectValue.id;
      } else if (typeof formProjectValue === "string" && formProjectValue.trim() !== "") {
        try {
          const newProject = await apiService.createProject({
            name: formProjectValue.trim(),
          });
          if (newProject && newProject.id) {
            finalProjectId = newProject.id;
            await fetchProjects();
          } else {
            throw new Error(newProject.error || t("dialogs.taskAction.errors.createProjectFailed"));
          }
        } catch (err) {
          setFormError(t("dialogs.taskAction.errors.projectCreation", { error: err.message }));
          return;
        }
      }
    }

    // Prepare task payload
    const taskPayload = {
      // A new job nothing named goes by the start of its prompt.
      name: formData.name.trim() || formData.description.trim().replace(/\s+/g, " ").slice(0, 80),
      description: formData.description.trim(),
      type: formData.type,
      project_id: finalProjectId || null,
      client_name: formData.client_name.trim(),
      target_website: formData.target_website.trim(),
      output_filename: formData.output_filename.trim(),
      model_name: formData.model_name || null,
      prompt_rule_id: formData.prompt_rule_id,
      page_count: isFileGeneration ? formData.page_count : null,
    };
    // The runners read prompt_text first; a CSV file job's box is its description.
    if (isText || isCodeGeneration) {
      taskPayload.prompt_text = taskPayload.description;
      if (isEditMode) taskPayload.description = descriptionToSave(taskData, taskPayload.prompt_text);
    }
    // The server keeps prompt_rule_id inside the job's stored workflow_config.
    if (!isFormType) delete taskPayload.prompt_rule_id;
    // Links to the client and website records; the update endpoint does not take them.
    if (makesNew) {
      if (formData.client_id) taskPayload.client_id = formData.client_id;
      if (formData.website_id) taskPayload.website_id = formData.website_id;
    }

    // BUG FIX: Create/update workflow_config with all FileGenerationPage fields
    if (isFileGeneration) {
      const workflowConfig = {
        page_count: formData.page_count,
        items: batchItems.split('\n').filter(item => item.trim()),
        prompt_rule_id: formData.prompt_rule_id,
        client_name: formData.client_name.trim(),
        client_website: clientWebsite.trim(),
        target_website: formData.target_website.trim(),
        insert_content: insertPosition !== "none" ? insertContent : null,
        insert_position: insertPosition !== "none" ? insertPosition : null,
        // Enhanced CSV generation parameters (Phase 1)
        client_notes: clientNotes.trim(),
        competitor_url: competitorUrl.trim(),
        target_word_count: targetWordCount,
        concurrent_workers: concurrentWorkers,
        batch_size: batchSize,
      };
      // A new job made from a finished one keeps what that job saved and this form does not show.
      taskPayload.workflow_config = JSON.stringify({ ...(isEditMode ? taskData.workflow_config_parsed : null), ...workflowConfig });
    } else if (isEditMode && makesNew && taskData.workflow_config_parsed) {
      taskPayload.workflow_config = JSON.stringify({
        ...taskData.workflow_config_parsed, prompt_rule_id: formData.prompt_rule_id,
      });
    }
    // Its file is numbered rather than written over an earlier job's.
    if (makesNew) taskPayload.new_file = true;

    // A new job this form starts itself (below) is created queued. Both task
    // schedulers run any pending job with no job_id within seconds, so a
    // pending create followed by the start ran the job twice.
    const scheduled = makesNew && (runWhen.when === WHEN.NIGHT_SHIFT || runWhen.when === WHEN.AT);
    const startsHere = makesNew && runWhen.when === WHEN.NOW;
    if (startsHere) taskPayload.status = "queued";
    // Held, or kept for the night shift or a time. A waiting job is started
    // only by the scheduler or Run now.
    else if (makesNew) taskPayload.status = "waiting";

    try {
      let createdTask;
      
      if (!makesNew) {
        createdTask = await onSave(formData.id, taskPayload);
      } else {
        createdTask = await onSave(null, taskPayload);
      }

      if (scheduled && createdTask?.id) {
        try {
          await scheduleJob(createdTask.id, runWhen);
        } catch (scheduleError) {
          setFormError(t("jobs.nightShift.addFailed", { error: scheduleError.message }));
          return;
        }
      }

      // If this is a new task with auto-start enabled, start the job
      if (startsHere && createdTask) {
        setIsCreatingJob(true);
        try {
          await startCreatedJob(createdTask);
        } catch (jobError) {
          console.error("Failed to start job:", jobError);
          // No scheduler takes a queued task, so mark it failed instead of leaving it waiting.
          fetch(`/api/tasks/${createdTask.id}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: "failed" }),
          }).catch(() => {});
          setFormError(t("dialogs.taskAction.errors.jobStartAfterCreate", { error: jobError.message }));
          setIsCreatingJob(false);
          return;
        }
        setIsCreatingJob(false);
      }

      // Notify parent component
      if (onTaskCreated && createdTask) {
        onTaskCreated(createdTask);
      }

      onClose();
    } catch (err) {
      setFormError(!makesNew ? t("dialogs.taskAction.errors.updateFailed", { error: err.message }) : t("dialogs.taskAction.errors.createFailed", { error: err.message }));
    }
  };

  // Every start goes through the job's start route, so a CSV job reaches the
  // structured writer with its saved items however it is started.
  const startCreatedJob = async (task) => {
    try {
      const response = await fetch(`/api/tasks/${task.id}/start`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
      });

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.error || t("dialogs.taskAction.errors.startTaskFallback"));
      }

      return await response.json();
    } catch (error) {
      console.error("Error starting job:", error);
      throw error;
    }
  };

  const handleDownloadFile = async () => {
    if (!taskData?.id) return;
    
    try {
      const response = await fetch(`/api/tasks/${taskData.id}/download`);
      
      if (!response.ok) {
        const errorData = await response.json();
        throw new Error(errorData.error || t("dialogs.taskAction.errors.downloadFallback"));
      }
      
      // Create blob and download
      const blob = await response.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = taskData.output_filename || 'task_output';
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);
      
    } catch (err) {
      setFormError(t("dialogs.taskAction.errors.download", { error: err.message }));
    }
  };

  const getTitleText = () => {
    if (isEditMode) {
      return formData.name || t("dialogs.taskAction.notAvailable");
    }
    return t("dialogs.taskAction.createTitle");
  };

  const statusTone = isCompleted ? "ok"
    : isFailed ? "error"
    : isRunning ? "info"
    : realTimeStatus === "paused" || realTimeStatus === "cancelled" || realTimeStatus === "canceled" ? "warn"
    : "neutral";

  const anyActionInProgress = isSaving || isCreatingJob;
  // A job that has started can no longer change.
  const locked = anyActionInProgress || phase === "started";

  const modelField = (
    <FormControl fullWidth margin="dense">
      <InputLabel id="task-model-label">{t("dialogs.taskAction.model")}</InputLabel>
      <Select
        labelId="task-model-label"
        name="model_name"
        value={formData.model_name}
        onChange={handleInputChange}
        disabled={locked || isLoadingModels}
        label={t("dialogs.taskAction.model")}
      >
        <MenuItem value="">
          <em>{t("dialogs.taskAction.defaultModel")}</em>
        </MenuItem>
        {availableModels.map((model) => (
          <MenuItem key={model.name} value={model.name}>
            {model.name}
          </MenuItem>
        ))}
        {formData.model_name && !availableModels.find((m) => m.name === formData.model_name) && (
          <MenuItem value={formData.model_name}>
            {t("dialogs.taskAction.modelUnavailable", { model: formData.model_name })}
          </MenuItem>
        )}
      </Select>
    </FormControl>
  );

  return (
    <Dialog
      open={open}
      onClose={onClose}
      fullWidth
      maxWidth="md"
      aria-labelledby="task-action-modal-title"
    >
      <DialogTitle
        id="task-action-modal-title"
        sx={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 1, pt: 1.5, pb: 1 }}
      >
        <Box sx={{ display: "flex", alignItems: "center", gap: 1, minWidth: 0 }}>
          <Typography variant="h6" component="div" noWrap>
            {getTitleText()}
          </Typography>
          {isEditMode && (
            <StatusPill label={realTimeStatus || t("dialogs.taskAction.unknown")} tone={statusTone} />
          )}
          {isEditMode && isRunning && (
            <Typography variant="caption" sx={{ color: "text.secondary" }}>
              {t("dialogs.taskAction.progress", { progress: Math.round(realTimeProgress) })}
            </Typography>
          )}
        </Box>
        <IconButton onClick={onClose} size="small" disabled={anyActionInProgress} aria-label={t("dialogs.shared.close")}>
          <CloseIcon />
        </IconButton>
      </DialogTitle>

      <DialogContent dividers>
        {formError && (
          <Alert severity="error" sx={{ mb: 2 }}>
            {formError}
          </Alert>
        )}
        {Object.keys(lookupWarnings).length > 0 && (
          <Alert severity="warning" sx={{ mb: 2 }}>
            {Object.values(lookupWarnings).join(". ")}.
          </Alert>
        )}

        <Stack spacing={2.5} sx={{ mt: 1 }}>
          {phase === "started" && <Alert severity="info">{t("jobs.jobEditor.started")}</Alert>}
          {taskData?.error_message && <Alert severity="error">{taskData.error_message}</Alert>}
          {header}
          <Cluster label={t("dialogs.taskAction.identity")}>
            <TextField
              fullWidth
              margin="dense"
              label={t("dialogs.taskAction.taskName")}
              name="name"
              value={formData.name}
              onChange={handleInputChange}
              disabled={locked}
              required={phase !== "draft"}
              helperText={phase === "draft" ? t("jobs.newJob.nameHelp") : undefined}
            />
            {!header && <ChoiceChips
              ariaLabel={t("dialogs.taskAction.taskType")}
              options={taskTypes().map((type) => ({ value: type.value, label: type.label }))}
              value={formType(formData.type)}
              onChange={(value) => setFormData((prev) => ({
                ...prev,
                // Text keeps a saved job's own type: it runs the same way.
                type: value === TEXT_TYPE && RUNS_AS_TEXT.has(prev.type) ? prev.type : value,
                output_filename: newOutputFilename(prev, value),
              }))}
              disabled={locked}
            />}
            <Hint>
              {taskTypes().find((type) => type.value === formType(formData.type))?.description}
            </Hint>
            <TextField
              fullWidth
              margin="dense"
              label={isFileGeneration ? t("dialogs.taskAction.description") : t("dialogs.taskAction.prompt")}
              name="description"
              value={formData.description}
              onChange={(e) => {
                handleInputChange(e);
                onPromptChange?.(e.target.value);
              }}
              disabled={locked}
              required={!isFileGeneration}
              placeholder={isFileGeneration ? "" : t(isCodeGeneration ? "dialogs.taskAction.codePromptPlaceholder" : "dialogs.taskAction.textPromptPlaceholder")}
              helperText={isFileGeneration ? t("dialogs.taskAction.csvDescriptionHelp") : ""}
              multiline
              rows={isFileGeneration ? 3 : 6}
            />
          </Cluster>

          <Cluster label={t("dialogs.taskAction.belongs")}>
            <Autocomplete
              options={projects}
              loading={isLoadingProjects}
              getOptionLabel={(option) => {
                if (typeof option === "string") return option;
                return option.name || t("dialogs.taskAction.projectId", { id: option.id });
              }}
              value={formProjectValue}
              onChange={handleProjectChange}
              freeSolo
              renderInput={(params) => (
                <TextField
                  {...params}
                  label={t("dialogs.taskAction.project")}
                  margin="dense"
                  helperText={t("dialogs.taskAction.projectCreates")}
                  slotProps={{
                    ...params.slotProps,

                    input: {
                      ...params.slotProps.input,
                      endAdornment: (
                        <>
                          {isLoadingProjects ? <CircularProgress size={20} /> : null}
                          {params.slotProps.input.endAdornment}
                        </>
                      ),
                    }
                  }}
                />
              )}
              disabled={locked || isLoadingProjects}
            />
            {isFormType && (
              <Autocomplete
                options={availableRules}
                loading={isLoadingRules}
                getOptionLabel={(option) => option.name || t("dialogs.taskAction.ruleId", { id: option.id })}
                value={formRuleValue}
                onChange={handleRuleChange}
                renderInput={(params) => (
                  <TextField
                    {...params}
                    label={t("dialogs.taskAction.promptRule")}
                    margin="dense"
                    helperText={t("dialogs.taskAction.promptRuleHelp")}
                    slotProps={{
                      ...params.slotProps,

                      input: {
                        ...params.slotProps.input,
                        endAdornment: (
                          <>
                            {isLoadingRules ? <CircularProgress size={20} /> : null}
                            {params.slotProps.input.endAdornment}
                          </>
                        ),
                      }
                    }}
                  />
                )}
                renderOption={(props, option) => (
                  <Box component="li" {...props}>
                    <Box>
                      <Typography variant="body2">{option.name}</Typography>
                      <Typography variant="caption" sx={{ color: "text.secondary" }}>
                        {option.description || `${(option.rule_text || "").substring(0, 100)}...`}
                      </Typography>
                    </Box>
                  </Box>
                )}
                disabled={locked || isLoadingRules}
              />
            )}
            {isFileGeneration && (
              <Autocomplete
                options={availableWebsites}
                loading={isLoadingWebsites}
                getOptionLabel={(option) => {
                  if (typeof option === "string") return option;
                  return option.url || t("dialogs.taskAction.websiteId", { id: option.id });
                }}
                value={selectedWebsite}
                onChange={handleWebsiteSelection}
                renderInput={(params) => (
                  <TextField
                    {...params}
                    label={t("dialogs.taskAction.selectWebsite")}
                    margin="dense"
                    helperText={t("dialogs.taskAction.selectWebsiteHelp")}
                    slotProps={{
                      ...params.slotProps,

                      input: {
                        ...params.slotProps.input,
                        endAdornment: (
                          <>
                            {isLoadingWebsites ? <CircularProgress size={20} /> : null}
                            {params.slotProps.input.endAdornment}
                          </>
                        ),
                      }
                    }}
                  />
                )}
                renderOption={(props, option) => (
                  <Box component="li" {...props}>
                    <Box>
                      <Typography variant="body2">{option.url}</Typography>
                      <Typography variant="caption" sx={{ color: "text.secondary" }}>
                        {t("dialogs.taskAction.websiteOption", { client: option.client?.name || t("dialogs.taskAction.unknown"), project: option.project?.name || t("dialogs.taskAction.unknown") })}
                      </Typography>
                    </Box>
                  </Box>
                )}
                disabled={locked || isLoadingWebsites}
              />
            )}
          </Cluster>

          <Cluster label={t("dialogs.taskAction.produces")}>
            {isFileGeneration && (
              <>
                <TextField
                  fullWidth
                  margin="dense"
                  label={t("dialogs.taskAction.clientName")}
                  name="client_name"
                  value={formData.client_name}
                  onChange={handleInputChange}
                  disabled={locked}
                  helperText={t("dialogs.taskAction.clientNameHelp")}
                />
                <TextField
                  fullWidth
                  margin="dense"
                  label={t("dialogs.taskAction.targetWebsite")}
                  name="target_website"
                  value={formData.target_website}
                  onChange={handleInputChange}
                  disabled={locked}
                  placeholder="https://example.com"
                  helperText={t("dialogs.taskAction.targetWebsiteHelp")}
                />
                <TextField
                  fullWidth
                  margin="dense"
                  label={t("dialogs.taskAction.pageCount")}
                  name="page_count"
                  type="number"
                  value={formData.page_count}
                  onChange={handleInputChange}
                  disabled={locked}
                  helperText={pageCountHelp(t, formData.page_count, batchItems)}
                  slotProps={{
                    htmlInput: { min: 1, max: 1000 }
                  }}
                />
                <TextField
                  fullWidth
                  margin="dense"
                  label={t("dialogs.taskAction.items")}
                  multiline
                  rows={4}
                  value={batchItems}
                  onChange={(e) => setBatchItems(e.target.value)}
                  disabled={locked}
                  placeholder={t("dialogs.taskAction.itemsPlaceholder")}
                  helperText={t("dialogs.taskAction.itemsHelp")}
                />
              </>
            )}
            <TextField
              fullWidth
              margin="dense"
              label={t("dialogs.taskAction.outputFilename")}
              name="output_filename"
              value={formData.output_filename}
              onChange={handleInputChange}
              disabled={locked}
              required={!isText}
              helperText={isCodeGeneration
                ? t("dialogs.taskAction.outputFilenameHelp")
                : isText ? t("dialogs.taskAction.textOutputHelp") : ""}
            />
            {modelField}
            {isEditMode && fileInfo?.can_download && (
              <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
                <Typography variant="body2" sx={{ color: "text.secondary" }}>
                  {t("dialogs.taskAction.fileDetails", { size: fileInfo.file_size_mb, type: fileInfo.file_type, status: fileInfo.task_status })}
                </Typography>
                <ActionButton startIcon={<DownloadIcon />} onClick={handleDownloadFile} disabled={anyActionInProgress}>
                  {t("dialogs.shared.download")}
                </ActionButton>
              </Box>
            )}
            {isEditMode && taskData?.output_filename && !fileInfo?.can_download && !isLoadingFileInfo && (
              <Hint>{t("dialogs.taskAction.notGenerated")}</Hint>
            )}
          </Cluster>

          {isFileGeneration && (
            <Box>
              <ActionButton onClick={() => setMoreOpen((openNow) => !openNow)} disabled={locked}>
                {moreOpen ? t("dialogs.taskAction.hideMore") : t("dialogs.taskAction.more")}
              </ActionButton>
              {moreOpen && (
                <Cluster label={t("dialogs.taskAction.advancedSettings")}>
                  <TextField
                    fullWidth
                    margin="dense"
                    label={t("dialogs.taskAction.clientWebsite")}
                    value={clientWebsite}
                    onChange={(e) => setClientWebsite(e.target.value)}
                    disabled={locked}
                    placeholder="https://client-website.com"
                    helperText={t("dialogs.taskAction.clientWebsiteHelp")}
                  />
                  <Hint>{t("dialogs.taskAction.contentInsertion")}</Hint>
                  <ChoiceChips
                    ariaLabel={t("dialogs.taskAction.contentInsertion")}
                    options={[
                      { value: "none", label: t("dialogs.taskAction.noInsert") },
                      { value: "top", label: t("dialogs.taskAction.insertTop") },
                      { value: "bottom", label: t("dialogs.taskAction.insertBottom") },
                    ]}
                    value={insertPosition}
                    onChange={setInsertPosition}
                    disabled={locked}
                  />
                  {insertPosition !== "none" && (
                    <TextField
                      fullWidth
                      margin="dense"
                      label={t("dialogs.taskAction.insertContent")}
                      multiline
                      rows={3}
                      value={insertContent}
                      onChange={(e) => setInsertContent(e.target.value)}
                      disabled={locked}
                      placeholder={t("dialogs.taskAction.insertPlaceholder")}
                      helperText={t("dialogs.taskAction.insertHelp")}
                    />
                  )}
                  <TextField
                    fullWidth
                    margin="dense"
                    label={t("dialogs.taskAction.competitorUrl")}
                    value={competitorUrl}
                    onChange={(e) => setCompetitorUrl(e.target.value)}
                    disabled={locked}
                    placeholder="https://competitor-website.com"
                    helperText={t("dialogs.taskAction.competitorHelp")}
                  />
                  <TextField
                    fullWidth
                    margin="dense"
                    label={t("dialogs.taskAction.wordCount")}
                    type="number"
                    value={targetWordCount}
                    onChange={(e) => setTargetWordCount(parseInt(e.target.value, 10) || 1000)}
                    disabled={locked}
                    helperText={t("dialogs.taskAction.wordCountHelp")}
                    slotProps={{
                      htmlInput: { min: 100, max: 5000 }
                    }}
                  />
                  <TextField
                    fullWidth
                    margin="dense"
                    label={t("dialogs.taskAction.clientNotes")}
                    multiline
                    rows={3}
                    value={clientNotes}
                    onChange={(e) => setClientNotes(e.target.value)}
                    disabled={locked}
                    placeholder={t("dialogs.taskAction.clientNotesPlaceholder")}
                    helperText={t("dialogs.taskAction.clientNotesHelp")}
                  />
                  <TextField
                    fullWidth
                    margin="dense"
                    label={t("dialogs.taskAction.workers")}
                    type="number"
                    value={concurrentWorkers}
                    onChange={(e) => setConcurrentWorkers(parseInt(e.target.value, 10) || 3)}
                    disabled={locked}
                    helperText={t("dialogs.taskAction.workersHelp")}
                    slotProps={{
                      htmlInput: { min: 1, max: 10 }
                    }}
                  />
                  <TextField
                    fullWidth
                    margin="dense"
                    label={t("dialogs.taskAction.batchSize")}
                    type="number"
                    value={batchSize}
                    onChange={(e) => setBatchSize(parseInt(e.target.value, 10) || 10)}
                    disabled={locked}
                    helperText={t("dialogs.taskAction.batchSizeHelp")}
                    slotProps={{
                      htmlInput: { min: 1, max: 50 }
                    }}
                  />
                </Cluster>
              )}
            </Box>
          )}

          {makesNew && (
            <Box data-testid="task-when">
              <Hint sx={{ display: "block", mb: 0.5 }}>{t(isEditMode ? "jobs.jobEditor.runAgainWhen" : "jobs.nightShift.whenLabel")}</Hint>
              <ChoiceChips
                ariaLabel={t("jobs.nightShift.whenLabel")}
                options={[
                  { value: WHEN.NOW, label: t("jobs.nightShift.whenNow") },
                  { value: WHEN.NIGHT_SHIFT, label: t("jobs.nightShift.when.night") },
                  {
                    value: WHEN.AT,
                    label: runWhen.when === WHEN.AT ? new Date(runWhen.at).toLocaleString(uiLocale()) : t("jobs.nightShift.atMenu"),
                  },
                  { value: WHEN.HOLD, label: t("jobs.nightShift.when.held"), tooltip: t("jobs.nightShift.holdHelp") },
                ]}
                value={runWhen.when}
                onChange={(next) => (next === WHEN.AT ? setAtOpen(true) : setRunWhen({ when: next }))}
                disabled={locked}
              />
              <AtTimeDialog
                open={atOpen}
                onClose={() => setAtOpen(false)}
                onPick={(at) => {
                  setAtOpen(false);
                  setRunWhen({ when: WHEN.AT, at });
                }}
              />
            </Box>
          )}

        </Stack>
      </DialogContent>

      <DialogActions sx={{ justifyContent: "space-between", px: 3, pb: 2, pt: 2 }}>
        <Box>
          {isCreatingJob && (
            <Typography variant="body2" sx={{ color: "text.secondary" }}>
              {t("dialogs.taskAction.creatingAndStarting")}
            </Typography>
          )}
        </Box>
        <Box sx={{ display: "flex", gap: 1 }}>
          <ActionButton kind="link" onClick={onClose} disabled={anyActionInProgress}>
            {isEditMode ? t("dialogs.shared.close") : t("dialogs.shared.cancel")}
          </ActionButton>
          {phase !== "started" && (
            <ActionButton
              kind="primary"
              onClick={handleCreateTask}
              loading={anyActionInProgress}
              tooltip={phase === "finished" ? t("jobs.jobEditor.runAgainHelp") : ""}
              data-testid="task-save"
            >
              {phase === "waiting" ? t("dialogs.taskAction.saveChanges")
                : phase === "finished" ? t("jobs.jobEditor.asNew")
                  : t(runWhen.when === WHEN.NOW ? "jobs.newJob.start" : runWhen.when === WHEN.HOLD ? "jobs.newJob.save" : "jobs.nightShift.atConfirm")}
            </ActionButton>
          )}
        </Box>
      </DialogActions>
    </Dialog>
  );
};

export default TaskActionModal;
