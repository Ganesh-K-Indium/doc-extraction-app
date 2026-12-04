const configured = import.meta.env.VITE_API_BASE_URL;
/** Where the API is. Unset: the dev backend. Set but empty: the page and the API share one address (the Docker setup serves both and
 *  forwards /api to the backend), so requests are relative. */
export const API_BASE: string = (configured === undefined ? 'http://localhost:8000' : configured).replace(/\/+$/, '');
const KEY = import.meta.env.VITE_API_KEY || '';
const ROOT = `${API_BASE}`;

export const authHeaders = (): Record<string, string> => (KEY ? { 'X-API-Key': KEY } : {});

export type BBox = [number, number, number, number]; // PDF points, top-left origin
export type Status = 'agreed' | 'review' | 'single' | 'empty' | 'corrected' | 'undetermined';

export interface Summary {
    /** "pdf" (pages, OCR, fields) or "docx" (a Word document read from its own text, with its changes and comments). Absent on older results: a PDF. */
    kind?: 'pdf' | 'docx';
    id: string; filename: string; status: 'queued' | 'processing' | 'done' | 'failed'; stage: string | null;
    progress: { done: number; total: number }; error: string | null; created_at: string; template_choice?: string; read_rest?: boolean;
    stats: Stats | null;
    /** What the file turned out to be (discovered title or classified type), first few documents. */
    labels?: string[];
    /** The reading plan this file was read under. Absent on older results. */
    reading?: ReadingPlan | null;
}
export interface ReadingPlan {
    strategy: string; mode: 'local' | 'escalate' | 'vision'; local_engine: string | null; models: string[];
    escalate_below: number; token_cap: number; uses_models: boolean; notes: string[]; fingerprint: string;
}
/** How one page was read: which engine, how sure it was, and why it was sent on to the vision models (if it was). */
export interface PageReading {
    engine?: string | null; confidence?: number | null; agreement?: number | null; local_confidence?: number | null;
    escalated?: boolean; reasons?: string[]; models?: string[]; cost_capped?: boolean;
    /** "regions" when only the doubtful parts of the page were re-read by a vision model. */
    scope?: 'page' | 'regions'; regions?: number; region_lines?: number;
}
export interface Stats {
    pages: number; forms: number; needs_review: number; errors: number;
    /** How it was read: digital pages by code, scans by vision models, pages with handwriting. Absent on older results. */
    digital_pages?: number; scanned_pages?: number; handwritten_pages?: number; unverified_tables?: number;
    local_ocr_pages?: number; vision_pages?: number; escalated_pages?: number; region_pages?: number;
    /** Figures (charts, diagrams, drawings, pictures) found by code, and how many a model has read since. */
    figures?: number; figures_read?: number;
    usage?: { calls: number; tokens: number; by_stage: Record<string, number> };
    /** Word documents only. */
    revisions?: DocxRevisionStats; comments?: DocxCommentStats; paragraphs?: number; tables?: number; sections?: number; words_final?: number; words_original?: number;
    authors?: number; placeholders?: number; variant_tags?: number; audit_ok?: boolean;
    /** Word documents: form fields found, how many are still blank, pictures listed. */
    form_fields?: number; unfilled_fields?: number; images?: number; images_read?: number;
}
export interface DocxRevisionStats { in_contents: number; insertions: number; deletions: number; moves: number; format: number; paragraph_marks: number; rows: number; cells: number; other: number; total: number }
export interface DocxCommentStats { total: number; threads: number; open: number; resolved: number }
export interface Line { text: string; status: 'agreed' | 'review'; alternatives: string[]; reason: string | null }
export interface Page {
    page: number; size?: { width: number; height: number } | null; structure?: { layout: boolean; blocks: Block[]; entities: Entity[]; page_number?: string; running?: Running[] }; source: string; verified: boolean; scanned: boolean; handwritten?: boolean; has_text_layer?: boolean; error?: string; text: string; lines: Line[];
    route?: Route; reading?: PageReading; page_meta: Record<string, string | number>; classification: { type: string; label: string; confidence: number };
    /** Word documents: a "page" is a section; what was inserted, deleted and commented in it. */
    section?: number | null; title?: string; redline?: { inserted_chars: number; deleted_chars: number; changes: number[]; comments: string[] };
}
/** One piece of a page, in reading order. `bbox` is a fraction of the page (x0, y0, x1, y1); absent when the page had no layout. */
export type Block =
    | { type: 'heading'; level: number; text: string; bbox?: BBox; at?: string }
    | { type: 'paragraph'; text: string; bbox?: BBox; at?: string }
    | { type: 'key_value'; items: { label: string; value: string | null; bbox?: BBox }[]; bbox?: BBox }
    | { type: 'table'; columns: string[]; header: boolean; rows: string[][]; bbox?: BBox; method?: string; at?: string }
    | { type: 'list'; ordered: boolean; items: string[]; bbox?: BBox; at?: string; items_at?: string[] }
    | { type: 'checkboxes'; items: { label: string; checked: boolean; group?: string | null }[]; bbox?: BBox }
    | { type: 'figure'; index: number; source?: string | null; caption: string | null; labels: string[]; kind: string | null; reading: FigureReading | null; decorative?: boolean; bbox?: BBox; at?: string };
