// Dashboard view: polls the /api/jobs endpoint and updates the table in place.
// Replaces the old <meta http-equiv="refresh"> full-page reload.

import { api } from './api.js';
import { duration, escapeHtml, timeAgo } from './format.js';
import { bindArrowKeys } from './shortcuts.js';
import { toast } from './toast.js';

const POLL_INTERVAL_MS = 3000;
const ACTIVE_STATUSES = new Set(['queued', 'running']);

const state = {
    page: 1,
    perPage: 20,
    status: '',
    totalPages: 1,
    totalJobs: 0,
    hasActive: false,
    jobs: [], // the page as last rendered
    selected: new Set(), // ids to rerun; kept when turning pages
    timer: null,
    abort: null,
    visible: !document.hidden,
};

function $(selector) {
    return document.querySelector(selector);
}

function readStateFromUrl() {
    const params = new URLSearchParams(window.location.search);
    state.page = Math.max(1, parseInt(params.get('page') || '1', 10) || 1);
    state.perPage = Math.max(1, parseInt(params.get('per_page') || '20', 10) || 20);
    state.status = params.get('status') || '';
}

function writeStateToUrl({ replace = false } = {}) {
    const params = new URLSearchParams();
    if (state.page !== 1) params.set('page', state.page);
    if (state.perPage !== 20) params.set('per_page', state.perPage);
    if (state.status) params.set('status', state.status);

    const query = params.toString();
    const url = `${window.location.pathname}${query ? '?' + query : ''}`;
    const method = replace ? 'replaceState' : 'pushState';
    window.history[method]({ page: state.page, status: state.status }, '', url);
}

/** Failed, and not rerun yet. A rerun that was cancelled leaves the job still to do. */
function canRerun(job) {
    return job.status === 'failed' && (!job.latest_rerun || job.latest_rerun.status === 'cancelled');
}

function renderRows(jobs) {
    const tbody = $('#jobs-tbody');
    state.jobs = jobs;
    for (const job of jobs) {
        if (!canRerun(job)) state.selected.delete(job.id);
    }
    // Replacing the rows drops the keyboard focus; put it back on the same control.
    const focused = tbody.contains(document.activeElement) ? document.activeElement : null;
    const focusedJob = focused?.closest('tr')?.dataset.jobId;
    const focusedAction = focused?.dataset.action;

    if (!jobs.length) {
        tbody.innerHTML = '';
        $('#empty-state').hidden = false;
        renderSelection();
        return;
    }
    $('#empty-state').hidden = true;

    tbody.innerHTML = jobs.map(renderRow).join('');
    renderSelection();
    if (focusedJob && focusedAction) {
        tbody.querySelector(`[data-job-id="${CSS.escape(focusedJob)}"] [data-action="${focusedAction}"]`)?.focus();
    }
}

function renderSelection() {
    const count = state.selected.size;
    $('#bulk-actions').hidden = count === 0;
    $('#rerun-selected').textContent = `Rerun selected (${count})`;

    const selectable = state.jobs.filter(canRerun);
    const chosen = selectable.filter((job) => state.selected.has(job.id)).length;
    const all = $('#select-all');
    all.disabled = selectable.length === 0;
    all.checked = chosen > 0 && chosen === selectable.length;
    all.indeterminate = chosen > 0 && chosen < selectable.length;
}

/** How this job relates to others: rerun, a rerun itself, or a duplicate. */
function renderRelations(job) {
    const link = (id, text) => `<small><a href="/job/${encodeURIComponent(id)}">${escapeHtml(text)}</a></small>`;
    const parts = [];
    if (job.latest_rerun) parts.push(link(job.latest_rerun.id, `↻ Rerun: ${job.latest_rerun.status}`));
    if (job.rerun_of) parts.push(link(job.rerun_of, '↻ Rerun of earlier job'));
    if (job.status === 'unconfirmed' && job.duplicate_of) parts.push(link(job.duplicate_of, 'Same as earlier job'));
    return parts.join('');
}

function renderActions(job, jobUrl) {
    const button = (action, label) => `<button type="button" class="btn-link" data-action="${action}">${label}</button>`;
    const parts = [`<a href="${jobUrl}">View</a>`];
    if (canRerun(job)) parts.push(button('rerun', 'Rerun'));
    if (job.status === 'unconfirmed') parts.push(button('confirm', 'Confirm'), button('cancel', 'Cancel'));
    return `<div class="stack-sm">${parts.join('')}</div>`;
}

