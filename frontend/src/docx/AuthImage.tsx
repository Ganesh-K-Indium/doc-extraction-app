import { useEffect, useRef, useState } from 'react';

/** A picture that needs the API key to fetch, so it cannot be an ordinary <img src>. It is fetched only when it scrolls near the screen, and `load` is
 *  expected to share the result between places that show the same picture (the address lives as long as the page does). */
export function AuthImage({ load, alt, className }: { load: () => Promise<string>; alt: string; className?: string }) {
    const box = useRef<HTMLSpanElement>(null);
    const [src, setSrc] = useState<string | null>(null);
    const [failed, setFailed] = useState(false);
    useEffect(() => {
        const el = box.current;
        if (!el) return;
        let live = true;
        const go = () => load().then(u => { if (live) setSrc(u); }).catch(() => { if (live) setFailed(true); });
        if (typeof IntersectionObserver === 'undefined') { go(); return () => { live = false; }; }
        const io = new IntersectionObserver(entries => { if (entries.some(e => e.isIntersecting)) { io.disconnect(); go(); } }, { rootMargin: '600px' });
        io.observe(el);
        return () => { live = false; io.disconnect(); };
    }, [load]);
    if (src) return <img className={className} src={src} alt={alt} />;
    return <span ref={box} className={`${className ?? ''} rl-img--wait`} role="img" aria-label={failed ? `${alt} (could not be shown)` : alt} />;
}