/** What a model read off a figure. A chart value with `estimated` was worked out from the picture; one without was printed on it. */
export interface FigureReading {
    kind: string; title: string | null; summary: string | null; model?: string; limits: string | null; text: string[];
    chart: { type: string; x_axis: { label: string | null; unit: string | null; manually_corrected?: boolean }; y_axis: { label: string | null; unit: string | null; manually_corrected?: boolean };
        series: { name: string | null; manually_corrected?: boolean; points: { x: string | null; y: string | null; value?: number | null; estimated: boolean; manually_corrected?: boolean }[] }[] } | null;
    components: { name: string | null; role: string | null; manually_corrected?: boolean }[] | null;
    connections: { from: string | null; to: string | null; label: string | null; manually_corrected?: boolean }[] | null;
    values_total?: number; values_confirmed?: number;
    /** Set when a person typed over the summary or title. */
    manually_corrected?: boolean;
}

/** A line the document repeats on its pages (a banner, a footer): kept once per page, out of the blocks. */
export interface Running { text: string; where: 'top' | 'bottom' }
export interface Entity { type: string; value: string; block: number }
export interface StructurePage { page: number; source: string | null; layout: boolean; blocks: Block[]; entities: Entity[]; page_number?: string; running?: Running[] }
export interface StructureDoc { doc_index: number; type: string; label: string; pages: StructurePage[] }
export interface Structure { documents: StructureDoc[] }
export interface Route { reasons: string[]; reader?: string; extractor?: string }
export interface Doc { doc_index: number; type: string; label: string; pages: number[]; route?: Route }
export interface Cell {
    value: string | string[] | boolean | null; status: Status; alternatives: string[]; reason?: string;
    method?: string | null; bbox: BBox | null; page: number; corrected?: boolean; label?: string; section?: string | null;
    /** Set when a third reading settled a disagreement between the two readers. */
    settled_by?: string;
    type?: string; options?: string[];
    /** Word documents: the paragraph or table the value came from, and what kind of control or text it was read from. */
    block?: string | null; control?: { kind: string; name: string | null; locked: boolean; source: string; placeholder?: string };
}
export interface Form {
    doc_index: number; doc_type: string; template_id: string; pages: number[]; readers: string[];
    fields: Record<string, Cell>; tables: Record<string, Record<string, Cell>[]>; values: Record<string, unknown>;
    discovered?: boolean; label?: string; table_columns?: Record<string, string[]>;
    remainder?: boolean; remainder_of?: number;
}
export interface Finding { rule: string; severity: 'error' | 'warn' | 'info'; detail: string; field?: string; doc_index?: number }
// ---- Word documents ---------------------------------------------------------------------------------------------------------------
export type RevKind = 'ins' | 'del' | 'move_from' | 'move_to' | 'fmt' | 'para_fmt' | 'para_ins' | 'para_del' | 'row_ins' | 'row_del' | 'cell_ins' | 'cell_del' | 'cell_merge'
    | 'table_fmt' | 'row_fmt' | 'cell_fmt' | 'other';
