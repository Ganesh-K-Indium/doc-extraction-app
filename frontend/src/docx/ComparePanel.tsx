import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, type CompareChange, type CompareResult, type CompareStatus, type Summary } from '../api';
import { plural } from './model';

const PAGE = 60;
const LABEL: Record<CompareStatus, string> = { added: 'Added', removed: 'Removed', modified: 'Edited', moved_in: 'Moved here', moved_out: 'Moved away' };
const TONE: Record<CompareStatus, string> = { added: 'ins', removed: 'del', modified: 'rep', moved_in: 'ins', moved_out: 'del' };
type Words = { k: 'same' | 'ins' | 'del'; t: string }[];

const Diff = ({ words }: { words: Words }) => <>{words.map((w, i) => (w.k === 'ins' ? <ins key={i} className="dx-ins">{w.t}</ins> : w.k === 'del' ? <del key={i} className="dx-del">{w.t}</del> : <span key={i}>{w.t}</span>))}</>;
const clip = (s: string, n = 400) => (s.length > n ? `${s.slice(0, n).trimEnd()}…` : s);
/** The paragraph or table an item lives in, to scroll the document to (a row is `<table>.r<row>`). */
const blockOf = (c: CompareChange) => (c.a ?? c.b)?.id.split('.r')[0] ?? null;

type Asked = { key: string; result?: CompareResult; error?: string };

/** Compare this document with another in the workspace: what is in one and not the other, word by word, with the amounts and dates that differ called out. */
export function ComparePanel({ wid, id, filename, others, onJump }: { wid: string; id: string; filename: string; others: Summary[]; onJump: (block: string | null) => void }) {
    const [chosen, setChosen] = useState('');
    const [aView, setAView] = useState<'final' | 'original'>('final');
    const [bView, setBView] = useState<'final' | 'original'>('final');
    const [got, setGot] = useState<Asked | null>(null);

    const choices = useMemo(() => others.filter(o => o.kind === 'docx' && o.status === 'done' && o.id !== id), [others, id]);
    const other = choices.some(o => o.id === chosen) ? chosen : (choices[0]?.id ?? '');
    const key = `${id}|${other}|${aView}|${bView}`;
    useEffect(() => {
        if (!other) return;
        let live = true;
        api.docx.compare(wid, id, other, aView, bView).then(r => { if (live) setGot({ key, result: r }); }).catch(e => { if (live) setGot({ key, error: (e as Error).message }); });
        return () => { live = false; };
    }, [wid, id, other, aView, bView, key]);
    const answer = got?.key === key ? got : null;         // the answer to an earlier question is not shown under a new one

    if (choices.length === 0) return <div className="dx-panel"><p className="empty">Add a second Word document to this workspace to compare it with this one.</p></div>;
    const name = (s: Summary) => s.filename.replace(/\.docx$/i, '');
    const side = (t: string) => (t === 'final' ? 'with its changes accepted' : 'as it was before its changes');
    return (
        <div className="dx-panel">
            <div className="dx-tools">
                <label className="dx-select dx-select--wide">Compare with<select value={other} onChange={e => setChosen(e.target.value)}>{choices.map(o => <option key={o.id} value={o.id}>{name(o)}</option>)}</select></label>
                <div className="dx-row">
                    <label className="dx-select">This one<select value={aView} onChange={e => setAView(e.target.value as 'final' | 'original')}><option value="final">Changes accepted</option><option value="original">Before the changes</option></select></label>
                    <label className="dx-select">The other<select value={bView} onChange={e => setBView(e.target.value as 'final' | 'original')}><option value="final">Changes accepted</option><option value="original">Before the changes</option></select></label>
                </div>
                <p className="dx-note muted">Reading <b>{filename}</b> {side(aView)} against the other {side(bView)}. “Added” is in the other one only.</p>
            </div>
            {!answer && <p className="muted dx-pad" role="status">Comparing…</p>}
            {answer?.error && <p className="notice notice--error" role="alert">{answer.error}</p>}
            {answer?.result && <CompareResults key={key} wid={wid} result={answer.result} onJump={onJump} />}
        </div>
    );
}

