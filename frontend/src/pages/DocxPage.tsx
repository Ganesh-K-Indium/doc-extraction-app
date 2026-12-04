import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { api, meta, type Cell, type DocxChange, type DocxComment, type DocxResult, type DocxSection, type Detail, type Summary } from '../api';
import { Menu } from '../components/Menu';
import { Split } from '../components/Split';
import { ChangesPanel } from '../docx/ChangesPanel';
import { CommentsPanel } from '../docx/CommentsPanel';
import { ComparePanel } from '../docx/ComparePanel';
import { DetailsPanel } from '../docx/DetailsPanel';
import { paint, scrollToBlock } from '../docx/dom';
import { Reader, type Marks } from '../docx/Reader';
import { OutlinePanel } from '../docx/OutlinePanel';
import { plural, type Edit, type View } from '../docx/model';
import { useMediaQuery } from '../lib/useMediaQuery';
import { useWorkspace } from '../workspaceContext';
import { FieldsTab } from '../review/FieldsTab';
import { PagesTab } from '../review/PagesTab';
import { JsonView } from '../review/JsonView';
import type { FigureTools } from '../review/Blocks';
import { allCells, FLAGGED, withEdit, type Filter, type QItem, type Value } from '../review/helpers';
import '../docx/docx.css';

type Tab = 'changes' | 'comments' | 'fields' | 'pages' | 'json' | 'compare' | 'details';
const TABS: [Tab, string][] = [['fields', 'Review'], ['pages', 'Pages'], ['json', 'JSON'], ['changes', 'Changes'], ['comments', 'Comments'], ['compare', 'Compare'], ['details', 'Details']];
/** The tabs a PDF has too stay in view; what is particular to a Word file (the redline, its comments, the comparison, the file's details) is folded away until asked for, and stays as the person last left it. */
const MORE: Tab[] = ['changes', 'comments', 'compare', 'details'];
const MORE_KEY = 'docx.moreTabs';              // remembered between files: open only if the person last left it open
const VIEWS: [View, string, string][] = [['markup', 'Redline', 'Every change marked: insertions underlined, deletions struck through'], ['final', 'Final', 'As it reads with every change accepted'],
    ['original', 'Original', 'As it read before any change']];
const STAGE: Record<string, string> = { reading: 'Reading the document', numbering: 'Numbering the clauses', comments: 'Reading the comments', structure: 'Finding the sections and fields', images: 'Reading the pictures', done: 'Finishing' };

/** A Word document. Left: its text with the tracked changes. Right: the same review a PDF gets (its fields, corrected and saved as a document type; its sections as
 *  pages, with their tables and pictures read by a model), plus what is particular to a redline: every change, the comment threads, a comparison with another draft.
 *  The text is read from the file's own XML, so there is nothing to read again; only its pictures are ever read by a model. */