/** One tracked change, as Word's reviewing pane lists it. `date` is UTC when `date_is_utc`; otherwise it is the time Word wrote down, unconverted. */
export interface DocxChange {
    id: number; kind: RevKind; author: string; date: string | null; date_is_utc: boolean; rev: string | null; text: string; block: string | null; part: string;
    section: number | null; in_contents: boolean; move?: string | null; pair?: number[]; in_ins?: number;
    /** The change this one carries on, when it begins exactly where that one ends: one edit that Word wrote in pieces. */
    joins?: number;
}
/** A stretch of a paragraph: `same` in both versions, `ins` in the final only, `del` in the original only, `insdel` in neither. */
export interface DocxSegment { t: string; k: 'same' | 'ins' | 'del' | 'insdel'; c?: number; f?: number; h?: 1 }
export interface DocxPara {
    id: string; type: 'p'; style: string | null; style_name?: string | null; level?: number; level_original?: number; label?: string | null; label_original?: string | null;
    segments: DocxSegment[]; mark: null | 'ins' | 'del' | 'insdel'; toc: boolean; changes: number[]; comments: string[];
    images: { name: string | null; alt: string | null; file: string | null; index?: number }[]; textboxes: DocxBlock[][]; section: number | null; text?: string; original_text?: string;
}
export interface DocxCell { col: number; colspan: number; rowspan: number; vmerge: null | 'restart' | 'continue'; status: null | 'ins' | 'del' | 'insdel'; changes: number[]; blocks: DocxBlock[] }
export interface DocxRow { status: null | 'ins' | 'del' | 'insdel'; changes: number[]; cells: DocxCell[]; header: boolean }
export interface DocxTable { id: string; type: 'table'; rows: DocxRow[]; changes: number[]; grid?: number; section: number | null }
export type DocxBlock = DocxPara | DocxTable;
export interface DocxComment {
    id: string; author: string; initials: string | null; date: string | null; date_is_utc: boolean; text: string; parent: string | null; thread: string; replies: string[]; done: boolean;
    block: string | null; end_block: string | null; point: boolean; section: number | null; anchor: { text: string; truncated: boolean; on_deleted_text: boolean };
}
export interface DocxSection {
    id: number; level: number; title: string; title_original: string | null; label: string | null; block: string; status: null | 'deleted' | 'inserted' | 'modified'; path: string[];
    counts: { ins: number; del: number; move: number; fmt: number; other: number; comments: number; open_comments: number };
}
export interface DocxPerson { name: string; changes: Record<string, number>; comments: number; first: string | null; last: string | null }
export interface DocxAudit {
    ok: boolean; chars_in_xml: number; chars_emitted: number; chars_dropped: Record<string, number>; chars_in_fallback_copies: number; chars_unaccounted: number;
    change_elements: number; change_elements_missing: number; change_log_entries: number; comments_in_file: number; comment_anchors_in_text: number; comments_without_a_place: number; symbols_unmapped: number;
}
/** What the Word document screen needs to open; the body, change log and comments come from document.json. */
export interface DocxOverview {
    document: { title: string | null; subject: string | null; creator: string | null; last_modified_by: string | null; created: string | null; modified: string | null; revision: string | null; application: string | null; pages: number | null; words: number | null };
    stats: Stats; audit: DocxAudit; validation: Finding[]; people: DocxPerson[]; sections: DocxSection[];
    tables: { id: string; rows: number; columns: number; header: string[]; changed_rows: number; inserted_rows: number; deleted_rows: number }[];
    variant_tags: { tag: string; count: number; block: string }[]; placeholders: { text: string; count: number; block: string }[];
    entities: { type: string; value: string; count: number; block: string }[]; headers: { kind: string; text: string }[]; notes: { kind: string; id: string; text: string }[];
}
/** A picture in a Word document. `small` pictures (icons) are left out of "read all"; `uses` is how many places show the same picture. */
export interface DocxImage {
    index: number; block: string; section: number | null; name: string | null; alt: string | null; file: string; part: string; sha256: string; bytes: number;
    width: number | null; height: number | null; format: string; readable: boolean; small: boolean; uses: number; reading: FigureReading | null;
}
export interface DocxResult extends DocxOverview {
    filename: string; blocks: DocxBlock[]; changes: DocxChange[]; comments: DocxComment[]; images: DocxImage[];
}
export type CompareStatus = 'added' | 'removed' | 'modified' | 'moved_in' | 'moved_out';
export interface CompareSide { kind: 'p' | 'row'; id: string; text: string; label: string | null; section: number | null; path: string[]; table?: string; cells?: string[] }
export interface CompareChange {
    n: number; status: CompareStatus; a: CompareSide | null; b: CompareSide | null; path: string[]; section: number | null;
    words?: { k: 'same' | 'ins' | 'del'; t: string }[]; values?: { removed: { type: string; value: string }[]; added: { type: string; value: string }[] };
    cells?: { a: string; b: string; changed: boolean; words: { k: 'same' | 'ins' | 'del'; t: string }[] | null }[]; label?: { a: string | null; b: string | null };
    moved_to?: number; moved_from?: number;
}
export interface CompareResult {
    a: { id: string; filename: string }; b: { id: string; filename: string }; a_view: string; b_view: string; unchanged: number; total: number; value_changes: number;
    counts: Record<CompareStatus, number>; sections: { title: string; added: number; removed: number; modified: number; moved: number }[]; changes: CompareChange[];
}

