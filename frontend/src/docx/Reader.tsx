import { memo, useMemo } from 'react';
import type { DocxBlock, DocxChange, DocxPara, DocxSegment, DocxTable } from '../api';
import { AuthImage } from './AuthImage';
import { fmtDate, KIND_LABEL, merge, present, type Entry, type View } from './model';

/** Everything a paragraph needs to draw itself. Kept stable while a person selects things: the selection is painted onto the page afterwards
 *  (see `paint`), so choosing a change does not redraw four thousand paragraphs. */
export interface Marks {
    changes: DocxChange[];
    view: View;
    showContents: boolean;
    onComment: (id: string) => void;
    /** A picture of the document by its number, shared between the places that show it. */
    loadImage: (index: number) => Promise<string>;
    /** Small pictures (margin icons, bullets) are drawn at text size, in the line, not as pictures of their own. */
    isIcon: (index: number) => boolean;
}

const tip = (c: DocxChange | undefined) => (c ? `${KIND_LABEL[c.kind]} by ${c.author}, ${fmtDate(c.date, c.date_is_utc)}` : undefined);

/** One stretch of a paragraph. Inserted text is underlined, deleted text struck through, moved text is blue, a formatting change dotted: shape as well as
 *  colour, so a redline reads the same without colour. */
function Segment({ s, marks }: { s: DocxSegment; marks: Marks }) {
    const c = s.c !== undefined ? marks.changes[s.c] : undefined;
    const cls = s.h ? 'rl-hidden' : '';
    const key = s.c ?? s.f;
    if (marks.view !== 'markup') return <span className={cls || undefined} data-c={key}>{s.t}</span>;
    const moved = c && (c.kind === 'move_from' || c.kind === 'move_to');
    if (s.k === 'ins') return <ins className={`rl-ins ${moved ? 'rl-move' : ''} ${cls}`} data-c={s.c} title={tip(c)}>{s.t}</ins>;
    if (s.k === 'del') return <del className={`rl-del ${moved ? 'rl-move' : ''} ${cls}`} data-c={s.c} title={tip(c)}>{s.t}</del>;
    if (s.k === 'insdel') return <del className={`rl-del rl-insdel ${cls}`} data-c={s.c} title={`Inserted, then deleted. ${tip(c) ?? ''}`}>{s.t}</del>;
    if (s.f !== undefined) return <span className={`rl-fmt ${cls}`} data-c={s.f} title={tip(marks.changes[s.f])}>{s.t}</span>;
    return <span className={cls || undefined} data-c={key}>{s.t}</span>;
}

function Label({ p, v }: { p: DocxPara; v: View }) {
    const now = p.label ?? '', was = p.label_original;
    if (v === 'markup') {
        if (!now && was) return <span className="rl-label rl-del" title="Numbered before, not now">{was}</span>;
        if (now && was !== undefined && was !== now) return <span className="rl-label" title={was ? `Was ${was}` : 'Not numbered before'}>{now}</span>;
    }
    return now ? <span className="rl-label">{now}</span> : null;
}

/** Pictures: icons go in the line, before the text they mark; real pictures stand on their own under the paragraph, as in the document. */
function Images({ p, marks, icons }: { p: DocxPara; marks: Marks; icons: boolean }) {
    return (
        <>{p.images.map((im, i) => {
            if (im.index === undefined) return icons ? null : <span key={i} className="rl-image" title={im.alt ?? undefined}>{im.alt || im.name || im.file || 'Image'}</span>;
            const index = im.index, icon = marks.isIcon(index);
            if (icon !== icons) return null;
            return <AuthImage key={i} className={icon ? 'rl-icon' : 'rl-img'} alt={im.alt || im.name || im.file || 'Picture'} load={() => marks.loadImage(index)} />;
        })}</>
    );
}

function Boxes({ p, marks }: { p: DocxPara; marks: Marks }) {
    return <>{p.textboxes.map((box, i) => <div key={i} className="rl-box"><Blocks blocks={box} marks={marks} /></div>)}</>;
}

function Badge({ comments, marks }: { comments: string[]; marks: Marks }) {
    if (!comments.length) return null;
    return (
        <button type="button" className="rl-comment" onClick={() => marks.onComment(comments[0])}
            aria-label={`${comments.length} ${comments.length === 1 ? 'comment' : 'comments'} on this paragraph`} title="Show the comments on this paragraph">{comments.length}</button>
    );
}