function renderRow(job) {
    const inputArg = job.input_arg || '';
    const timeline = renderTimeline(job);
    const durations = renderDurations(job);
    const query = state.status ? `?status=${encodeURIComponent(state.status)}` : '';
    const jobUrl = `/job/${encodeURIComponent(job.id)}${query}`;
    const checkbox = canRerun(job)
        ? `<input type="checkbox" data-action="select" aria-label="Select this failed job" ${state.selected.has(job.id) ? 'checked' : ''}>`
        : '';

    return `
        <tr data-job-id="${escapeHtml(job.id)}">
            <td class="select-cell">${checkbox}</td>
            <td>
                <div class="stack-sm">
                    <span><span class="status ${escapeHtml(job.status)}">${escapeHtml(job.status)}</span></span>
                    ${renderRelations(job)}
                </div>
            </td>
            <td>${escapeHtml(job.preset || '')}</td>
            <td title="${escapeHtml(job.command || '')}" style="max-width: 400px;">
                <div class="cell-primary">${escapeHtml(inputArg)}</div>
                <small class="cell-secondary">${escapeHtml(job.command || '')}</small>
            </td>
            <td>${timeline}</td>
            <td>${durations}</td>
            <td>${renderActions(job, jobUrl)}</td>
        </tr>
    `;
}

function renderTimeline(job) {
    const parts = [`<div title="${escapeHtml(job.created_at || '')}">Created: ${escapeHtml(timeAgo(job.created_at))}</div>`];
    if (job.start_time) {
        parts.push(`<small class="text-secondary" title="${escapeHtml(job.start_time)}">Started: ${escapeHtml(timeAgo(job.start_time))}</small>`);
    }
    if (job.end_time) {
        parts.push(`<small class="text-secondary" title="${escapeHtml(job.end_time)}">Completed: ${escapeHtml(timeAgo(job.end_time))}</small>`);
    }
    return `<div class="timeline-cell">${parts.join('')}</div>`;
}

function renderDurations(job) {
    const parts = [];
    if (job.end_time && job.start_time) {
        parts.push(`<div title="Execution time">Ran: ${escapeHtml(duration(job.start_time, job.end_time))}</div>`);
    } else if (job.start_time && job.status === 'running') {
        parts.push(`<div title="Current runtime">Running: ${escapeHtml(duration(job.start_time))}</div>`);
    } else {
        parts.push('<span class="text-secondary">-</span>');
    }
    if (job.start_time) {
        parts.push(`<small class="text-secondary" title="Time in queue">Queued: ${escapeHtml(duration(job.created_at, job.start_time))}</small>`);
    }
    return `<div class="timeline-cell">${parts.join('')}</div>`;
}

function renderPagination() {
    const container = $('#pagination');
    if (state.totalPages <= 1) {
        container.innerHTML = '';
        return;
    }

    const buttons = [];
    buttons.push(pageButton(state.page - 1, '&laquo; Prev', state.page === 1, 'Previous page (←)'));

    for (const p of pageNumbers(state.page, state.totalPages)) {
        if (p === null) {
            buttons.push('<span class="ellipsis">…</span>');
        } else if (p === state.page) {
            buttons.push(`<span class="btn active">${p}</span>`);
        } else {
            buttons.push(`<button type="button" class="btn" data-page="${p}">${p}</button>`);
        }
    }

    buttons.push(pageButton(state.page + 1, 'Next &raquo;', state.page === state.totalPages, 'Next page (→)'));
    container.innerHTML = buttons.join('');
}

function pageButton(targetPage, label, disabled, title) {
    if (disabled) {
        return `<span class="btn" aria-disabled="true">${label}</span>`;
    }
    return `<button type="button" class="btn" data-page="${targetPage}" title="${title}">${label}</button>`;
}

function pageNumbers(current, total) {
    const pages = [];
    const start = Math.max(1, current - 2);
    const end = Math.min(total, current + 2);
    if (start > 1) {
        pages.push(1);
        if (start > 2) pages.push(null);
    }
    for (let p = start; p <= end; p += 1) pages.push(p);
    if (end < total) {
        if (end < total - 1) pages.push(null);
        pages.push(total);
    }
    return pages;
}

function updateMeta() {
    const meta = $('#jobs-meta');
    if (!meta) return;
    if (state.totalJobs === 0) {
        meta.textContent = '';
        return;
    }
    const start = (state.page - 1) * state.perPage + 1;
    const end = Math.min(state.page * state.perPage, state.totalJobs);
    meta.textContent = `${start}-${end} of ${state.totalJobs}`;
}

function setLive(active) {
    const el = $('#live-indicator');
    if (!el) return;
    el.classList.toggle('paused', !active);
    el.querySelector('.label').textContent = active ? 'Live' : 'Paused';
}