export interface Detail extends Summary {
    /** Word documents: the overview. A PDF has pages, fields and structure instead. */
    docx?: DocxOverview;
    pages?: { documents: Doc[]; pages: Page[] };
    structure?: Structure;
    fields?: { forms: Form[]; validation: Finding[]; rest_checked?: number[]; other_documents: { doc_index: number; doc_type: string; pages: number[]; canonical: Record<string, string> }[] };
}

export interface RegistryType { type: string; label: string; extractor: 'template_form' | 'kv' | 'skip'; template: string | null; fields: number; required: number; custom?: boolean }
export interface TemplateField { key: string; label: string; type: string; required?: boolean; options?: string[]; pattern?: string; page?: number; bbox?: BBox }
export interface TemplateSection { id: string; header: string | null; fields: TemplateField[] }
export interface TemplateTable { key: string; header: string | null; required?: boolean; columns: { key: string; label: string; required?: boolean; pattern?: string }[] }
export type LinkKind = 'name' | 'date' | 'text' | 'set' | 'mentioned';
export interface TemplateLink { kind: LinkKind; label?: string; fields?: string[]; table?: string; column?: string; pattern?: string }
export interface TemplateRule { type: 'date_order'; start: string; end: string; label?: string }
export interface TemplateDoc {
    doc_type: string; title: string; single_page: boolean; template_id?: string;
    sections: TemplateSection[]; tables: TemplateTable[];
    canonical?: Record<string, TemplateLink>; rules?: TemplateRule[];
    [k: string]: unknown;
}
export type DraftTemplate = TemplateDoc;
export interface Suggestion {
    title: string | null; count: number; fields: string[]; tables: string[];
    examples: { extraction_id: string; doc_index: number; filename: string }[];
}
export interface Registry { types: RegistryType[]; readers: { id: string; label: string; summary: string }[] }

export interface Workspace {
    id: string; name: string; description: string; created_at: string; last_activity: string;
    documents: number; processing: number; to_check: number; errors: number; custom_types: number;
}

