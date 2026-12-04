import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api, meta, type RegistryType, type Summary } from '../api';
import { Suggestions } from '../components/Suggestions';
import { Icon } from '../components/Icon';
import { useWorkspace } from '../workspaceContext';

const STATE_LABEL: Record<Summary['status'], string> = { queued: 'Waiting', processing: 'Reading', done: 'Ready to review', failed: 'Failed' };
type View = 'all' | 'check' | 'working' | 'failed' | 'clean';
type Sort = 'new' | 'check' | 'name';
const VIEWS: [View, string][] = [['all', 'All'], ['check', 'To check'], ['working', 'Reading'], ['failed', 'Failed'], ['clean', 'Clean']];
const PAGE = 50;

const toCheck = (x: Summary) => (x.stats ? x.stats.needs_review + x.stats.errors : 0);
const inView = (x: Summary, v: View) =>
    v === 'all' || (v === 'check' && x.status === 'done' && toCheck(x) > 0) || (v === 'working' && (x.status === 'queued' || x.status === 'processing'))
    || (v === 'failed' && x.status === 'failed') || (v === 'clean' && x.status === 'done' && !!x.stats && toCheck(x) === 0);

/** How a file was read, in plain words: code reads digital pages, models read scans and handwriting. */
function ReadBy({ x }: { x: Summary }) {
    const s = x.stats;
    if (x.kind === 'docx') {
        const n = s?.revisions?.total ?? 0;
        return (
            <span className="kinds">
                <span className="kind kind--digital" title="A Word document, read from its own text: exact, with no OCR and no model">Word</span>
                {n > 0 && <span className="kind" title="Tracked changes in the file (not counting the table of contents)">{n.toLocaleString()} changes</span>}
                {s?.comments && s.comments.total > 0 && <span className="kind" title="Comment threads: open and resolved">{s.comments.threads} comments</span>}
            </span>);
    }
    if (!s || s.digital_pages === undefined) return null;
    return (
        <span className="kinds">
            {s.digital_pages > 0 && <span className="kind kind--digital" title="Real text in the PDF: read directly by code, exactly">Digital{s.digital_pages !== s.pages ? ` ${s.digital_pages}` : ''}</span>}
            {s.local_ocr_pages !== undefined ? (
                <>
                    {s.local_ocr_pages > 0 && <span className="kind kind--scan" title="Pictures of pages read by a local OCR engine on this server">Local OCR{s.local_ocr_pages !== s.pages ? ` ${s.local_ocr_pages}` : ''}</span>}
                    {(s.vision_pages ?? 0) > 0 && <span className="kind kind--vision" title={`Read by vision models and compared${s.escalated_pages ? `; ${s.escalated_pages} of them were sent on because local OCR was doubtful` : ''}`}>Vision{s.vision_pages !== s.pages ? ` ${s.vision_pages}` : ''}</span>}
                </>
            ) : (s.scanned_pages ?? 0) > 0 && <span className="kind kind--scan" title="Pictures of pages: read by vision models and compared">Scanned{s.scanned_pages !== s.pages ? ` ${s.scanned_pages}` : ''}</span>}
            {(s.handwritten_pages ?? 0) > 0 && <span className="kind kind--hand" title="A reader saw handwriting on these pages">Handwriting {s.handwritten_pages}</span>}
        </span>
    );
}

function ModelUse({ x }: { x: Summary }) {
    const u = x.stats?.usage;
    if (!u) return <span className="muted">{x.status === 'done' ? '–' : ''}</span>;
    if (u.calls === 0) return <span className="muted" title="Read entirely by code: no model was called">None</span>;
    const tip = Object.entries(u.by_stage).map(([k, v]) => `${k.replace(/_/g, ' ')}: ${v.toLocaleString()} tokens`).join('\n');
    return <span title={`${u.tokens.toLocaleString()} tokens\n${tip}`}>{u.tokens >= 1000 ? `${(u.tokens / 1000).toFixed(1)}k` : u.tokens}</span>;
}

