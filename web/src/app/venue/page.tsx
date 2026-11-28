'use client';
import { Suspense, useEffect } from 'react';
import { useSearchParams, useRouter } from 'next/navigation';
import { hrefFor } from '@/lib/links';

function Spinner() {
  return (
    <div className="min-h-[70vh] grid place-items-center">
      <div className="w-7 h-7 border-2 border-bdr border-t-aqua rounded-full animate-spin" />
    </div>
  );
}

// Back-compat: a /venue?id=5 link redirects to the canonical /venue/5/. Flask
// 301s the same on a hard hit; this covers in-SPA nav still using the old form.
function Redirect() {
  const params = useSearchParams();
  const router = useRouter();
  const id = params.get('id');
  useEffect(() => {
    if (id) router.replace(hrefFor('venue', id));
  }, [id, router]);
  return <Spinner />;
}

export default function VenueRedirectPage() {
  return (
    <Suspense fallback={<Spinner />}>
      <Redirect />
    </Suspense>
  );
}
