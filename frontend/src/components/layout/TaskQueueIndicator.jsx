// frontend/src/components/layout/TaskQueueIndicator.jsx
// The job list behind the plus sign at the right end of the footer: everything
// running or waiting to run, whatever page or client started it. Each row has
// an X, and a right-click menu, that stops the work.

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
    Badge,
    Box,
    IconButton,
    LinearProgress,
    Popover,
    Tooltip,
    Typography,
} from '@mui/material';
import { Close as CloseIcon, Queue as QueueIcon } from '@mui/icons-material';
import { useUnifiedProgress } from '../../contexts/UnifiedProgressContext';
import { cancelJob, listActiveJobs } from '../../api/jobsService';
import useContextMenu from '../../hooks/useContextMenu';
import EntityContextMenu from '../common/EntityContextMenu';
import { PREFIX } from '../jobs/jobRows';
import { kindLabel, kindOfJob } from '../jobs/jobSummary';
import { typeLabel } from './progressFooterModel';
import { useUiTranslation } from '../../i18n';

const OPEN_REFRESH_MS = 3000;
const CLOSED_REFRESH_MS = 15000;
// Bursts of progress events ask for at most one read in this long.
const EVENT_REFRESH_GAP_MS = 2000;
// A render notices a stop within seconds. A job still listed after this gets its X back.
const STOPPING_MS = 30000;
// The footer bar is drawn at 9999, above MUI's own layers.
const LIST_Z_INDEX = 10000;

const jobName = (job) => job.metadata?.display_name || String(job.label || job.id).replace(PREFIX, '');

const jobKindName = (job, t) =>
    job.kind === 'unified' ? typeLabel(job.metadata?.process_type) : kindLabel(kindOfJob(job), t);

function JobRow({ job, stopping, failure, onCancel, onContextMenu }) {
    const { t } = useUiTranslation();
    const name = jobName(job);
    const running = job.status === 'running';
    const percent = running && typeof job.progress === 'number' ? Math.round(job.progress) : null;
    let state = percent != null ? `${percent}%` : null;
    if (stopping) state = t('layout.taskQueue.stopping');
    else if (job.status === 'pending') state = t('layout.taskQueue.waiting');
    else if (job.status === 'paused') state = t('jobs.status.paused');
    else if (state == null) state = t('jobs.status.running');
    return (
        <Box
            role="listitem"
            data-testid={`footer-job-${job.id}`}
            onContextMenu={onContextMenu}
            sx={{
                display: 'flex',
                alignItems: 'center',
                gap: 0.5,
                pl: 1.5,
                pr: 0.75,
                py: 0.5,
                minHeight: 40,
                // The list scrolls; its rows never shrink to fit.
                flexShrink: 0,
                '&:hover': { bgcolor: 'action.hover' },
            }}
        >
            <Box sx={{ flex: 1, minWidth: 0 }}>
                <Typography variant="body2" noWrap title={name} sx={{ fontSize: '0.8rem' }}>
                    {name}
                </Typography>
                <Typography variant="caption" noWrap sx={{ color: 'text.secondary', display: 'block' }}>
                    {`${jobKindName(job, t)} · ${state}`}
                </Typography>
                {percent != null && !stopping && (
                    <LinearProgress variant="determinate" value={percent} sx={{ mt: 0.25, height: 2, borderRadius: 1 }} />
                )}
                {failure && (
                    <Typography variant="caption" color="error" sx={{ display: 'block' }}>
                        {failure}
                    </Typography>
                )}
            </Box>
            {(!job.cancellable || stopping) && <Box sx={{ width: 26, flexShrink: 0 }} />}
            {job.cancellable && !stopping && (
                <Tooltip title={t('jobs.list.cancelJob')} slotProps={{ popper: { sx: { zIndex: LIST_Z_INDEX + 1 } } }}>
                    <IconButton
                        size="small"
                        onClick={onCancel}
                        aria-label={t('layout.taskQueue.cancelNamed', { name })}
                        sx={{ color: 'text.secondary' }}
                    >
                        <CloseIcon sx={{ fontSize: 16 }} />
                    </IconButton>
                </Tooltip>
            )}
        </Box>
    );
}