const FIGS_KEY = 'pagewise:read-figures';      // remembered per browser: someone who wants figures read usually wants it every time

export default function ListPage() {
    const [items, setItems] = useState<Summary[] | null>(null);
    const [error, setError] = useState('');
    const [notes, setNotes] = useState<string[]>([]);
    const [busy, setBusy] = useState('');
    const [over, setOver] = useState(false);
    const [choice, setChoice] = useState('auto');
    const [readRest, setReadRest] = useState(false);
    const [scanReading, setScanReading] = useState('');
    const [readFigures, setReadFigures] = useState(() => { try { return localStorage.getItem(FIGS_KEY) === '1'; } catch { return false; } });
    const [types, setTypes] = useState<RegistryType[]>([]);
    const [llm, setLlm] = useState(true);
    const [view, setView] = useState<View>('all');
    const [sort, setSort] = useState<Sort>('new');
    const [query, setQuery] = useState('');
    const [shown, setShown] = useState(PAGE);
    const input = useRef<HTMLInputElement>(null);
    const nav = useNavigate();
    const { wid = '' } = useParams();
    const { reload, workspace } = useWorkspace();

    const loadTypes = useCallback(() => meta.registry(wid).then(r => setTypes(r.types.filter(t => t.template))).catch(() => undefined), [wid]);
    useEffect(() => { loadTypes(); }, [loadTypes]);
    useEffect(() => { meta.health().then(h => setLlm(h.llm)).catch(() => undefined); }, []);
    const load = useCallback(() => api.list(wid).then(setItems).catch(e => setError(e.message)), [wid]);
    useEffect(() => {
        load();
        const t = setInterval(() => { if (!document.hidden) load(); }, 3000);
        return () => clearInterval(t);
    }, [load]);
    const doneCount = items?.filter(x => x.status === 'done').length ?? 0;

    const upload = async (picked: FileList | File[] | null | undefined) => {
        const files = Array.from(picked ?? []).filter(f => /\.(pdf|docx)$/i.test(f.name) || f.type === 'application/pdf');
        if (!files.length) { if (picked && Array.from(picked).length) setError('Only PDF and Word (.docx) files can be read.'); return; }
        setError(''); setNotes([]);
        const failed: string[] = [];
        let last = '';
        for (let i = 0; i < files.length; i++) {
            setBusy(files.length > 1 ? `Uploading ${i + 1} of ${files.length}` : 'Uploading');
            try { last = (await api.upload(wid, files[i], choice, readRest && choice !== 'discover' && types.length > 0 && llm, scanReading, readFigures && llm)).id; }
            catch (e) { failed.push(`${files[i].name}: ${(e as Error).message}`); }
        }
        setBusy(''); if (input.current) input.current.value = '';
        reload(); load();
        if (failed.length) setNotes(failed);
        if (files.length === 1 && last && !failed.length) nav(`/app/w/${wid}/e/${last}`);
    };

    const counts = useMemo(() => Object.fromEntries(VIEWS.map(([v]) => [v, (items ?? []).filter(x => inView(x, v)).length])) as Record<View, number>, [items]);
    const rows = useMemo(() => {
        const q = query.trim().toLowerCase();
        const list = (items ?? []).filter(x => inView(x, view) && (!q || `${x.filename} ${(x.labels ?? []).join(' ')}`.toLowerCase().includes(q)));
        if (sort === 'check') list.sort((a, b) => toCheck(b) - toCheck(a) || b.created_at.localeCompare(a.created_at));
        else if (sort === 'name') list.sort((a, b) => a.filename.localeCompare(b.filename, undefined, { numeric: true }));
        return list;
    }, [items, view, sort, query]);

    const hint = choice === 'auto' ? 'For PDFs, known document types use their template; anything else is read without one.'
        : choice === 'discover' ? 'The whole file is read as one document, with no template.'
            : 'Every page is read with the template you picked. For a packet of several documents, use automatic detection.';

    const reading = (items ?? []).filter(x => x.status === 'queued' || x.status === 'processing').length;
    const toCheckTotal = (items ?? []).reduce((n, x) => n + (x.status === 'done' ? toCheck(x) : 0), 0);

    return (
        <main className="list">
            <header className="pagehead">
                <div className="pagehead__text">
                    <p className="pagehead__eyebrow">{workspace.name}</p>
                    <h1 className="page-title">Documents</h1>
                </div>
                {items && items.length > 0 && (
                    <div className="kpis" aria-label="This workspace">
                        <div className="kpi"><b>{items.length}</b><span>Documents</span></div>
                        <div className={toCheckTotal ? 'kpi kpi--flag' : 'kpi'} title="Values to check in PDFs, and comment threads still open in Word documents"><b>{toCheckTotal}</b><span>To check</span></div>
                        {reading > 0 && <div className="kpi"><b>{reading}</b><span>Reading now</span></div>}
                    </div>)}
            </header>
            <div className="docs">
            <div className="docs__main">
            {!llm && <p className="notice" role="status">No vision model is connected. Digital PDFs are read in full and scans by local OCR, but handwriting and poor scans need a model. <Link to="/app/settings">Connect a provider in Settings</Link>.</p>}
            {error && <p className="notice notice--error" role="alert">{error}</p>}
            {notes.length > 0 && <div className="notice notice--error" role="alert"><b>{notes.length === 1 ? 'One file was not uploaded' : `${notes.length} files were not uploaded`}</b><ul>{notes.map(n => <li key={n}>{n}</li>)}</ul></div>}

            <Suggestions wid={wid} refreshKey={doneCount} onSaved={() => { reload(); loadTypes(); }} onError={setError} />

            {items === null ? <p className="muted">Loading documents</p> : items.length === 0 ? (
                <p className="empty">No documents in this workspace yet. Add PDFs or Word documents with the panel beside this list: PDFs are read page by page into fields, Word documents into their text, tracked changes and comments.</p>
            ) : (
                <>
                    <div className="listbar">
                        <div className="seg" role="group" aria-label="Show">
                            {VIEWS.map(([v, label]) => <button key={v} aria-pressed={view === v} className={view === v ? 'seg__on' : ''} onClick={() => { setView(v); setShown(PAGE); }}>{label}{v !== 'all' && counts[v] > 0 ? ` ${counts[v]}` : ''}</button>)}
                        </div>
                        <input className="search" type="search" placeholder="Search by file name or type" aria-label="Search documents" value={query} onChange={e => { setQuery(e.target.value); setShown(PAGE); }} />
                        <label className="listbar__sort">Sort
                            <select value={sort} onChange={e => { setSort(e.target.value as Sort); setShown(PAGE); }}>
                                <option value="new">Newest</option><option value="check">Most to check</option><option value="name">Name</option>
                            </select>
                        </label>
                    </div>
                    {rows.length === 0 ? <p className="empty">No documents match. {view !== 'all' || query ? <button className="link" onClick={() => { setView('all'); setQuery(''); setShown(PAGE); }}>Show all</button> : null}</p> : (
                        <div className="tablewrap">
                            <table className="ledger">
                                <thead><tr><th scope="col">Document</th><th scope="col">State</th><th scope="col">Read as</th><th scope="col" className="num">Pages</th><th scope="col" className="num" title="Values to check in a PDF; comment threads still open in a Word document">To check</th><th scope="col" className="num">Errors</th><th scope="col" className="num" title="Model tokens used to read this file">Tokens</th><td /></tr></thead>
                                <tbody>{rows.slice(0, shown).map(x => (
                                    <tr key={x.id}>
                                        <th scope="row"><Link to={`/app/w/${wid}/e/${x.id}`}>{x.filename}</Link>{x.labels && x.labels.length > 0 && <small className="ledger__sub">{x.labels.join(' · ')}</small>}<small className="ledger__sub ledger__when">{new Date(x.created_at + 'Z').toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}</small></th>
                                        <td><span className={`state state--${x.status}`} title={x.status === 'failed' ? x.error ?? undefined : undefined}>{STATE_LABEL[x.status]}{x.status === 'processing' && x.progress.total ? ` ${x.progress.done} of ${x.progress.total}` : ''}</span></td>
                                        <td><ReadBy x={x} /></td>
                                        <td className="num">{x.stats?.pages ?? ''}</td>
                                        <td className="num">{x.stats ? <span className={x.stats.needs_review ? 'flagtext' : ''}>{x.stats.needs_review}</span> : ''}</td>
                                        <td className="num">{x.stats ? <span className={x.stats.errors ? 'flagtext' : ''}>{x.stats.errors}</span> : ''}</td>
                                        <td className="num"><ModelUse x={x} /></td>
                                        <td><button className="btn btn--quiet" aria-label={`Delete ${x.filename}`}
                                            onClick={async () => { if (confirm(`Delete “${x.filename}” and its extraction? This cannot be undone.`)) { await api.remove(wid, x.id); load(); reload(); } }}>Delete</button></td>
                                    </tr>))}
                                </tbody>
                            </table>
                        </div>)}
                    {rows.length > shown && <p className="listmore"><button className="btn" onClick={() => setShown(n => n + PAGE)}>Show {Math.min(PAGE, rows.length - shown)} more</button> <span className="muted">{shown} of {rows.length}</span></p>}
                </>
            )}
            </div>
            <aside className="docs__side" aria-label="Add documents">
                <div className={over ? 'intake intake--over' : 'intake'}
                    onDragOver={e => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
                    onDrop={e => { e.preventDefault(); setOver(false); upload(e.dataTransfer.files); }}>
                    <div>
                        <h2>Add documents</h2>
                        <p className="muted">Drop one file or many. Digital PDF pages are read straight from the file, so they cost no model calls, and a Word document is read from its own text, with every tracked change and comment. {hint}</p>
                    </div>
                    <button type="button" className="drop" disabled={!!busy} onClick={() => input.current?.click()}>
                        <Icon name="upload" size={30} />
                        <b>{busy || 'Drop PDFs or Word files here'}</b>
                        {!busy && <span>or choose files from your computer</span>}
                    </button>
                    <label className="intake__pick">Document type
                        <select value={choice} onChange={e => setChoice(e.target.value)}>
                            <option value="auto">Detect automatically</option>
                            {types.length > 0 && <optgroup label="Use a template">{types.map(t => <option key={t.type} value={t.type}>{t.label}{t.custom ? ' (yours)' : ''}</option>)}</optgroup>}
                            <option value="discover">Read without a template</option>
                        </select>
                    </label>
                    <label className="intake__pick">Scanned pages
                        <select value={scanReading} onChange={e => setScanReading(e.target.value)}>
                            <option value="">Workspace setting</option>
                            <option value="economy">Economy: local OCR only</option>
                            <option value="balanced">Balanced: models if doubtful</option>
                            <option value="accuracy">Accuracy: vision models</option>
                        </select>
                    </label>
                    {choice !== 'discover' && types.length > 0 && llm && (       // only a saved document type leaves anything uncovered
                        <label className="intake__rest">
                            <input type="checkbox" checked={readRest} onChange={e => setReadRest(e.target.checked)} />
                            <span>Also extract what the template doesn&rsquo;t cover <span className="muted">(notes, extra tables or boxes beside its fields; extra model calls)</span></span>
                        </label>)}
                    <label className="intake__rest">
                        <input type="checkbox" checked={readFigures && llm} disabled={!llm}
                            onChange={e => { setReadFigures(e.target.checked); try { localStorage.setItem(FIGS_KEY, e.target.checked ? '1' : '0'); } catch { /* not kept: fine */ } }} />
                        <span>Read charts and pictures with a vision model <span className="muted">{llm ? '(one model call per figure)' : '(connect a model in Settings first)'}</span></span>
                    </label>
                    <input ref={input} type="file" accept="application/pdf,.docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document" multiple hidden onChange={e => upload(e.target.files)} />
                </div>
            </aside>
            </div>
        </main>
    );
}