/** A paragraph in the markup view: every paragraph on its own, with a mark where a paragraph break was added or removed. */
const MarkupParagraph = memo(function MarkupParagraph({ p, marks }: { p: DocxPara; marks: Marks }) {
    const empty = p.segments.length === 0 && !p.images.length && !p.textboxes.length && !p.comments.length && !p.mark;
    if (empty) return <span id={`rl-${p.id}`} className="rl-anchor" />;
    const Tag = p.level ? `h${Math.min(6, p.level + 1)}` as 'h2' : 'p';
    return (
        <Tag id={`rl-${p.id}`} className={`rl-p ${p.level ? `rl-h rl-h${Math.min(p.level, 4)}` : ''} ${p.toc ? 'rl-toc' : ''}`}>
            <Label p={p} v="markup" />
            <Images p={p} marks={marks} icons />
            {p.segments.map((s, i) => <Segment key={i} s={s} marks={marks} />)}
            <Images p={p} marks={marks} icons={false} />
            {p.mark && <span className={`rl-mark ${p.mark === 'ins' ? 'rl-mark--ins' : 'rl-mark--del'}`} title={p.mark === 'ins' ? 'Paragraph break added' : 'Paragraph break removed'}>¶</span>}
            <Badge comments={p.comments} marks={marks} />
            <Boxes p={p} marks={marks} />
        </Tag>
    );
});

/** A paragraph as the final or the original version has it (joined where a break is missing in that version). */
const VersionParagraph = memo(function VersionParagraph({ e, marks }: { e: Entry; marks: Marks }) {
    const hasText = e.segments.some(s => s.t.trim()) || e.last.images.length > 0;
    const anchors = e.ids.slice(0, -1).map(id => <span key={id} id={`rl-${id}`} className="rl-anchor" />);
    if (!hasText && !e.last.textboxes.length) return <>{anchors}<span id={`rl-${e.last.id}`} className="rl-anchor" /></>;
    const Tag = e.level ? `h${Math.min(6, e.level + 1)}` as 'h2' : 'p';
    return (
        <>{anchors}
            <Tag id={`rl-${e.last.id}`} className={`rl-p ${e.level ? `rl-h rl-h${Math.min(e.level, 4)}` : ''} ${e.last.toc ? 'rl-toc' : ''}`}>
                {e.label && <span className="rl-label">{e.label}</span>}
                <Images p={e.last} marks={marks} icons />
                {e.segments.map((s, i) => <Segment key={i} s={s} marks={marks} />)}
                <Images p={e.last} marks={marks} icons={false} />
                <Badge comments={e.comments} marks={marks} />
                <Boxes p={e.last} marks={marks} />
            </Tag>
        </>
    );
});

const Table = memo(function Table({ t, marks }: { t: DocxTable; marks: Marks }) {
    const v = marks.view;
    const rows = t.rows.map((r, ri) => ({ r, ri })).filter(({ r }) => v === 'markup' || present(r.status, v));
    return (
        <div id={`rl-${t.id}`} className="rl-tablewrap">
            <table className="rl-table">
                <tbody>
                    {rows.map(({ r, ri }) => (
                        <tr key={ri} className={r.status && v === 'markup' ? `rl-row rl-row--${r.status === 'ins' ? 'ins' : 'del'}` : 'rl-row'}
                            title={r.status && v === 'markup' ? (r.status === 'ins' ? 'Row added' : 'Row deleted') : undefined}>
                            {r.cells.filter(c => c.vmerge !== 'continue' && (v === 'markup' || present(c.status, v))).map((c, ci) => (
                                <td key={ci} colSpan={c.colspan} rowSpan={c.rowspan} className={c.status && v === 'markup' ? `rl-cell--${c.status === 'ins' ? 'ins' : 'del'}` : undefined}>
                                    <Blocks blocks={c.blocks} marks={marks} />
                                </td>))}
                        </tr>))}
                </tbody>
            </table>
        </div>
    );
});

function Blocks({ blocks, marks }: { blocks: DocxBlock[]; marks: Marks }) {
    const items = useMemo(() => (marks.view === 'markup' ? null : merge(blocks, marks.view)), [blocks, marks.view]);
    const visible = (b: DocxBlock) => marks.showContents || b.type === 'table' || !b.toc;
    if (!items) return <>{blocks.filter(visible).map(b => (b.type === 'table' ? <Table key={b.id} t={b} marks={marks} /> : <MarkupParagraph key={b.id} p={b} marks={marks} />))}</>;
    return <>{items.map((it, i) => ('table' in it ? <Table key={it.table.id} t={it.table} marks={marks} /> : (marks.showContents || !it.entry.last.toc) ? <VersionParagraph key={`${it.entry.ids[0]}-${i}`} e={it.entry} marks={marks} /> : null))}</>;
}

/** The document as a white sheet, in the chosen version. Every paragraph and table has an id (`rl-<block>`) so the panel beside it can scroll to it. */
export function Reader({ blocks, marks }: { blocks: DocxBlock[]; marks: Marks }) {
    return <div className="rl-sheet"><Blocks blocks={blocks} marks={marks} /></div>;
}