export default function DocxPage() {
    const { wid = '', id = '' } = useParams();
    const { workspace, reload } = useWorkspace();
    const [data, setData] = useState<Detail | null>(null);
    const [doc, setDoc] = useState<DocxResult | null>(null);
    const [pagesData, setPagesData] = useState<Detail['pages'] | null>(null);
    const [error, setError] = useState('');
    const [others, setOthers] = useState<Summary[]>([]);
    const [canRead, setCanRead] = useState(false);
    const [params, setParams] = useSearchParams();
    const asked = params.get('tab');
    const st = data?.stats;
    const hasChanges = !!st?.revisions && (st.revisions.insertions + st.revisions.deletions + (st.revisions.moves ?? 0) + (st.revisions.format ?? 0)) > 0;
    const hasComments = (st?.comments?.threads ?? 0) > 0;
    const first: Tab = 'fields';                                  // every file opens on its fields, as a PDF does; the redline tabs are one click away
    const tab: Tab = (TABS.find(([t]) => t === asked)?.[0]) ?? first;
    /** Whether the folded tabs are shown: what the person chose, and until they choose, whether the tab they are on is one of them. Going to one of them opens the group and it stays open. */
    const [chosen, setChosenNow] = useState<boolean | null>(() => { try { return localStorage.getItem(MORE_KEY) === 'open' ? true : null; } catch { return null; } });
    const setChosen = useCallback((v: boolean) => { setChosenNow(v); try { localStorage.setItem(MORE_KEY, v ? 'open' : 'closed'); } catch { /* storage may be off: it just will not be remembered */ } }, []);
    const more = chosen ?? MORE.includes(tab);
    const setTab = useCallback((t: Tab) => {
        if (MORE.includes(t)) setChosen(true);
        setParams(p => { const n = new URLSearchParams(p); if (t === first) n.delete('tab'); else n.set('tab', t); return n; }, { replace: true });
    }, [setParams, setChosen, first]);
    const toggleMore = () => { if (more && MORE.includes(tab)) setTab('fields'); setChosen(!more); };
    const asView = params.get('view');
    const view: View = asView === 'final' || asView === 'original' ? asView : 'markup';
    const setView = useCallback((v: View) => setParams(p => { const n = new URLSearchParams(p); if (v === 'markup') n.delete('view'); else n.set('view', v); return n; }, { replace: true }), [setParams]);
    const [showContents, setShowContents] = useState(false);
    const [selEdit, setSelEdit] = useState<string | null>(null);
    const [selComment, setSelComment] = useState<string | null>(null);
    const [ids, setIds] = useState<number[]>([]);
    const [block, setBlock] = useState<string | null>(null);
    const [commentBlocks, setCommentBlocks] = useState<string[]>([]);
    const [activeDoc, setActiveDoc] = useState<number | null>(null);
    const [filter, setFilter] = useState<Filter>('all');
    const [query, setQuery] = useState('');
    const [sel, setSel] = useState<QItem | null>(null);
    const [saved, setSaved] = useState<Record<number, string>>({});
    const [figBusy, setFigBusy] = useState<string | null>(null);
    const narrow = useMediaQuery('(max-width: 900px)');
    const [pane, setPane] = useState<'review' | 'doc'>('review');
    const scroller = useRef<HTMLDivElement>(null);
    const [structure, setStructure] = useState<unknown>(null);
    const pictures = useRef(new Map<string, Promise<string>>());

    useEffect(() => { api.list(wid).then(setOthers).catch(() => setOthers([])); }, [wid, id]);
    useEffect(() => { meta.health().then(h => setCanRead(h.llm)).catch(() => setCanRead(false)); }, []);
    const load = useCallback(() => api.get(wid, id).then(setData).catch(e => setError(e.message)), [wid, id]);
    useEffect(() => { load(); }, [load]);
    useEffect(() => {
        if (!data || data.status === 'done' || data.status === 'failed') return;
        const t = setInterval(load, 1000);
        return () => clearInterval(t);
    }, [data, load]);
    const done = data?.status === 'done';
    useEffect(() => { if (done && !doc) api.docx.document(wid, id).then(setDoc).catch(e => setError(e.message)); }, [done, doc, wid, id]);
    useEffect(() => { if (done && tab === 'json' && !structure) api.docx.structure(wid, id).then(setStructure).catch(e => setError(e.message)); }, [done, tab, structure, wid, id]);
    useEffect(() => { if (done && (tab === 'pages' || tab === 'json') && !pagesData) api.docx.pages(wid, id).then(setPagesData).catch(e => setError(e.message)); }, [done, tab, pagesData, wid, id]);
    /** Everything that depends on a reading or a correction is fetched again. */
    const refresh = useCallback(async () => {
        const [d, p, x, st] = await Promise.all([api.docx.document(wid, id), api.docx.pages(wid, id), api.get(wid, id), api.docx.structure(wid, id)]);
        setDoc(d); setPagesData(p); setData(x); setStructure(st); reload();
    }, [wid, id, reload]);

    const changes: DocxChange[] = useMemo(() => doc?.changes ?? [], [doc]);
    // a picture used in several places is fetched once and shown wherever it is used; the address lives as long as the page
    const loadImage = useCallback((index: number) => {
        const sha = doc?.images[index]?.sha256 ?? String(index);
        let got = pictures.current.get(sha);
        if (!got) { got = api.docx.image(wid, id, index); pictures.current.set(sha, got); }
        return got;
    }, [doc, wid, id]);
    const isIcon = useCallback((index: number) => !!doc?.images[index]?.small, [doc]);
    const marks: Marks = useMemo(() => ({ changes, view, showContents, onComment: cid => { setTab('comments'); setSelComment(cid); }, loadImage, isIcon }), [changes, view, showContents, setTab, loadImage, isIcon]);

    // the selection is painted onto the page after it is drawn, and again when the page is drawn anew (another version, the contents shown)
    useEffect(() => { paint(scroller.current, ids, block, commentBlocks); }, [ids, block, commentBlocks, view, showContents, doc, pane]);

    const show = useCallback((b: string | null | undefined) => {
        if (narrow) setPane('doc');
        window.setTimeout(() => scrollToBlock(scroller.current, b), narrow ? 60 : 0);
    }, [narrow, setPane]);
    const clear = () => { setSelEdit(null); setSelComment(null); setIds([]); setCommentBlocks([]); };
    const selectEdit = useCallback((e: Edit) => {
        setSelEdit(e.key); setSelComment(null); setCommentBlocks([]);
        setIds([...e.ids, ...e.ids.flatMap(i => changes[i]?.pair ?? [])]); setBlock(e.block); show(e.block);
    }, [changes, show]);
    const selectComment = useCallback((c: DocxComment) => {
        setSelComment(c.id); setSelEdit(null); setIds([]); setBlock(null);
        setCommentBlocks([...new Set([c.block, c.end_block].filter((b): b is string => !!b))]); show(c.block);
    }, [show]);
    const jumpSection = useCallback((s: DocxSection) => { clear(); setBlock(s.block); show(s.block); }, [show]);
    const jumpBlock = useCallback((b: string | null) => { clear(); setBlock(b); show(b); }, [show]);
    /** The block a "page" starts at: page 1 is what comes before the first heading, then one page per heading. */
    const pageBlock = useCallback((page: number) => (page <= 1 ? doc?.blocks[0]?.id ?? null : doc?.sections[page - 2]?.block ?? null), [doc]);

    // ---- the fields: reviewed, corrected and saved as a document type exactly as a PDF's are
    const forms = useMemo(() => data?.fields?.forms ?? [], [data]);
    const toCheck = useMemo(() => {
        const m = new Map<number, number>();
        for (const f of forms) { const n = allCells(f).filter(({ cell }) => FLAGGED.has(cell.status)).length; if (n) m.set(f.doc_index, n); }
        return m;
    }, [forms]);
    const activeIdx = activeDoc ?? (forms.find(f => toCheck.has(f.doc_index)) ?? forms.find(f => !f.remainder) ?? forms[0])?.doc_index;
    const active = forms.find(f => f.doc_index === activeIdx);
    const selectField = useCallback((q: QItem, cell?: Cell) => { setSel(q); setActiveDoc(q.doc); if (cell) jumpBlock(cell.block ?? pageBlock(cell.page)); }, [jumpBlock, pageBlock]);
    const save = useCallback(async (docIndex: number, key: string, value: Value) => {
        setData(d => (d?.fields ? { ...d, fields: { ...d.fields, forms: d.fields.forms.map(f => (f.doc_index === docIndex ? withEdit(f, key, value) : f)) } } : d));
        try {
            const r = await api.correct(wid, id, docIndex, key, value);
            setData(d => (d?.stats ? { ...d, stats: { ...d.stats, needs_review: r.needs_review } } : d));
            reload();
        } catch (e) { setError((e as Error).message); load(); }
    }, [wid, id, load, reload]);
    const promote = async (f: { doc_index: number; label?: string }) => {
        const title = window.prompt('Name this document type', f.label || '');
        if (!title) return;
        try { const r = await api.promote(wid, id, f.doc_index, title.trim()); reload(); setSaved(x => ({ ...x, [f.doc_index]: r.title })); }
        catch (e) { setError((e as Error).message); }
    };

    // ---- the pictures: read by a model on request, corrected by hand
    const guarded = async (key: string, run: () => Promise<unknown>) => {
        setFigBusy(key); setError('');
        try { await run(); await refresh(); } catch (e) { setError((e as Error).message); } finally { setFigBusy(null); }
    };
    const figures: FigureTools = {
        wid, id, canRead, busy: figBusy, loadImage: useCallback((i: number) => api.docx.image(wid, id, i), [wid, id]),
        onRead: (page, index, force) => guarded(`${page}:${index}`, () => api.docx.readImages(wid, id, { index, force })),
        onEdit: (_page, index, field, value) => guarded('edit', () => api.docx.editImage(wid, id, { index, field, value })),
        onRemove: (_page, index, field) => guarded('edit', () => api.docx.editImage(wid, id, { index, field, remove: true })),
    };

    if (error && !data) return <main className="list"><p className="notice notice--error" role="alert">{error}</p><Link to={`/app/w/${wid}`}>Back to documents</Link></main>;
    if (!data) return <main className="list"><p className="muted">Loading document</p></main>;

    const o = data.docx;
    const s = data.stats;
    const r = s?.revisions, c = s?.comments;
    const download = (kind: 'pages' | 'fields' | 'structure') => api.download(wid, id, kind, data.filename).catch(e => setError((e as Error).message));
    const save2 = (path: string, suffix: string) => api.docx.save(wid, id, path, data.filename, suffix).catch(e => setError((e as Error).message));
    const unread = (doc?.images ?? []).filter(i => i.readable && !i.small && !i.reading).length;

    const header = (
        <header className="rv-head">
            <nav className="rv-head__nav" aria-label="Back">
                <Link to={`/app/w/${wid}`} className="rv-head__back">← Back to documents</Link>
                <Link to="/app" className="rv-head__crumb">Workspaces</Link><span aria-hidden="true">/</span>
                <Link to={`/app/w/${wid}`} className="rv-head__crumb">{workspace.name}</Link>
            </nav>
            <div className="rv-head__title">
                <h1 title={data.filename}>{data.filename}</h1>
                {done && (
                    <div className="rv-head__actions">
                        <Menu label="Export ▾">
                            <button onClick={() => download('fields')}>fields.json<small>Fields, tables, changes, comments and pictures as rows of values</small></button>
                            <button onClick={() => download('structure')}>structure.json<small>Headings, text, lists, tables and pictures in reading order, with the redline on each</small></button>
                            <button onClick={() => download('pages')}>pages.json<small>The document by section (a Word file has no fixed pages)</small></button>
                            <button onClick={() => save2('document.json', 'document.json')}>document.json<small>Everything: every stretch of text with its change, and the change log</small></button>
                            <button onClick={() => save2('changes.csv', 'changes.csv')}>changes.csv<small>Every tracked change, for a spreadsheet</small></button>
                            <button onClick={() => save2('comments.csv', 'comments.csv')}>comments.csv<small>Every comment, with the words it is on</small></button>
                            <button onClick={() => save2('text.txt?view=markup', 'redline.txt')}>Redline text<small>{'{+inserted+} and [-deleted-], readable anywhere'}</small></button>
                            <button onClick={() => save2('text.txt?view=final', 'final.txt')}>Final text<small>Every change accepted</small></button>
                            <button onClick={() => save2('text.txt?view=original', 'original.txt')}>Original text<small>Every change rejected</small></button>
                            <button onClick={() => save2('source', 'docx')}>The Word file<small>As it was uploaded</small></button>
                        </Menu>
                    </div>)}
            </div>
            {done && r && c && s && (
                <div className="rv-head__sum" role="status">
                    <span className="rv-stat" title="Tracked insertions and deletions, as Word counts them (the Changes tab joins a deletion and the insertion that replaces it)"><b>{r.insertions.toLocaleString()}</b> insertions</span>
                    <span className="rv-stat"><b>{r.deletions.toLocaleString()}</b> deletions</span>
                    <span className="rv-stat"><b>{c.threads}</b> {c.threads === 1 ? 'comment thread' : 'comment threads'}</span>
                    <button className={c.open ? 'rv-stat rv-stat--flag' : 'rv-stat'} onClick={() => setTab('comments')} disabled={!c.open}><b>{c.open}</b> open</button>
                    {(s.form_fields ?? 0) > 0 && <button className="rv-stat" onClick={() => setTab('fields')}><b>{s.form_fields}</b> form fields{s.unfilled_fields ? ` · ${s.unfilled_fields} blank` : ''}</button>}
                    {(s.errors ?? 0) > 0 && <button className="rv-stat rv-stat--flag" onClick={() => setTab('details')}><b>{s.errors}</b> {s.errors === 1 ? 'error' : 'errors'}</button>}
                    <button className={s.audit_ok ? 'rv-stat rv-stat--ok' : 'rv-stat rv-stat--flag'} onClick={() => setTab('details')} title="Every character and every tracked change in the file was accounted for">
                        {s.audit_ok ? <b>Read completely</b> : <b>Reading incomplete</b>}</button>
                </div>)}
            {done && s && <p className="rv-head__read">Word document · {plural(s.sections ?? 0, 'section')} · {plural(s.tables ?? 0, 'table')}{s.images ? ` · ${plural(s.images, 'picture')}` : ''} · {(s.words_final ?? 0).toLocaleString()} words · read from the file’s own text, no OCR and no model</p>}
        </header>
    );

    const body = !done
        ? (data.status === 'failed'
            ? <div className="dx-pad"><p className="notice notice--error" role="alert">{data.error}</p><p><Link to={`/app/w/${wid}`}>Back to documents</Link></p></div>
            : <div className="dx-pad" role="status" aria-live="polite"><p><b>{STAGE[data.stage ?? ''] ?? (data.status === 'queued' ? 'Waiting to start' : 'Starting')}</b></p>
                <progress max={data.progress.total || 1} value={data.progress.done} /><p className="muted">A Word file is read from its own text, so this takes a moment.</p></div>)
        : !doc || !o ? <p className="muted dx-pad">Loading the document</p>
            : (
                <>
                    <div className="tabs dx-tabs" role="tablist">
                        {TABS.filter(([t]) => !MORE.includes(t) || (more && (t === 'details' || t === 'compare' ? true : t === 'changes' ? hasChanges : hasComments))).map(([t, label]) =>
                            <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? 'tab tab--on' : 'tab'} onClick={() => setTab(t)}>
                                {label}{t === 'comments' && c?.open ? ` ${c.open}` : t === 'fields' && (s?.form_fields ?? 0) > 0 ? ` ${s?.form_fields}` : ''}</button>)}
                        <button type="button" className="tab tab--more" aria-expanded={more} onClick={toggleMore}>
                            {more ? 'Fewer ▴' : `${hasChanges || hasComments ? 'Changes, comments & details' : 'Compare & details'} ▾`}</button>
                    </div>
                    <div className="panel__body dx-body">
                        {tab === 'changes' && <ChangesPanel changes={doc.changes} sections={doc.sections} selected={selEdit} onSelect={selectEdit} />}
                        {tab === 'comments' && <CommentsPanel comments={doc.comments} sections={doc.sections} selected={selComment} onSelect={selectComment} />}
                        {tab === 'fields' && (
                            <FieldsTab forms={forms} active={active} toCheck={toCheck} filter={filter} onFilter={setFilter} query={query} onQuery={setQuery} sel={sel} restDone={() => true}
                                readingDoc={null} restNote={undefined} savedAs={active ? saved[active.doc_index] : undefined}
                                onOpenDoc={f => { setActiveDoc(f.doc_index); setSel(null); }} onSelect={selectField} onSave={save} onJump={page => jumpBlock(pageBlock(page))}
                                onPromote={promote} onReadRest={() => undefined} />)}
                        {tab === 'pages' && (pagesData
                            ? <PagesTab pages={pagesData} busy={false} onOpen={n => jumpBlock(pageBlock(n))} onJump={(page, _bbox, at) => jumpBlock(at ?? pageBlock(page))} onReread={() => undefined} figures={figures}
                                onReadAllFigures={unread ? () => guarded('all', () => api.docx.readImages(wid, id, { all: true })) : undefined} />
                            : <p className="muted dx-pad">Loading the sections</p>)}
                        {tab === 'json' && (pagesData && structure
                            ? <JsonView fields={data.fields} pages={pagesData} structure={structure} onDownload={kind => download(kind)} />
                            : <p className="muted dx-pad">Loading the files</p>)}
                        {tab === 'compare' && <ComparePanel wid={wid} id={id} filename={data.filename} others={others} onJump={jumpBlock} />}
                        {tab === 'details' && (
                            <>
                                <DetailsPanel o={o} onJump={jumpBlock} />
                                <section className="dx-details dx-outline-section"><h2>Headings <span className="muted">{doc.sections.length}</span></h2><OutlinePanel sections={doc.sections} onJump={jumpSection} /></section>
                            </>)}
                    </div>
                </>);

    const left = (
        <div className="rl-pane">
            <div className="rl-bar">
                <div className="seg" role="group" aria-label="Version of the document">
                    {VIEWS.map(([v, label, why]) => <button key={v} className={view === v ? 'seg__on' : ''} aria-pressed={view === v} title={why} onClick={() => setView(v)}>{label}</button>)}
                </div>
                <label className="dx-check dx-check--bar"><input type="checkbox" checked={showContents} onChange={e => setShowContents(e.target.checked)} /><span>Table of contents</span></label>
                {view === 'markup' && <span className="rl-legend" aria-label="Key"><ins className="dx-ins">inserted</ins><del className="dx-del">deleted</del><ins className="dx-ins dx-move">moved</ins><span className="dx-fmt">formatted</span></span>}
            </div>
            <div className="rl" ref={scroller}>
                {doc ? <Reader blocks={doc.blocks} marks={marks} /> : <p className="dx-pad rl-wait">{done ? 'Loading the document' : 'Reading the document'}</p>}
            </div>
        </div>
    );

    return (
        <>
            <Split className="review" view={narrow ? (pane === 'doc' ? 'left' : 'right') : undefined} left={left} right={<div className="panel">{header}{error && <p className="notice notice--error" role="alert">{error}</p>}{body}</div>} />
            {narrow && done && (
                <nav className="viewbar" aria-label="Switch between the review and the document">
                    <button type="button" className={pane === 'review' ? 'viewbar__btn viewbar__btn--on' : 'viewbar__btn'} aria-pressed={pane === 'review'} onClick={() => setPane('review')}>Review</button>
                    <button type="button" className={pane === 'doc' ? 'viewbar__btn viewbar__btn--on' : 'viewbar__btn'} aria-pressed={pane === 'doc'} onClick={() => setPane('doc')}>Document</button>
                </nav>)}
        </>
    );
}
