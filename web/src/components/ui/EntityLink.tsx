import Link from 'next/link';
import type { ComponentProps } from 'react';
import { hrefFor, type Entity } from '@/lib/links';

type Props = Omit<ComponentProps<typeof Link>, 'href' | 'prefetch' | 'onClick' | 'id'> & {
  entity: Entity;
  id: string | number;
  /** Handle a plain click in place (e.g. open a panel) instead of navigating. */
  onOpen?: () => void;
};

/**
 * A real <a href> to an entity page. Crawlers only follow anchors, so a
 * <button onClick={router.push}> hides the page behind it from search engines.
 *
 * prefetch is off: entity ids have no prebuilt payload in the static export, so
 * prefetching would only fire a 404 per visible link.
 */
export default function EntityLink({ entity, id, onOpen, ...rest }: Props) {
  return (
    <Link {...rest} href={hrefFor(entity, id)} prefetch={false}
      onClick={onOpen && (e => {
        // Keep a clickable parent (a table row) from handling the click as well.
        e.stopPropagation();
        // Let the browser open a new tab/window when asked to.
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        onOpen();
      })} />
  );
}
