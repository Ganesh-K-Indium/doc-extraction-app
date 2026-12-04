import { useEffect, useMemo, useState } from 'react';
import type { DocxComment, DocxSection } from '../api';
import { fmtDate, plural } from './model';

type Show = 'open' | 'resolved' | 'all';

/** The comment threads, with the words each one is about. Open means the thread has not been marked resolved in Word. */
export function CommentsPanel({ comments, sections, selected, onSelect }: { comments: DocxComment[]; sections: DocxSection[]; selected: string | null; onSelect: (c: DocxComment) => void }) {
    const [show, setShow] = useState<Show>('open');
    const [author, setAuthor] = useState('');
    const [query, setQuery] = useState('');
    const threads = useMemo(() => comments.filter(c => !c.parent), [comments]);
    const byId = useMemo(() => new Map(comments.map(c => [c.id, c])), [comments]);
    const authors = useMemo(() => [...new Set(comments.map(c => c.author))].sort(), [comments]);
    const counts = { open: threads.filter(t => !t.done).length, resolved: threads.filter(t => t.done).length, all: threads.length };
    const rows = useMemo(() => {
        const q = query.trim().toLowerCase();
        return threads.filter(t => {
            const all = [t, ...t.replies.map(r => byId.get(r)!).filter(Boolean)];
            return (show === 'all' || (show === 'open') === !t.done) && (!author || all.some(c => c.author === author)) && (!q || `${t.anchor.text} ${all.map(c => c.text).join(' ')}`.toLowerCase().includes(q));
        });
    }, [threads, byId, show, author, query]);
    useEffect(() => { if (selected) document.getElementById(`dc-${selected}`)?.scrollIntoView({ block: 'nearest' }); }, [selected]);

    return (
        <div className="dx-panel">
            <div className="dx-tools">
                <div className="seg" role="group" aria-label="Which threads">
                    {(['open', 'resolved', 'all'] as Show[]).map(s => <button key={s} aria-pressed={show === s} className={show === s ? 'seg__on' : ''} onClick={() => setShow(s)}>{s[0].toUpperCase() + s.slice(1)} {counts[s]}</button>)}
                </div>
                <div className="dx-row">
                    <input className="search" type="search" placeholder="Search comments and the words they are on" aria-label="Search comments" value={query} onChange={e => setQuery(e.target.value)} />
                    <label className="dx-select dx-select--tight">Who<select value={author} onChange={e => setAuthor(e.target.value)}><option value="">Everyone</option>{authors.map(a => <option key={a}>{a}</option>)}</select></label>
                </div>
            </div>
            {rows.length === 0 ? <p className="empty">{comments.length ? 'No comments match.' : 'This document has no comments.'}</p> : (
                <ol className="dx-list">
                    {rows.map(t => {
                        const replies = t.replies.map(r => byId.get(r)).filter((c): c is DocxComment => !!c);
                        const sec = t.section !== null ? sections[t.section] : null;
                        return (
                            <li key={t.id}>
                                <button id={`dc-${t.id}`} type="button" className={`dx-item dx-thread ${selected === t.id ? 'dx-item--on' : ''}`} aria-current={selected === t.id} onClick={() => onSelect(t)}>
                                    <span className="dx-item__head">
                                        <span className={`dx-kind ${t.done ? 'dx-kind--ins' : 'dx-kind--rep'}`}>{t.done ? 'Resolved' : 'Open'}</span>
                                        {sec && <span className="dx-where dx-where--inline">{sec.path.join(' › ')}</span>}
                                    </span>
                                    {t.anchor.text && <q className="dx-quote">{t.anchor.text.length > 200 ? `${t.anchor.text.slice(0, 200).trimEnd()}…` : t.anchor.text}{t.anchor.on_deleted_text && <span className="muted"> (deleted text)</span>}</q>}
                                    {!t.anchor.text && t.point && <span className="dx-quote muted">On a point in the text, not on words</span>}
                                    {[t, ...replies].map((c, i) => (
                                        <span key={c.id} className={i ? 'dx-reply' : 'dx-say'}>
                                            <b>{c.author}</b> <time className="muted">{fmtDate(c.date, c.date_is_utc)}</time>
                                            <span className="dx-say__text">{c.text || <i className="muted">(empty)</i>}</span>
                                        </span>))}
                                </button>
                            </li>);
                    })}
                </ol>)}
            {rows.length > 0 && <p className="dx-foot muted">{plural(rows.length, 'thread')}, {plural(comments.length, 'comment')} in all</p>}
        </div>
    );
}
