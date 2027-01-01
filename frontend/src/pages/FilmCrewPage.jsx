import { useLocation } from "react-router-dom";
import React, { useState, useEffect, useCallback, useRef } from 'react';
import { formatUiError } from "../utils/uiError";
import { dispatchWarning } from "../api/taskQueue";
import {
  Button,
  Tabs,
  Tab,
} from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import MovieFilterIcon from '@mui/icons-material/MovieFilter';
import GroupIcon from '@mui/icons-material/Group';

import ProductionList from '../components/filmcrew/ProductionList';
import ProductionDetail from '../components/filmcrew/ProductionDetail';
import CreateProductionDialog from '../components/filmcrew/CreateProductionDialog';
import CastLibraryView from '../components/filmcrew/CastLibraryView';

import { 
  listProductions, 
  getProduction, 
  createProduction,
  approveStoryboard,
  regenerateShot,
  deleteProduction,
  cancelProduction,
  retryProduction,
  reviseProduction,
} from '../api/productionService';
import { useUiTranslation } from '../i18n';
import { CardWorkspace } from '../components/board';
import GpuGateBanner from '../components/common/GpuGateBanner';
import PageLayout from '../components/layout/PageLayout';
import { PagePrimaryAction } from '../components/layout/PageStatus';

// Tabs short enough for the page header's one line.
const HEADER_TABS_SX = { minHeight: 32, '& .MuiTab-root': { minHeight: 32, py: 0, textTransform: 'none' } };

