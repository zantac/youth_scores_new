'use client';
import { useEffect } from 'react';

const SUFFIX = ' | Youth Scores';
const HOLD_MS = 2000;

/**
 * Set the tab title + meta description from the loaded entity.
 *
 * Entity path routes (/player/<id>/ …) are served from one static shell. Flask
 * injects the real <title>/description into the HTML, but the shell's RSC payload
 * still carries the generic build-time title ("لاعب | Youth Scores"). Hydration
 * swaps that back in, so Googlebot, which renders JS, used to see the same title on
 * every player page and treat them as near-duplicates. Setting the real values once
 * the data is in fixes the rendered page. Does nothing until `title` is non-empty.
 */
export function useDocumentMeta(title?: string | null, description?: string | null) {
  useEffect(() => {
    const t = (title ?? '').trim();
    if (!t) return;
    const d = (description ?? '').trim();
    const apply = () => {
      if (document.title !== t + SUFFIX) document.title = t + SUFFIX;
      if (!d) return;
      let el = document.querySelector<HTMLMetaElement>('meta[name="description"]');
      if (!el) {
        el = document.createElement('meta');
        el.name = 'description';
        document.head.appendChild(el);
      }
      if (el.content !== d) el.content = d;
    };
    apply();
    // On a fast (cached) load the data can arrive before hydration puts the generic
    // title back, so hold ours for a moment. Only a moment: a later change of title
    // is a navigation to another page and must win.
    const observer = new MutationObserver(apply);
    observer.observe(document.head, { childList: true, subtree: true, characterData: true });
    const stop = setTimeout(() => observer.disconnect(), HOLD_MS);
    return () => { clearTimeout(stop); observer.disconnect(); };
  }, [title, description]);
}
