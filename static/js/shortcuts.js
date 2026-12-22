// Left/right arrow navigation, shared by the dashboard and job pages.

// Dropdowns are not included: they keep focus after a choice, and up/down still
// works on them, so left/right can go on turning pages.
function isEditing() {
    const el = document.activeElement;
    if (!el || el.type === 'checkbox') return false; // arrows do nothing in a checkbox
    return (el.isContentEditable || ['INPUT', 'TEXTAREA'].includes(el.tagName));
}

export function bindArrowKeys({ onLeft, onRight }) {
    document.addEventListener('keydown', (event) => {
        const handler = { ArrowLeft: onLeft, ArrowRight: onRight }[event.key];
        if (!handler || event.defaultPrevented || event.repeat) return;
        // Leave browser shortcuts (Alt+Left = back) and text selection alone.
        if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
        if (isEditing()) return;
        event.preventDefault();
        handler();
    });
}
