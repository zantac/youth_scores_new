/**
 * Shrink a phone photo in the browser before it is uploaded.
 *
 * A paper photographed on a phone (birth certificate, school letter) is 2–4 MB.
 * The server shrinks it to ~500 KB anyway, but the full file still has to cross
 * the academy's mobile connection first, and on a weak one that upload stalls or
 * fails, so coaches had to retry one player's papers several times. Shrinking
 * here to the size the server would keep sends ~6–10× fewer bytes for the same
 * stored result.
 *
 * Anything that can't be shrunk (a PDF, a GIF, a format this browser can't
 * decode such as HEIC outside Safari, a canvas failure) goes up unchanged, so
 * this never blocks an upload that worked before.
 */

// Same longest side as the server keeps (_IMAGE_MAX_SIDE in the tla3bny API).
const MAX_SIDE = 1920;
// High enough that small print on a certificate stays readable.
const QUALITY = 0.8;
// Below these sizes the upload is already quick; leave the file alone. PNGs
// get a higher bar because converting one to JPEG drops its transparency.
const SKIP_BELOW = 400 * 1024;
const PNG_SKIP_BELOW = 1024 * 1024;

function loadImage(file: File): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => { URL.revokeObjectURL(url); resolve(img); };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('decode')); };
    img.src = url;
  });
}

export async function shrinkImage(file: File): Promise<File> {
  if (typeof window === 'undefined' || !file.type.startsWith('image/')) return file;
  if (file.type === 'image/gif' || file.type === 'image/svg+xml') return file;
  if (file.size < (file.type === 'image/png' ? PNG_SKIP_BELOW : SKIP_BELOW)) return file;
  try {
    // An <img> applies the photo's EXIF rotation when drawn, so a paper shot
    // sideways on a phone arrives the right way up.
    const img = await loadImage(file);
    const w = img.naturalWidth, h = img.naturalHeight;
    if (!w || !h) return file;
    const k = Math.min(1, MAX_SIDE / Math.max(w, h));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(w * k);
    canvas.height = Math.round(h * k);
    const ctx = canvas.getContext('2d');
    if (!ctx) return file;
    ctx.fillStyle = '#fff'; // JPEG has no transparency: fill it white
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob | null>(r => canvas.toBlob(r, 'image/jpeg', QUALITY));
    if (!blob || blob.size >= file.size) return file;
    const base = file.name.replace(/\.[^.]+$/, '') || 'photo';
    return new File([blob], `${base}.jpg`, { type: 'image/jpeg' });
  } catch {
    return file;
  }
}

/** The same form with every image in it shrunk. Entry order is kept, since
 *  the API pairs parallel lists (documents ↔ document_labels) by position. */
export async function shrinkFormImages(body: FormData): Promise<FormData> {
  const entries = Array.from(body.entries());
  if (!entries.some(([, v]) => v instanceof File)) return body;
  const out = new FormData();
  for (const [k, v] of entries) {
    if (v instanceof File) {
      const f = await shrinkImage(v);
      out.append(k, f, f.name);
    } else {
      out.append(k, v);
    }
  }
  return out;
}