const TaskQueueIndicator = () => {
    const { t } = useUiTranslation();
    const { activeProcesses, unifiedJobs } = useUnifiedProgress();
    const [anchorEl, setAnchorEl] = useState(null);
    const [jobs, setJobs] = useState([]);
    const [loadFailed, setLoadFailed] = useState(false);
    const [stopping, setStopping] = useState({}); // job id -> when it was asked to stop
    const [failures, setFailures] = useState({}); // job id -> why it was not
    const lastReadRef = useRef(0);
    const readSeqRef = useRef(0);
    const menu = useContextMenu();
    const open = Boolean(anchorEl);

    const refresh = useCallback(async () => {
        lastReadRef.current = Date.now();
        const seq = ++readSeqRef.current;
        try {
            const data = await listActiveJobs({ distinct: true, limit: 200 });
            if (seq !== readSeqRef.current) return;
            setJobs(data?.jobs || []);
            setLoadFailed(false);
        } catch (e) {
            if (seq !== readSeqRef.current) return;
            console.error('TaskQueueIndicator: could not read the job list:', e);
            setLoadFailed(true);
        }
    }, []);

    useEffect(() => {
        refresh();
        const id = setInterval(refresh, open ? OPEN_REFRESH_MS : CLOSED_REFRESH_MS);
        return () => {
            clearInterval(id);
            readSeqRef.current += 1;
        };
    }, [open, refresh]);

    // Work starting or ending shows without waiting for the next read.
    useEffect(() => {
        const wait = Math.max(0, lastReadRef.current + EVENT_REFRESH_GAP_MS - Date.now());
        const id = setTimeout(refresh, wait);
        return () => clearTimeout(id);
    }, [activeProcesses?.size, unifiedJobs?.size, refresh]);

    const isStopping = (job) =>
        Boolean(job.metadata?.additional_data?.stopping) || Date.now() - (stopping[job.id] || 0) < STOPPING_MS;

    const cancel = async (job) => {
        setFailures(({ [job.id]: _gone, ...rest }) => rest);
        setStopping((prev) => ({ ...prev, [job.id]: Date.now() }));
        let failure = null;
        try {
            const res = await cancelJob(job.id);
            if (!res?.cancelled) failure = t('jobs.list.cancelRefused');
        } catch (e) {
            console.error('TaskQueueIndicator: cancel failed:', job.id, e);
            failure = t('jobs.list.cancelFailed');
        }
        if (failure) {
            setStopping(({ [job.id]: _gone, ...rest }) => rest);
            setFailures((prev) => ({ ...prev, [job.id]: failure }));
        }
        refresh();
    };

    const running = jobs.filter((job) => job.status === 'running').length;
    const waiting = jobs.length - running;
    const picked = menu.payload && jobs.find((job) => job.id === menu.payload.id);

    return (
        <>
            <Tooltip title={t('layout.taskQueue.summary', { running, waiting })}>
                <Box
                    component="button"
                    type="button"
                    aria-label={t('layout.taskQueue.summary', { running, waiting })}
                    aria-haspopup="dialog"
                    data-testid="footer-jobs-button"
                    onClick={(e) => setAnchorEl(e.currentTarget)}
                    sx={{
                        display: 'flex',
                        alignItems: 'center',
                        cursor: 'pointer',
                        px: 1,
                        py: 0.5,
                        border: 0,
                        borderRadius: 1,
                        bgcolor: 'transparent',
                        color: running > 0 ? 'info.main' : 'text.secondary',
                        '&:hover': { bgcolor: 'action.hover' },
                    }}
                >
                    <Badge
                        badgeContent={jobs.length}
                        color={running > 0 ? 'info' : 'default'}
                        max={99}
                        sx={{ '& .MuiBadge-badge': { fontSize: '0.6rem', minWidth: '14px', height: '14px', padding: '0 4px' } }}
                    >
                        <QueueIcon sx={{ fontSize: '1rem' }} />
                    </Badge>
                    {running > 0 && (
                        <Typography variant="caption" sx={{ ml: 0.75, fontSize: '0.65rem' }}>
                            {t('layout.taskQueue.runningCount', { count: running })}
                        </Typography>
                    )}
                </Box>
            </Tooltip>

            <Popover
                open={open}
                anchorEl={anchorEl}
                onClose={() => setAnchorEl(null)}
                anchorOrigin={{ vertical: 'top', horizontal: 'right' }}
                transformOrigin={{ vertical: 'bottom', horizontal: 'right' }}
                sx={{ zIndex: LIST_Z_INDEX }}
                slotProps={{
                    paper: {
                        'aria-label': t('layout.taskQueue.title'),
                        sx: { width: 360, maxHeight: 'min(480px, 70vh)', display: 'flex', flexDirection: 'column' },
                    },
                }}
            >
                <Typography variant="subtitle2" sx={{ px: 1.5, pt: 1.25, pb: 0.5, fontWeight: 600, flexShrink: 0 }}>
                    {t('layout.taskQueue.title')}
                </Typography>
                {loadFailed && (
                    <Typography variant="caption" color="error" sx={{ px: 1.5, pb: 0.5, flexShrink: 0 }}>
                        {t('layout.taskQueue.fetchFailed')}
                    </Typography>
                )}
                <Box role="list" sx={{ display: 'flex', flexDirection: 'column', minHeight: 0, overflowY: 'auto', pb: 0.75 }}>
                    {jobs.map((job) => (
                        <JobRow
                            key={job.id}
                            job={job}
                            stopping={isStopping(job)}
                            failure={failures[job.id]}
                            onCancel={() => cancel(job)}
                            onContextMenu={(e) => menu.open(e, job)}
                        />
                    ))}
                </Box>
                {jobs.length === 0 && !loadFailed && (
                    <Typography variant="body2" sx={{ color: 'text.secondary', px: 1.5, pb: 1.5 }}>
                        {t('layout.taskQueue.empty')}
                    </Typography>
                )}
            </Popover>
            <EntityContextMenu
                anchorPosition={open && picked ? menu.anchorPosition : null}
                onClose={menu.close}
                zIndex={LIST_Z_INDEX + 1}
                actions={
                    picked && (picked.cancellable || isStopping(picked))
                        ? [{
                            label: isStopping(picked) ? t('layout.taskQueue.stopping') : t('jobs.list.cancelJob'),
                            icon: <CloseIcon fontSize="small" />,
                            disabled: isStopping(picked),
                            onClick: () => cancel(picked),
                        }]
                        : [{ label: t('layout.taskQueue.cannotCancel'), disabled: true }]
                }
            />
        </>
    );
};

export default TaskQueueIndicator;
