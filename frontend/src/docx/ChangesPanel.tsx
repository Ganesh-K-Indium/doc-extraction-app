import { useEffect, useMemo, useState } from 'react';
import type { DocxChange, DocxSection } from '../api';
import { EDIT_LABEL, fmtDate, GROUPS, groupEdits, plural, type Edit, type Group } from './model';

const PAGE = 100;
const clip = (s: string, n = 240) => (s.length > n ? `${s.slice(0, n).trimEnd()}…` : s);
const tone = (k: Edit['kind']) => (k === 'insert' || k === 'move_in' || k === 'move_to' || k === 'row_ins' || k === 'cell_ins' || k === 'para_ins' ? 'ins'
    : k === 'delete' || k === 'move_out' || k === 'move_from' || k === 'row_del' || k === 'cell_del' || k === 'para_del' ? 'del' : k === 'replace' ? 'rep' : 'fmt');

/** What was changed in the document, one edit to a line. Filter by kind, person, section or words; click one to see it in the text. */
export function ChangesPanel({ changes, sections, selected, onSelect }: { changes: DocxChange[]; sections: DocxSection[]; selected: string | null; onSelect: (e: Edit) => void }) {
    const [group, setGroup] = useState<Group>('edits');
    const [author, setAuthor] = useState('');
    const [section, setSection] = useState('');
    const [query, setQuery] = useState('');
    const [contents, setContents] = useState(false);
    const [shown, setShown] = useState(PAGE);

    const all = useMemo(() => groupEdits(changes.filter(c => contents || !c.in_contents)), [changes, contents]);
    const counts = useMemo(() => Object.fromEntries(GROUPS.map(([g]) => [g, g === 'all' ? all.length : all.filter(e => e.group === g).length])) as Record<Group, number>, [all]);
    const authors = useMemo(() => [...new Set(changes.map(c => c.author))].sort(), [changes]);
    const rows = useMemo(() => {
        const q = query.trim().toLowerCase();
        return all.filter(e => (group === 'all' || e.group === group) && (!author || e.author === author) && (!section || String(e.section) === section)
            && (!q || `${e.inserted} ${e.deleted} ${e.text}`.toLowerCase().includes(q)));
    }, [all, group, author, section, query]);
    const reset = (f: () => void) => { f(); setShown(PAGE); };

    // j / k step through the list, as they do through the values of a PDF
    const at = rows.findIndex(r => r.key === selected);
    useEffect(() => {
        const onKey = (ev: KeyboardEvent) => {
            const t = ev.target as HTMLElement;
            if (t.closest('input, textarea, select, [contenteditable]') || ev.metaKey || ev.ctrlKey || ev.altKey || !rows.length) return;
            if (ev.key !== 'j' && ev.key !== 'k') return;
            const next = rows[Math.max(0, Math.min(rows.length - 1, (at < 0 ? (ev.key === 'j' ? -1 : rows.length) : at) + (ev.key === 'j' ? 1 : -1)))];
            if (next) { if (rows.indexOf(next) >= shown) setShown(rows.indexOf(next) + 1); onSelect(next); ev.preventDefault(); }
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [rows, at, shown, onSelect]);
    useEffect(() => { if (selected) document.getElementById(`dx-${selected}`)?.scrollIntoView({ block: 'nearest' }); }, [selected]);

    return (
        <div className="dx-panel">
            <div className="dx-tools">
                <div className="seg" role="group" aria-label="Kind of change">
                    {GROUPS.map(([g, label]) => <button key={g} aria-pressed={group === g} className={group === g ? 'seg__on' : ''} onClick={() => reset(() => setGroup(g))}>{label}{counts[g] ? ` ${counts[g].toLocaleString()}` : ''}</button>)}
                </div>
                <div className="dx-row">
                    <input className="search" type="search" placeholder="Search the changed words" aria-label="Search the changed words" value={query} onChange={e => reset(() => setQuery(e.target.value))} />
                </div>
                <div className="dx-row">
                    <label className="dx-select">Who<select value={author} onChange={e => reset(() => setAuthor(e.target.value))}><option value="">Everyone</option>{authors.map(a => <option key={a}>{a}</option>)}</select></label>
                    <label className="dx-select">Where<select value={section} onChange={e => reset(() => setSection(e.target.value))}><option value="">Whole document</option>
                        {sections.filter(s => s.counts.ins + s.counts.del + s.counts.move + s.counts.fmt + s.counts.other > 0).map(s => <option key={s.id} value={s.id}>{'· '.repeat(Math.max(0, s.level - 1))}{s.title.slice(0, 60)}</option>)}</select></label>
                </div>
                <label className="dx-check"><input type="checkbox" checked={contents} onChange={e => reset(() => setContents(e.target.checked))} />
                    <span>Include the table of contents <span className="muted">(Word rewrites it, so its changes are not edits anyone made)</span></span></label>
            </div>
            {rows.length === 0 ? <p className="empty">{changes.length ? 'No changes match.' : 'This document has no tracked changes.'}</p> : (
                <ol className="dx-list">
                    {rows.slice(0, shown).map(e => (
                        <li key={e.key}>
                            <button id={`dx-${e.key}`} type="button" className={`dx-item ${selected === e.key ? 'dx-item--on' : ''}`} aria-current={selected === e.key} onClick={() => onSelect(e)}>
                                <span className="dx-item__head">
                                    <span className={`dx-kind dx-kind--${tone(e.kind)}`}>{EDIT_LABEL[e.kind] ?? e.kind}</span>
                                    <span className="dx-by">{e.author}</span>
                                    <time className="dx-when" title={e.dateIsUtc ? undefined : 'Word recorded this time without a time zone, so it is shown as written'}>{fmtDate(e.date, e.dateIsUtc)}</time>
                                </span>
                                {e.section !== null && sections[e.section] && <span className="dx-where">{sections[e.section].path.join(' › ')}</span>}
                                <span className="dx-text">
                                    {e.deleted && <del className="dx-del">{clip(e.deleted)}</del>}{e.deleted && e.inserted && ' '}
                                    {e.inserted && <ins className="dx-ins">{clip(e.inserted)}</ins>}
                                    {!e.deleted && !e.inserted && e.text && <span>{clip(e.text)}</span>}
                                    {e.insertedThenDeleted && <span className="muted"> (inserted, then deleted by {e.author})</span>}
                                </span>
                            </button>
                        </li>))}
                </ol>)}
            {rows.length > shown && <p className="listmore"><button className="btn" onClick={() => setShown(n => n + PAGE)}>Show {Math.min(PAGE, rows.length - shown)} more</button> <span className="muted">{shown} of {rows.length.toLocaleString()}</span></p>}
            {rows.length > 0 && <p className="dx-foot muted"><kbd>j</kbd> <kbd>k</kbd> move · {plural(rows.length, 'change')}</p>}
        </div>
    );
}