async function send<T>(url: string, init: RequestInit = {}): Promise<T> {
    const res = await fetch(url, { ...init, headers: { ...authHeaders(), ...(init.headers || {}) } });
    if (!res.ok) {
        let detail = `Request failed (${res.status})`;
        try { const b = await res.json(); if (typeof b.detail === 'string') detail = b.detail; } catch { /* not JSON */ }
        throw new Error(detail);
    }
    return res.status === 204 ? (undefined as T) : res.json();
}
const json = (method: string, body: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const ws = (wid: string) => `${ROOT}/api/workspaces/${encodeURIComponent(wid)}`;

export const workspaces = {
    list: () => send<Workspace[]>(`${ROOT}/api/workspaces`),
    get: (wid: string) => send<Workspace>(ws(wid)),
    create: (name: string, description?: string) => send<Workspace>(`${ROOT}/api/workspaces`, json('POST', { name, description })),
    rename: (wid: string, name: string, description?: string) => send<Workspace>(ws(wid), json('PATCH', { name, description })),
    remove: (wid: string) => send<void>(ws(wid), { method: 'DELETE' }),
};

export interface Health { ok: boolean; llm: boolean; tesseract: boolean; local_only?: boolean; local_engines?: string[]; providers?: string[] }

export const meta = {
    registry: (wid: string) => send<Registry>(`${ws(wid)}/registry`),
    health: async (): Promise<Health> => {
        const res = await fetch(`${ROOT}/health`);
        if (!res.ok) throw new Error('offline');
        return res.json();
    },
};

export interface ModelStatus { state: 'bundled' | 'downloaded' | 'missing' | 'none'; files?: number; bytes?: number; approx_mb?: number; path?: string }
export interface Prepare { state: 'running' | 'done' | 'failed'; error: string }
export interface LocalEngine {
    id: string; label: string; summary: string; ready: boolean; status: 'ready' | 'not_installed'; hint: string; cross_checked: boolean;
    models: ModelStatus; prepare: Prepare | null;
}
export interface Provider { id: string; label: string; cloud: boolean; ready: boolean; status: 'ready' | 'needs_setup' | 'blocked'; hint: string; models: string[] }
export interface Strategy { id: string; label: string; mode: string; summary: string }
export interface EnginesOverview {
    local_only: boolean; llm_enabled: boolean; locked: boolean; models_dir: string; local_engines: LocalEngine[]; providers: Provider[]; strategies: Strategy[];
    defaults: { models: string[]; escalate_below: number; plan: ReadingPlan; engines?: Record<string, string | null> };
}
export interface ReadingSettings { strategy?: string; mode?: string; local_engine?: string; models?: string[]; escalate_below?: number; token_cap?: number }
export interface ReadingView { settings: ReadingSettings; plan: ReadingPlan; strategy_default: string }
export interface EngineTest { ok: boolean; error?: string; seconds?: number; text?: string; confidence?: number | null; score?: number; tokens?: number }

export const engines = {
    overview: () => send<EnginesOverview>(`${ROOT}/api/engines`),
    /** Download an installed engine's models into the app's models folder, in the background. */
    prepare: (id: string) => send<Prepare>(`${ROOT}/api/engines/${encodeURIComponent(id)}/prepare`, { method: 'POST' }),
    test: (kind: 'local' | 'model', id: string) => send<EngineTest>(`${ROOT}/api/engines/test`, json('POST', { kind, id })),
};
export interface SettingField { name: string; label: string; secret: boolean; kind: 'key' | 'url' | 'text'; help: string; set: boolean; source: 'saved' | 'environment' | null; preview: string }
export interface ProviderSettings extends Provider { fields: SettingField[] }
export interface ProvidersView { locked: boolean; encryption: 'ok' | 'unavailable'; local_only: boolean; providers: ProviderSettings[] }
export const settings = {
    providers: () => send<ProvidersView>(`${ROOT}/api/settings/providers`),
    /** A string sets a value, null removes a saved one, an empty string leaves it alone. Keys are never sent back. */
    save: (id: string, values: Record<string, string | null>) => send<ProviderSettings>(`${ROOT}/api/settings/providers/${encodeURIComponent(id)}`, json('PUT', { values })),
};

export const reading = {
    get: (wid: string) => send<ReadingView>(`${ws(wid)}/reading`),
    save: (wid: string, settings: ReadingSettings) => send<ReadingView>(`${ws(wid)}/reading`, json('PUT', settings)),
};

export const templates = {
    draft: (wid: string, file: File) => { const f = new FormData(); f.append('file', file); return send<{ template: DraftTemplate }>(`${ws(wid)}/templates/draft`, { method: 'POST', body: f }); },
    save: (wid: string, template: TemplateDoc) => send<{ doc_type: string }>(`${ws(wid)}/templates`, json('POST', { template })),
    get: (wid: string, docType: string) => send<{ template: TemplateDoc; builtin: boolean }>(`${ws(wid)}/templates/${encodeURIComponent(docType)}`),
    replace: (wid: string, template: TemplateDoc) => send<{ doc_type: string }>(`${ws(wid)}/templates/${encodeURIComponent(template.doc_type)}`, json('PUT', { template })),
    remove: (wid: string, docType: string) => send<void>(`${ws(wid)}/templates/${encodeURIComponent(docType)}`, { method: 'DELETE' }),
    /** Document shapes that keep recurring among this workspace's untemplated files. */
    suggestions: (wid: string) => send<{ suggestions: Suggestion[] }>(`${ws(wid)}/templates/suggestions`).then(r => r.suggestions),
};

export const api = {
    list: (wid: string) => send<Summary[]>(`${ws(wid)}/extractions`),
    get: (wid: string, id: string) => send<Detail>(`${ws(wid)}/extractions/${id}`),
    upload: (wid: string, file: File, template = 'auto', readRest = false, readingChoice = '', readFigures = false) => { const f = new FormData(); f.append('file', file); f.append('template', template); f.append('read_rest', String(readRest)); f.append('reading', readingChoice); f.append('read_figures', String(readFigures)); return send<{ id: string }>(`${ws(wid)}/extractions`, { method: 'POST', body: f }); },
    /** Read the file again (another strategy, or chosen pages straight to the vision models). Creates a second extraction. */
    reread: (wid: string, id: string, body: { strategy?: string; pages?: number[] }) => send<{ id: string }>(`${ws(wid)}/extractions/${id}/reread`, json('POST', body)),
    promote: (wid: string, id: string, docIndex: number, title: string) => send<{ doc_type: string; title: string; fields: number }>(`${ws(wid)}/extractions/${id}/forms/${docIndex}/promote`, json('POST', { title })),
    correct: (wid: string, id: string, doc_index: number, key: string, value: unknown) => send<{ ok: boolean; needs_review: number }>(`${ws(wid)}/extractions/${id}/fields`, json('PATCH', { doc_index, key, value })),
    remove: (wid: string, id: string) => send<void>(`${ws(wid)}/extractions/${id}`, { method: 'DELETE' }),
    /** Read figures with a vision model, on request: one figure (page and number on it) or every figure not yet read. */
    readFigures: (wid: string, id: string, body: { page?: number; index?: number; all?: boolean; force?: boolean }) =>
        send<{ read: number; failed: number; skipped: number; tokens: number; figures: { page: number; index: number; kind: string }[] }>(`${ws(wid)}/extractions/${id}/figures/read`, json('POST', body)),
    /** A figure cropped from its page, as an object URL (fetched so the API key header is sent). The caller revokes it. */
    figureImage: async (wid: string, id: string, page: number, index: number): Promise<string> => {
        const res = await fetch(`${ws(wid)}/extractions/${id}/figures/${page}/${index}.jpg`, { headers: authHeaders() });
        if (!res.ok) throw new Error(`Figure image failed (${res.status})`);
        return URL.createObjectURL(await res.blob());
    },
    /** Correct what a model read off a figure, by hand (no model call), or remove a wrong part, connection or chart point (`remove`).
     *  `field`: summary, title, limits, xaxis.label, s0.name, s0.p2.y, c3.name, l5.to ...; to remove: c3, l5 or s0.p2. */
    editFigure: (wid: string, id: string, body: { page: number; index: number; field: string; value?: string; remove?: boolean }) =>
        send<{ ok: boolean }>(`${ws(wid)}/extractions/${id}/figures`, json('PATCH', body)),
    readRest: (wid: string, id: string, docIndex: number) => send<{ added: boolean; doc_index: number | null; items: number }>(`${ws(wid)}/extractions/${id}/documents/${docIndex}/rest`, { method: 'POST' }),
    /** What the file is and where it stands, without its content (enough to choose between the PDF and the Word document screen). */
    summary: (wid: string, id: string) => send<Summary>(`${ws(wid)}/extractions/${id}/summary`),
    /** Word documents. */
    docx: {
        document: (wid: string, id: string) => send<DocxResult>(`${ws(wid)}/extractions/${id}/document.json`),
        /** The document cut into sections, one "page" each (pages.json): the same screen a PDF's pages use. */
        pages: (wid: string, id: string) => send<NonNullable<Detail['pages']>>(`${ws(wid)}/extractions/${id}/pages.json`),
        /** A picture of the document as an object URL (fetched so the API key header is sent). The caller revokes it. */
        image: async (wid: string, id: string, index: number): Promise<string> => {
            const res = await fetch(`${ws(wid)}/extractions/${id}/images/${index}`, { headers: authHeaders() });
            if (!res.ok) throw new Error(`Image failed (${res.status})`);
            return URL.createObjectURL(await res.blob());
        },
        /** Read pictures with a vision model: one (by number) or every one that is not an icon and not yet read. */
        readImages: (wid: string, id: string, body: { index?: number; all?: boolean; force?: boolean }) =>
            send<{ read: number; failed: number; skipped: number; tokens: number; images: { index: number; kind: string }[] }>(`${ws(wid)}/extractions/${id}/images/read`, json('POST', body)),
        editImage: (wid: string, id: string, body: { index: number; field: string; value?: string; remove?: boolean }) => send<{ ok: boolean }>(`${ws(wid)}/extractions/${id}/images`, json('PATCH', body)),
        structure: (wid: string, id: string) => send<unknown>(`${ws(wid)}/extractions/${id}/structure.json`),
        compare: (wid: string, id: string, other: string, aView: 'final' | 'original', bView: 'final' | 'original') =>
            send<CompareResult>(`${ws(wid)}/extractions/${id}/compare/${other}?a_view=${aView}&b_view=${bView}`),
        /** Save a download (fetch + blob so the API key header is sent). `name` is the file's own name; the download is named from it. */
        save: async (wid: string, id: string, path: string, name: string, suffix: string) => {
            const res = await fetch(`${ws(wid)}/extractions/${id}/${path}`, { headers: authHeaders() });
            if (!res.ok) throw new Error(`Download failed (${res.status})`);
            const url = URL.createObjectURL(await res.blob());
            const a = document.createElement('a');
            a.href = url; a.download = `${name.replace(/\.(docx|pdf)$/i, '')}.${suffix}`; a.click();
            URL.revokeObjectURL(url);
        },
    },
    pdfUrl: (wid: string, id: string) => `${ws(wid)}/extractions/${id}/pdf`,
    /** Download a JSON file (fetch + blob so the API key header is sent). */
    download: async (wid: string, id: string, kind: 'pages' | 'fields' | 'structure' | 'truth', name: string) => {
        const res = await fetch(`${ws(wid)}/extractions/${id}/${kind}.json`, { headers: authHeaders() });
        if (!res.ok) throw new Error(`Download failed (${res.status})`);
        const url = URL.createObjectURL(await res.blob());
        const a = document.createElement('a');
        a.href = url; a.download = `${name.replace(/\.(pdf|docx)$/i, '')}.${kind}.json`; a.click();
        URL.revokeObjectURL(url);
    },
};
