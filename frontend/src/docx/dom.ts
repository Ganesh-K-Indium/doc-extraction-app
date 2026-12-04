/** Paint the current selection onto the page: the words of the selected changes, and the paragraph (or table) the selection is in or the comment is on.
 *  Done on the DOM, after React has drawn, so the page itself is never redrawn for it. */
export function paint(root: HTMLElement | null, changeIds: number[], block: string | null, commentBlocks: string[]): void {
    if (!root) return;
    root.querySelectorAll('.rl-on, .rl-p--mine, .rl-p--asked').forEach(e => e.classList.remove('rl-on', 'rl-p--mine', 'rl-p--asked'));
    for (const id of changeIds) root.querySelectorAll(`[data-c="${id}"]`).forEach(e => e.classList.add('rl-on'));
    if (block) root.querySelector(`#rl-${CSS.escape(block)}`)?.classList.add('rl-p--mine');
    for (const b of commentBlocks) root.querySelector(`#rl-${CSS.escape(b)}`)?.classList.add('rl-p--asked');
}

/** Bring a block into view and let it settle (the browser lays long documents out lazily, so the first scroll can land a little short). */
export function scrollToBlock(scroller: HTMLElement | null, id: string | null | undefined): void {
    if (!scroller || !id) return;
    const go = () => {
        const el = scroller.querySelector<HTMLElement>(`#rl-${CSS.escape(id)}`);
        if (!el) return;
        const box = el.getBoundingClientRect(), view = scroller.getBoundingClientRect();
        scroller.scrollTo({ top: scroller.scrollTop + (box.top - view.top) - view.height / 3, behavior: 'auto' });
    };
    go();
    requestAnimationFrame(go);
}
