import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api';
import DocxPage from './DocxPage';
import ExtractionPage from './ExtractionPage';

type Kind = { key: string; kind: 'pdf' | 'docx' } | { key: string; error: string };

/** One address for any file: a PDF opens the page-and-fields review, a Word document opens the changes-and-comments review. */
export default function ExtractionRoute() {
    const { wid = '', id = '' } = useParams();
    const key = `${wid}/${id}`;
    const [got, setGot] = useState<Kind | null>(null);
    useEffect(() => {
        let live = true;
        api.summary(wid, id).then(s => { if (live) setGot({ key, kind: s.kind === 'docx' ? 'docx' : 'pdf' }); }).catch(e => {
            if (!live) return;
            // a server that cannot say (older, or briefly unreachable) is treated as a PDF: that page reports its own errors
            setGot(/not found/i.test((e as Error).message) ? { key, error: (e as Error).message } : { key, kind: 'pdf' });
        });
        return () => { live = false; };
    }, [wid, id, key]);
    const now = got?.key === key ? got : null;           // an answer for another file is not an answer for this one
    if (now && 'error' in now) return <main className="list"><p className="notice notice--error" role="alert">{now.error}</p><Link to={`/app/w/${wid}`}>Back to documents</Link></main>;
    if (!now) return <main className="list"><p className="muted">Loading document</p></main>;
    return now.kind === 'docx' ? <DocxPage key={id} /> : <ExtractionPage key={id} />;
}