async function fetchAndRender() {
    if (state.abort) state.abort.abort();
    const controller = new AbortController();
    state.abort = controller;
    try {
        const data = await api.listJobs({
            page: state.page,
            perPage: state.perPage,
            status: state.status,
        });
        // A newer request took over (e.g. quick page flips); drop this one.
        if (controller.signal.aborted) return;
        state.totalPages = data.total_pages;
        state.totalJobs = data.total;
        state.hasActive = data.jobs.some((j) => ACTIVE_STATUSES.has(j.status));

        if (state.page > state.totalPages && state.totalPages > 0) {
            state.page = state.totalPages;
            writeStateToUrl({ replace: true });
            return fetchAndRender();
        }

        renderRows(data.jobs);
        renderPagination();
        updateMeta();
    } catch (err) {
        if (err.name !== 'AbortError') {
            console.error('Failed to load jobs:', err);
            toast(`Failed to load jobs: ${err.message}`, { type: 'error' });
        }
    }
}

function schedule() {
    clearTimeout(state.timer);
    if (!state.visible) {
        setLive(false);
        return;
    }
    setLive(true);
    // Poll more frequently when there are active jobs so status feels real-time.
    const delay = state.hasActive ? POLL_INTERVAL_MS : POLL_INTERVAL_MS * 2;
    state.timer = setTimeout(async () => {
        await fetchAndRender();
        schedule();
    }, delay);
}

function goToPage(page) {
    if (page < 1 || page > state.totalPages) return;
    state.page = page;
    writeStateToUrl();
    fetchAndRender().then(schedule);
    window.scrollTo({ top: 0, behavior: 'smooth' });
}

/** Run one action with its button disabled, then show the result in the table. */
async function perform(button, action) {
    button.disabled = true;
    try {
        await action();
    } catch (err) {
        toast(err.message || 'Action failed', { type: 'error' });
    }
    await fetchAndRender();
    button.disabled = false;
    schedule();
}

function toastQueued(jobs) {
    const held = jobs.filter((job) => job.status === 'unconfirmed').length;
    const queued = jobs.length - held;
    if (queued) toast(`${queued} ${queued === 1 ? 'job' : 'jobs'} queued`, { type: 'success' });
    if (held) toast(`${held} already queued or finished since: confirm to run again`, { timeout: 7000 });
}

function onRowAction(event) {
    const button = event.target.closest('button[data-action]');
    if (!button) return;
    const id = button.closest('tr').dataset.jobId;
    const actions = {
        rerun: async () => toastQueued([await api.rerunJob(id)]),
        confirm: async () => toastQueued([await api.confirmJob(id)]),
        cancel: async () => {
            await api.cancelJob(id);
            toast('Job cancelled', { type: 'success' });
        },
    };
    perform(button, actions[button.dataset.action]);
}

function bindSelection() {
    const select = (id, on) => (on ? state.selected.add(id) : state.selected.delete(id));

    $('#jobs-tbody').addEventListener('change', (event) => {
        if (event.target.dataset.action !== 'select') return;
        select(event.target.closest('tr').dataset.jobId, event.target.checked);
        renderSelection();
    });
    $('#select-all').addEventListener('change', (event) => {
        state.jobs.filter(canRerun).forEach((job) => select(job.id, event.target.checked));
        renderRows(state.jobs);
    });
    $('#clear-selection').addEventListener('click', () => {
        state.selected.clear();
        renderRows(state.jobs);
    });
    $('#rerun-selected').addEventListener('click', (event) => {
        perform(event.currentTarget, async () => {
            const { jobs } = await api.rerunJobs([...state.selected]);
            state.selected.clear();
            toastQueued(jobs);
        });
    });
}

function bindEvents() {
    $('#jobs-tbody').addEventListener('click', onRowAction);
    bindSelection();

    $('#status-filter').addEventListener('change', (event) => {
        state.status = event.target.value;
        state.selected.clear();
        state.page = 1;
        writeStateToUrl();
        fetchAndRender().then(schedule);
    });

    $('#pagination').addEventListener('click', (event) => {
        const button = event.target.closest('[data-page]');
        if (!button) return;
        const targetPage = parseInt(button.dataset.page, 10);
        if (Number.isFinite(targetPage)) goToPage(targetPage);
    });

    bindArrowKeys({
        onLeft: () => goToPage(state.page - 1),
        onRight: () => goToPage(state.page + 1),
    });

    $('#refresh-now').addEventListener('click', () => {
        fetchAndRender().then(schedule);
    });

    window.addEventListener('popstate', () => {
        readStateFromUrl();
        syncFilterUi();
        fetchAndRender().then(schedule);
    });

    document.addEventListener('visibilitychange', () => {
        state.visible = !document.hidden;
        if (state.visible) {
            fetchAndRender().then(schedule);
        } else {
            clearTimeout(state.timer);
            setLive(false);
        }
    });
}

function syncFilterUi() {
    const filter = $('#status-filter');
    if (filter) filter.value = state.status;
}

async function init() {
    readStateFromUrl();
    syncFilterUi();
    bindEvents();
    await fetchAndRender();
    schedule();
}

init();
