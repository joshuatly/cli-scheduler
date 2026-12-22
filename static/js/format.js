// Client-side formatters for timestamps and durations.

// The API sends times in the server's time zone without saying which one that is.
// Add it, or a browser in another zone would be off by the difference.
const SERVER_OFFSET = document.documentElement.dataset.utcOffset || '';

export function parseIso(s) {
    if (!s) return null;
    const hasZone = /(Z|[+-]\d\d:?\d\d)$/.test(s);
    const d = new Date(hasZone ? s : s + SERVER_OFFSET);
    return isNaN(d.getTime()) ? null : d;
}

export function timeAgo(isoString, now = new Date()) {
    const d = parseIso(isoString);
    if (!d) return '';
    const seconds = Math.max(0, (now - d) / 1000);
    if (seconds < 60) return 'Just now';
    if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
    if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
    return `${Math.floor(seconds / 86400)}d ago`;
}

export function duration(startIso, endIso, now = new Date()) {
    const start = parseIso(startIso);
    if (!start) return '';
    const end = parseIso(endIso) || now;
    const seconds = Math.max(0, Math.floor((end - start) / 1000));
    if (seconds < 60) return `${seconds}s`;
    if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    return `${h}h ${m}m`;
}

export function escapeHtml(value) {
    if (value == null) return '';
    return String(value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}
