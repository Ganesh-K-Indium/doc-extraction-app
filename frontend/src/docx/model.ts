import type { DocxBlock, DocxChange, DocxPara, DocxSegment, DocxTable, RevKind } from '../api';

/** Which version of the document is shown: with every change marked, with all of them accepted, or with all of them rejected. */
export type View = 'markup' | 'final' | 'original';
type Version = 'final' | 'original';

/** Whether something marked inserted, deleted, both or not at all is in this version. Same rule as the server's (views.py). */
export const present = (status: string | null | undefined, v: Version) => !(v === 'final' ? ['del', 'insdel'] : ['ins', 'insdel']).includes(status ?? '');

export const segmentsOf = (p: DocxPara, v: Version): DocxSegment[] => p.segments.filter(s => (v === 'final' ? s.k === 'same' || s.k === 'ins' : s.k === 'same' || s.k === 'del'));
export const textOf = (p: DocxPara, v: Version) => segmentsOf(p, v).map(s => s.t).join('').replace(/\f/g, '');

/** A paragraph as one version shows it. Where a paragraph mark is missing in that version the paragraph is joined to the next, and the later one's
 *  label and level win (Word's rule). `ids` are every paragraph it is made of, so any of them can be scrolled to. */
export interface Entry { ids: string[]; segments: DocxSegment[]; label: string | null; level: number | undefined; last: DocxPara; comments: string[]; changes: number[] }

export type Item = { table: DocxTable } | { entry: Entry };

export function merge(blocks: DocxBlock[], v: Version): Item[] {
    const out: Item[] = [];
    let pending: DocxPara[] = [];
    const flush = () => {
        if (!pending.length) return;
        const last = pending[pending.length - 1];
        const label = v === 'final' ? last.label : (last.label_original !== undefined ? last.label_original : last.label);
        const level = v === 'final' ? last.level : (last.level_original ?? last.level);
        out.push({ entry: { ids: pending.map(p => p.id), segments: pending.flatMap(p => segmentsOf(p, v)), label: label || null, level, last,
                            comments: [...new Set(pending.flatMap(p => p.comments))], changes: [...new Set(pending.flatMap(p => p.changes))] } });
        pending = [];
    };
    for (const b of blocks) {
        if (b.type === 'table') { flush(); out.push({ table: b }); continue; }
        pending.push(b);
        if (present(b.mark, v)) flush();
    }
    flush();
    return out;
}

// ---- the change list ----------------------------------------------------------------------------------------------------------------

export const KIND_LABEL: Record<RevKind, string> = {
    ins: 'Inserted', del: 'Deleted', move_from: 'Moved from here', move_to: 'Moved to here', fmt: 'Formatting', para_fmt: 'Paragraph formatting', para_ins: 'Paragraph break added',
    para_del: 'Paragraph break removed', row_ins: 'Row added', row_del: 'Row deleted', cell_ins: 'Cell added', cell_del: 'Cell deleted', cell_merge: 'Cells merged',
    table_fmt: 'Table formatting', row_fmt: 'Row formatting', cell_fmt: 'Cell formatting', other: 'Other',
};

export type Group = 'edits' | 'format' | 'table' | 'breaks' | 'all';
export const GROUPS: [Group, string][] = [['edits', 'Edits'], ['format', 'Formatting'], ['table', 'Tables'], ['breaks', 'Breaks'], ['all', 'All']];
const GROUP_OF: Record<RevKind, Exclude<Group, 'all'>> = {
    ins: 'edits', del: 'edits', move_from: 'edits', move_to: 'edits', fmt: 'format', para_fmt: 'format', table_fmt: 'format', row_fmt: 'format', cell_fmt: 'format',
    row_ins: 'table', row_del: 'table', cell_ins: 'table', cell_del: 'table', cell_merge: 'table', para_ins: 'breaks', para_del: 'breaks', other: 'format',
};
export const groupOf = (k: RevKind) => GROUP_OF[k];

/** What a person sees in the list: one edit, which may be several of Word's changes (a deletion and the insertion that replaces it). */
export interface Edit {
    key: string; ids: number[]; kind: 'insert' | 'delete' | 'replace' | 'move_out' | 'move_in' | RevKind; author: string; date: string | null; dateIsUtc: boolean;
    block: string | null; section: number | null; inserted: string; deleted: string; text: string; inContents: boolean; insertedThenDeleted: boolean; group: Exclude<Group, 'all'>;
}

/** Changes in document order -> edits. A change that begins exactly where the one before it ends (the server says so, `joins`) is part of the same edit: an
 *  insertion Word wrote in three pieces is one insertion, and a deletion followed at once by an insertion is one replacement. */
export function groupEdits(changes: DocxChange[]): Edit[] {
    const out: Edit[] = [];
    for (const c of changes) {
        const textual = c.kind === 'ins' || c.kind === 'del';
        const last = out[out.length - 1];
        const carries = textual && c.joins !== undefined && last && last.ids.includes(c.joins) && last.author === c.author && c.in_ins === undefined
            && (last.kind === 'insert' || last.kind === 'delete' || last.kind === 'replace');
        if (carries) {
            last.ids.push(c.id);
            if (c.kind === 'ins') last.inserted += c.text; else last.deleted += c.text;
            last.kind = last.inserted && last.deleted ? 'replace' : last.inserted ? 'insert' : 'delete';
            last.text = last.inserted || last.deleted;
            continue;
        }
        const kind: Edit['kind'] = c.kind === 'ins' ? 'insert' : c.kind === 'del' ? 'delete' : c.kind;
        out.push({ key: `c${c.id}`, ids: [c.id], kind, author: c.author, date: c.date, dateIsUtc: c.date_is_utc, block: c.block, section: c.section, inContents: c.in_contents,
                   group: groupOf(c.kind), inserted: c.kind === 'ins' || c.kind === 'move_to' ? c.text : '', deleted: c.kind === 'del' || c.kind === 'move_from' ? c.text : '',
                   text: c.text, insertedThenDeleted: c.in_ins !== undefined });
    }
    return out;
}

export const EDIT_LABEL: Record<string, string> = { insert: 'Inserted', delete: 'Deleted', replace: 'Replaced', ...KIND_LABEL };

/** "Mar 3, 10:15 AM". A time Word recorded in UTC is shown in the reader's own zone; one it recorded without a zone is shown exactly as written. */
export function fmtDate(iso: string | null, isUtc: boolean): string {
    if (!iso) return 'No date';
    const t = new Date(iso);
    if (Number.isNaN(t.getTime())) return iso;
    return t.toLocaleString([], { month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit', ...(isUtc ? {} : { timeZone: 'UTC' }) });
}

export const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;
