import { useMemo, useState } from 'react';
import type { DocxSection } from '../api';

/** The headings of the document, indented by level, with what changed under each. Click one to go there. */
export function OutlinePanel({ sections, onJump }: { sections: DocxSection[]; onJump: (s: DocxSection) => void }) {
    const [only, setOnly] = useState(false);
    const [query, setQuery] = useState('');
    const rows = useMemo(() => {
        const q = query.trim().toLowerCase();
        return sections.filter(s => (!only || s.counts.ins + s.counts.del + s.counts.move + s.counts.comments > 0 || s.status) && (!q || s.title.toLowerCase().includes(q)));
    }, [sections, only, query]);
    const base = Math.min(...sections.map(s => s.level), 1);
    return (
        <div className="dx-panel">
            <div className="dx-tools">
                <input className="search" type="search" placeholder="Find a heading" aria-label="Find a heading" value={query} onChange={e => setQuery(e.target.value)} />
                <label className="dx-check"><input type="checkbox" checked={only} onChange={e => setOnly(e.target.checked)} /><span>Only headings with changes or comments</span></label>
            </div>
            {rows.length === 0 ? <p className="empty">{sections.length ? 'No headings match.' : 'This document has no headings.'}</p> : (
                <ul className="dx-outline">
                    {rows.map(s => (
                        <li key={s.id} style={{ ['--depth' as string]: Math.max(0, s.level - base) }}>
                            <button type="button" className="dx-outline__item" onClick={() => onJump(s)}>
                                <span className={`dx-outline__title ${s.status === 'deleted' ? 'dx-del' : ''}`}>{s.label ? `${s.label} ` : ''}{s.title}</span>
                                <span className="dx-outline__counts">
                                    {s.status && <span className={`dx-kind dx-kind--${s.status === 'deleted' ? 'del' : s.status === 'inserted' ? 'ins' : 'rep'}`}>{s.status === 'deleted' ? 'Removed' : s.status === 'inserted' ? 'New' : 'Renamed'}</span>}
                                    {s.counts.ins > 0 && <span className="dx-count dx-count--ins" title="Insertions">+{s.counts.ins}</span>}
                                    {s.counts.del > 0 && <span className="dx-count dx-count--del" title="Deletions">−{s.counts.del}</span>}
                                    {s.counts.comments > 0 && <span className="dx-count" title="Comment threads">{s.counts.comments} ✎</span>}
                                </span>
                            </button>
                        </li>))}
                </ul>)}
        </div>
    );
}
