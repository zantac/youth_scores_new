import type { Metadata } from 'next';
import VenueByIdClient from './VenueByIdClient';

// Static export can't prebuild every venue id, so generateStaticParams emits one
// sentinel shell (venue/_). Flask serves it for any /venue/<id> and injects the
// real per-venue <title>/OG at request time (_venue_share_page).
export function generateStaticParams() {
  return [{ id: '_' }];
}

export const metadata: Metadata = {
  title: 'ملعب | Youth Scores',
};

export default function Page() {
  return <VenueByIdClient />;
}
