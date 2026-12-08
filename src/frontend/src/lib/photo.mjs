// A photo attached to a ride's description (the message box's "+"): the browser shrinks it before anything is sent.
// Two copies: `image` for Gemini to read (the long side at most SEND_SIDE) and `thumb` for the conversation and the ride's
// history (THUMB_SIDE). Drawing it again on a canvas also leaves out what the file carries besides the picture (the GPS
// position and the camera of a phone photo).

export const SEND_SIDE = 1024;
export const THUMB_SIDE = 320;
export const MAX_FILE_BYTES = 30 * 1024 * 1024;          // larger files are refused before they are opened

// The size of a w x h picture shrunk so that its long side is at most `side` (never enlarged), in whole pixels
export function fitSize(w, h, side) {
    const scale = Math.min(1, side / Math.max(w, h));
    return { width: Math.max(1, Math.round(w * scale)), height: Math.max(1, Math.round(h * scale)) };
}

// The first image among a paste's or a drop's files, or null
export function firstImage(files) {
    return Array.from(files || []).find(file => file?.type?.startsWith('image/')) || null;
}

function draw(bitmap, side, quality) {
    const { width, height } = fitSize(bitmap.width, bitmap.height, side);
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext('2d');
    context.fillStyle = '#ffffff';                        // a transparent PNG gets a white background in the JPEG
    context.fillRect(0, 0, width, height);
    context.imageSmoothingQuality = 'high';
    context.drawImage(bitmap, 0, 0, width, height);
    return canvas.toDataURL('image/jpeg', quality);
}

// {image, thumb} as JPEG data URLs; an Error with a sentence to show when the file is not a picture the browser can open
export async function readPhoto(file) {
    if (!file?.type?.startsWith('image/')) throw new Error('Attach a photo (JPEG, PNG or WebP).');
    if (file.size > MAX_FILE_BYTES) throw new Error('This photo is too large. Try one under 30 MB.');
    let bitmap;
    try { bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' }); }
    catch { throw new Error('This photo could not be opened. Try a JPEG or PNG.'); }
    try {
        return { image: draw(bitmap, SEND_SIDE, 0.85), thumb: draw(bitmap, THUMB_SIDE, 0.8) };
    } finally {
        bitmap.close?.();
    }
}