/** The differences found, with their filters. Made anew (so its filters start clear) whenever the question changes. */
function CompareResults({ wid, result, onJump }: { wid: string; result: CompareResult; onJump: (block: string | null) => void }) {
    const [status, setStatus] = useState<'all' | 'values' | CompareStatus>('all');
    const [section, setSection] = useState('');
    const [query, setQuery] = useState('');
    const [shown, setShown] = useState(PAGE);
    const [picked, setPicked] = useState<number | null>(null);
    const rows = useMemo(() => {
        const q = query.trim().toLowerCase();
        return result.changes.filter(c => (status === 'all' || (status === 'values' ? !!c.values && (c.values.removed.length + c.values.added.length) > 0 : c.status === status))
            && (!section || c.path.join(' › ') === section) && (!q || `${c.a?.text ?? ''} ${c.b?.text ?? ''}`.toLowerCase().includes(q)));
    }, [result, status, section, query]);
    const reset = (f: () => void) => { f(); setShown(PAGE); };
    return (
        <>
            <div className="dx-tools">
                <div className="seg" role="group" aria-label="Kind of difference">
                    <button className={status === 'all' ? 'seg__on' : ''} aria-pressed={status === 'all'} onClick={() => reset(() => setStatus('all'))}>All {result.total}</button>
                    {(['modified', 'added', 'removed'] as CompareStatus[]).map(s => <button key={s} className={status === s ? 'seg__on' : ''} aria-pressed={status === s} onClick={() => reset(() => setStatus(s))}>{LABEL[s]} {result.counts[s]}</button>)}
                    {result.value_changes > 0 && <button className={status === 'values' ? 'seg__on' : ''} aria-pressed={status === 'values'} onClick={() => reset(() => setStatus('values'))} title="Edits where a date, amount, percentage or phone number differs">Values {result.value_changes}</button>}
                </div>
                <div className="dx-row">
                    <input className="search" type="search" placeholder="Search the compared text" aria-label="Search the compared text" value={query} onChange={e => reset(() => setQuery(e.target.value))} />
                    <label className="dx-select dx-select--tight">Where<select value={section} onChange={e => reset(() => setSection(e.target.value))}><option value="">Whole document</option>{result.sections.map(s => <option key={s.title} value={s.title}>{s.title.slice(0, 70)}</option>)}</select></label>
                </div>
                <p className="dx-note muted">{plural(result.unchanged, 'paragraph')} are the same in both. <Link to={`/app/w/${wid}/e/${result.b.id}`}>Open the other document</Link></p>
            </div>
            {rows.length === 0 ? <p className="empty">{result.total ? 'Nothing matches.' : 'The two documents say the same thing.'}</p> : (
                <ol className="dx-list">
                    {rows.slice(0, shown).map(c => {
                        const label = c.status === 'modified' && c.label ? `${c.label.a ?? '—'} → ${c.label.b ?? '—'}` : null;
                        return (
                            <li key={c.n}>
                                <button type="button" className={`dx-item ${picked === c.n ? 'dx-item--on' : ''}`} aria-current={picked === c.n} onClick={() => { setPicked(c.n); onJump(c.a ? blockOf(c) : null); }}>
                                    <span className="dx-item__head"><span className={`dx-kind dx-kind--${TONE[c.status]}`}>{LABEL[c.status]}</span>{(c.a ?? c.b)?.kind === 'row' && <span className="dx-kind dx-kind--fmt">Table row</span>}{label && <span className="dx-by">numbered {label}</span>}</span>
                                    {c.path.length > 0 && <span className="dx-where">{c.path.join(' › ')}</span>}
                                    {c.cells ? (
                                        <span className="dx-text">{c.cells.map((x, i) => (x.changed ? <span key={i} className="dx-cell"><span className="muted">Cell {i + 1}: </span>{x.words ? <Diff words={x.words} /> : x.b}</span> : null))}</span>
                                    ) : c.words ? <span className="dx-text"><Diff words={c.words} /></span>
                                        : <span className="dx-text">{c.status === 'removed' || c.status === 'moved_out' ? <del className="dx-del">{clip((c.a as { text: string }).text)}</del> : <ins className="dx-ins">{clip((c.b as { text: string }).text)}</ins>}</span>}
                                    {c.values && (c.values.removed.length > 0 || c.values.added.length > 0) && (
                                        <span className="dx-values">{c.values.removed.map((v, i) => <span key={`r${i}`} className="dx-value dx-value--del" title={v.type}>{v.value}</span>)}{c.values.removed.length > 0 && c.values.added.length > 0 && <span aria-hidden="true">→</span>}{c.values.added.map((v, i) => <span key={`a${i}`} className="dx-value dx-value--ins" title={v.type}>{v.value}</span>)}</span>)}
                                </button>
                            </li>);
                    })}
                </ol>)}
            {rows.length > shown && <p className="listmore"><button className="btn" onClick={() => setShown(n => n + PAGE)}>Show {Math.min(PAGE, rows.length - shown)} more</button> <span className="muted">{shown} of {rows.length}</span></p>}
        </>
    );
}
