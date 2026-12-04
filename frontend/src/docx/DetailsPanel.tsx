import type { DocxOverview } from '../api';
import { fmtDate, KIND_LABEL, plural } from './model';
import type { RevKind } from '../api';

const DROPPED: Record<string, string> = { derived_field: 'page numbers Word works out itself (cached in page-number fields)', field_code: 'field instructions (not text)' };

/** Everything about the file that is not its text: how complete the reading is, who did what, the placeholders and plan tags still in the text, the amounts and dates. */
export function DetailsPanel({ o, onJump }: { o: DocxOverview; onJump: (block: string) => void }) {
    const s = o.stats, a = o.audit, d = o.document, r = s.revisions!, c = s.comments!;
    const byType = new Map<string, DocxOverview['entities']>();
    o.entities.forEach(e => byType.set(e.type, [...(byType.get(e.type) ?? []), e]));
    return (
        <div className="dx-panel dx-details">
            <section className={`dx-audit ${a.ok ? 'dx-audit--ok' : 'dx-audit--bad'}`} aria-label="Reading check">
                <h2>{a.ok ? 'Read completely' : 'Reading is incomplete'}</h2>
                <p>{a.ok
                    ? <>Every one of the {a.chars_in_xml.toLocaleString()} characters in the file was accounted for, and all {a.change_elements.toLocaleString()} tracked changes are in the list. The text is read from the file itself, with no OCR and no model, so it is exact.</>
                    : <>{a.chars_unaccounted > 0 && <>{plural(a.chars_unaccounted, 'character')} of the file’s text could not be placed. </>}{a.change_elements_missing > 0 && <>{plural(a.change_elements_missing, 'tracked change')} are missing from the list. </>}Do not rely on this extraction until it is checked.</>}</p>
                {Object.keys(a.chars_dropped).length > 0 && <p className="muted">Left out on purpose: {Object.entries(a.chars_dropped).map(([k, n]) => `${n.toLocaleString()} characters of ${DROPPED[k] ?? k}`).join('; ')}.</p>}
                {o.validation.filter(f => f.severity !== 'info').map((f, i) => <p key={i} className={f.severity === 'error' ? 'flagtext' : 'muted'}>{f.detail}</p>)}
            </section>

            <section><h2>The document</h2>
                <dl className="dx-facts">
                    <dt>Sections</dt><dd>{(s.sections ?? 0).toLocaleString()}</dd>
                    <dt>Paragraphs</dt><dd>{(s.paragraphs ?? 0).toLocaleString()}</dd>
                    <dt>Tables</dt><dd>{(s.tables ?? 0).toLocaleString()}</dd>
                    <dt>Words</dt><dd>{(s.words_final ?? 0).toLocaleString()} with the changes accepted · {(s.words_original ?? 0).toLocaleString()} before them</dd>
                    {d.pages && <dt>Pages</dt>}{d.pages && <dd>{d.pages} (as Word last counted)</dd>}
                    {d.creator && <dt>Created by</dt>}{d.creator && <dd>{d.creator}{d.created ? `, ${fmtDate(d.created, true)}` : ''}</dd>}
                    {d.last_modified_by && <dt>Last saved by</dt>}{d.last_modified_by && <dd>{d.last_modified_by}{d.modified ? `, ${fmtDate(d.modified, true)}` : ''}{d.revision ? ` (revision ${d.revision})` : ''}</dd>}
                    {d.title && <dt>Title property</dt>}{d.title && <dd>{d.title}</dd>}
                </dl>
            </section>

            <section><h2>Tracked changes</h2>
                <dl className="dx-facts">
                    <dt>Insertions</dt><dd>{r.insertions.toLocaleString()}</dd><dt>Deletions</dt><dd>{r.deletions.toLocaleString()}</dd><dt>Moves</dt><dd>{r.moves}</dd>
                    <dt>Formatting</dt><dd>{r.format.toLocaleString()}</dd><dt>Paragraph breaks</dt><dd>{r.paragraph_marks.toLocaleString()}</dd><dt>Table rows and cells</dt><dd>{r.rows + r.cells}</dd>
                    {r.in_contents > 0 && <><dt>In the table of contents</dt><dd>{r.in_contents.toLocaleString()} <span className="muted">(Word rewrites it)</span></dd></>}
                </dl>
                <p className="muted">Comments: {plural(c.threads, 'thread')}, {c.open} open and {c.resolved} resolved, {plural(c.total, 'comment')} counting replies.</p>
            </section>

            <section><h2>People</h2>
                <div className="tablewrap"><table className="ledger">
                    <thead><tr><th scope="col">Name</th><th scope="col" className="num">Changes</th><th scope="col" className="num">Comments</th><th scope="col">Active</th></tr></thead>
                    <tbody>{o.people.map(p => (
                        <tr key={p.name}>
                            <th scope="row">{p.name}<small className="ledger__sub" title={Object.entries(p.changes).map(([k, n]) => `${KIND_LABEL[k as RevKind] ?? k}: ${n}`).join('\n')}>{Object.entries(p.changes).sort((x, y) => y[1] - x[1]).slice(0, 3).map(([k, n]) => `${n} ${(KIND_LABEL[k as RevKind] ?? k).toLowerCase()}`).join(' · ')}</small></th>
                            <td className="num">{Object.values(p.changes).reduce((x, y) => x + y, 0).toLocaleString()}</td><td className="num">{p.comments}</td>
                            <td>{p.first ? fmtDate(p.first, true).replace(/, \d{4}.*/, '') : ''}{p.last && p.last !== p.first ? ` to ${fmtDate(p.last, true).replace(/, \d{4}.*/, '')}` : ''}</td>
                        </tr>))}</tbody>
                </table></div>
            </section>

            {o.variant_tags.length > 0 && (
                <section><h2>Plan tags <span className="muted">{o.variant_tags.length}</span></h2>
                    <p className="muted">Tags like <code>[std→]</code> say which versions of the plan the text after them is for. Click one to find where it is first used.</p>
                    <div className="dx-chips">{o.variant_tags.map(t => <button key={t.tag} className="chip dx-chip" onClick={() => onJump(t.block)} title={`Used ${t.count} times`}>{t.tag}<b>{t.count}</b></button>)}</div>
                </section>)}

            {o.placeholders.length > 0 && (
                <section><h2>Placeholders still in the text <span className="muted">{o.placeholders.length}</span></h2>
                    <p className="muted">Bracketed text such as <code>[X]</code> or <code>[Product Name]</code>: filled in or removed before the document is issued.</p>
                    <div className="dx-chips">{o.placeholders.slice(0, 80).map(t => <button key={t.text} className="chip dx-chip" onClick={() => onJump(t.block)} title={`Used ${t.count} times`}>{t.text}<b>{t.count}</b></button>)}</div>
                    {o.placeholders.length > 80 && <p className="muted">{o.placeholders.length - 80} more are in document.json.</p>}
                </section>)}

            {o.entities.length > 0 && (
                <section><h2>Amounts, dates and contacts</h2>
                    {[...byType.entries()].map(([type, list]) => (
                        <div key={type}><h3>{type === 'amount' ? 'Amounts' : type === 'percent' ? 'Percentages' : type === 'date' ? 'Dates' : type === 'phone' ? 'Phone numbers' : type === 'email' ? 'E-mail addresses' : 'Links'} <span className="muted">{list.length}</span></h3>
                            <div className="dx-chips">{list.slice(0, 40).map(e => <button key={e.value} className="chip dx-chip" onClick={() => onJump(e.block)} title={`Appears ${e.count} times`}>{e.value}</button>)}</div></div>))}
                </section>)}

            {(o.headers.length > 0 || o.notes.length > 0) && (
                <section><h2>Headers, footers and notes</h2>
                    {o.headers.map((h, i) => <p key={i}><b>{h.kind === 'header' ? 'Header' : 'Footer'}:</b> {h.text}</p>)}
                    {o.notes.map((n, i) => <p key={i}><b>{n.kind === 'footnote' ? 'Footnote' : 'Endnote'} {n.id}:</b> {n.text}</p>)}
                </section>)}
        </div>
    );
}