const FilmCrewPage = () => {
  const { t } = useUiTranslation();
  const [tab, setTab] = useState(0);
  const [productions, setProductions] = useState([]);
  const [selectedProdId, setSelectedProdId] = useState(null);
  const [productionDetail, setProductionDetail] = useState(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [approving, setApproving] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [revising, setRevising] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState(null);
  // A step the backend saved but could not queue ({dispatched: false,
  // warning}); shown on the production it belongs to.
  const [notice, setNotice] = useState(null);
  const draft = useLocation().state?.longTakeDraft;
  const [createDialogOpen, setCreateDialogOpen] = useState(Boolean(draft));
  const [regenPolling, setRegenPolling] = useState(false);

  // Tracks the last requested production id so a slow detail-fetch can't
  // overwrite a faster newer one. Without this, clicking A then B while A
  // is still in flight could land A's response *after* B and stick the wrong
  // detail panel up.
  const detailRequestId = useRef(0);
  const regenPollCount = useRef(0);

  const fetchProductions = useCallback(async () => {
    try {
      const data = await listProductions();
      setProductions(data.productions || []);
      setError(null);
    } catch (err) {
      setError(t('filmCrew.page.loadFailed'));
    }
  }, []);

  // `quiet` refreshes the production already on screen without the loading
  // spinner. The spinner replaces the whole detail view, which unmounts the
  // storyboard grid and with it an open "Regenerate shot" dialog and the
  // prompt being typed there. The 5 s poll and the refresh after a shot regen
  // (both run while the person may be typing the next override) stay quiet.
  const fetchDetail = useCallback(async (id, { quiet = false } = {}) => {
    if (!id) return;
    detailRequestId.current += 1;
    const myRequestId = detailRequestId.current;
    if (!quiet) setLoadingDetail(true);
    try {
      const data = await getProduction(id);
      // Drop the response if a newer fetch was kicked off while we were
      // waiting — the user has moved on.
      if (myRequestId !== detailRequestId.current) return;
      setProductionDetail(data);
      setError(null);
    } catch (err) {
      if (myRequestId === detailRequestId.current) {
        setError(t('filmCrew.page.detailFailed'));
      }
    } finally {
      if (myRequestId === detailRequestId.current) {
        setLoadingDetail(false);
      }
    }
  }, []);

  useEffect(() => {
    fetchProductions();
  }, [fetchProductions]);

  // Polling for active productions
  useEffect(() => {
    const isFailed = /^(failed|cancelled)/.test(productionDetail?.status || '');
    const terminal = ['complete', 'failed'].includes(productionDetail?.status) || isFailed;
    const active = productionDetail && !terminal &&
                   productionDetail.current_stage !== 'casting' &&
                   (productionDetail.current_stage !== 'awaiting_approval' || regenPolling);
    
    let interval;
    if (active) {
      interval = setInterval(async () => {
        await fetchProductions();
        await fetchDetail(selectedProdId, { quiet: true });
        if (productionDetail.current_stage === 'awaiting_approval' && regenPolling) {
          regenPollCount.current += 1;
          if (regenPollCount.current >= 12) {
            setRegenPolling(false);
          }
        }
      }, 5000);
    }
    return () => clearInterval(interval);
  }, [productionDetail, selectedProdId, fetchProductions, fetchDetail, regenPolling]);

  const handleProductionSelect = (id) => {
    setError(null);
    setRegenPolling(false);
    regenPollCount.current = 0;
    setSelectedProdId(id);
    fetchDetail(id);
    setTab(0); // Switch to Productions tab if we were in Cast Library
  };

  const noteDispatch = (id, result) => {
    const warning = dispatchWarning(result);
    if (warning) setNotice({ id, text: warning });
  };

  const handleCreateProduction = async (data) => {
    const newProd = await createProduction(data);
    await fetchProductions();
    handleProductionSelect(newProd.id);
    noteDispatch(newProd.id, newProd);
  };

  const handleApprove = async (options) => {
    if (!selectedProdId) return;
    setApproving(true);
    setError(null);
    try {
      const result = await approveStoryboard(selectedProdId, {
        confirmFlagged: options?.confirmFlagged === true,
      });
      noteDispatch(selectedProdId, result);
      await fetchDetail(selectedProdId);
      await fetchProductions();
    } catch (err) {
      const flagged = err?.response?.data?.flagged_shots;
      if (Array.isArray(flagged) && flagged.length) {
        // The curator flagged shots this page had not shown yet: reload the
        // cards so the next click asks about them.
        await fetchDetail(selectedProdId, { quiet: true });
        setError(t('filmCrew.page.flaggedOnApprove', { count: flagged.length }));
      } else {
        setError(formatUiError(err?.response?.data?.error) || t('filmCrew.page.approveFailed'));
      }
    } finally {
      setApproving(false);
    }
  };

  const handleRegen = async (shotId, data) => {
    if (!selectedProdId) return;
    setError(null);
    const result = await regenerateShot(selectedProdId, shotId, data);
    noteDispatch(selectedProdId, result);
    await fetchDetail(selectedProdId, { quiet: true });
    if (result?.regen_job_id) {
      regenPollCount.current = 0;
      setRegenPolling(true);
    }
    return result;
  };

  const handleRetry = async (id) => {
    setRetrying(true);
    setError(null);
    try {
      const result = await retryProduction(id);
      noteDispatch(id, result);
      await fetchDetail(id);
      await fetchProductions();
    } catch (err) {
      setError(formatUiError(err?.response?.data?.error) || t('filmCrew.page.retryFailed'));
    } finally {
      setRetrying(false);
    }
  };

  const handleCancel = async (id) => {
    setCancelling(true);
    setError(null);
    try {
      setProductionDetail(await cancelProduction(id));
      await fetchProductions();
    } catch (err) {
      // It may have ended between the last look and the press: show it as it is.
      await fetchDetail(id, { quiet: true });
      setError(formatUiError(err?.response?.data?.error) || t('filmCrew.page.cancelFailed'));
    } finally {
      setCancelling(false);
    }
  };

  const handleRevise = async (id) => {
    setRevising(true);
    setError(null);
    try {
      setProductionDetail(await reviseProduction(id));
      await fetchProductions();
    } catch (err) {
      setError(formatUiError(err?.response?.data?.error) || t('filmCrew.page.reviseFailed'));
    } finally {
      setRevising(false);
    }
  };

  const handleDelete = async (id) => {
    if (!window.confirm(t('filmCrew.page.deleteConfirm'))) {
      return;
    }
    setDeleting(true);
    setError(null);
    try {
      await deleteProduction(id);
      if (selectedProdId === id) {
        setSelectedProdId(null);
        setProductionDetail(null);
      }
      await fetchProductions();
    } catch (err) {
      setError(formatUiError(err?.response?.data?.error) || t('filmCrew.page.deleteFailed'));
    } finally {
      setDeleting(false);
    }
  };

  return (
    <PageLayout
      title={t('filmCrew.page.title')}
    >
      {/* PageLayout has no slot at the view-toggle position, so the tabs share the primary slot with the page's main button, left of Layout. */}
      <PagePrimaryAction>
        <Tabs value={tab} onChange={(_, v) => setTab(v)} sx={HEADER_TABS_SX}>
          <Tab label={t('filmCrew.page.productionsTab')} icon={<MovieFilterIcon fontSize="small" />} iconPosition="start" />
          <Tab label={t('filmCrew.page.castLibraryTab')} icon={<GroupIcon fontSize="small" />} iconPosition="start" />
        </Tabs>
        {tab === 0 && (
          <Button
            variant="contained"
            startIcon={<AddIcon />}
            onClick={() => setCreateDialogOpen(true)}
            size="small"
            sx={{ ml: 1 }}
          >
            {t('filmCrew.page.newProduction')}
          </Button>
        )}
      </PagePrimaryAction>
      <GpuGateBanner needsGpu="filmCrew" />

        {tab === 0 ? (
          // Two cards on the shared board: the productions, and the one that is open.
          <>
            <CardWorkspace
              boardKey="film-crew"
              cards={[
                {
                  id: "productions",
                  title: t('filmCrew.list.title'),
                  layout: { x: 0, y: 0, w: 40, h: 84 },
                  body: (
                    <>
              <ProductionList 
                productions={productions} 
                selectedId={selectedProdId} 
                onSelect={handleProductionSelect}
              />
                    </>
                  ),
                },
                {
                  id: "production",
                  title: productionDetail?.name || t('filmCrew.page.productionCard'),
                  layout: { x: 40, y: 0, w: 135, h: 84 },
                  body: (
                    <>
              <ProductionDetail
                production={productionDetail}
                loading={loadingDetail}
                error={error}
                notice={notice && notice.id === selectedProdId ? notice.text : null}
                onDismissNotice={() => setNotice(null)}
                approving={approving}
                retrying={retrying}
                deleting={deleting}
                onCastingConfirmed={(warning) => {
                  if (warning) setNotice({ id: selectedProdId, text: warning });
                  return fetchDetail(selectedProdId);
                }}
                onRegenerateShot={handleRegen}
                onApproveStoryboard={handleApprove}
                onRetry={handleRetry}
                onDelete={handleDelete}
                onCancel={handleCancel}
                cancelling={cancelling}
                onRevise={handleRevise}
                onProductionChanged={setProductionDetail}
                revising={revising}
              />
                    </>
                  ),
                },
              ]}
            />
          </>
        ) : (
          <CastLibraryView asCards />
        )}

      <CreateProductionDialog 
        initialDraft={draft}
        open={createDialogOpen}
        onClose={() => setCreateDialogOpen(false)}
        onCreated={handleCreateProduction}
      />
    </PageLayout>
  );
};

export default FilmCrewPage;
