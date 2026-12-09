'use client';
// The rider's picture: the one they chose in the app (kept by the API on their account), else their Google photo, else
// their initials on a colour picked from their account (always the same colour for the same account), and a plain
// figure for a guest who has not chosen one.
import { useRef, useState, useSyncExternalStore } from 'react';
import DataService from '@/services/DataService';
import { Icon } from './icons';

// The chosen picture of the account signed in here, shared by every Avatar (the sidebar, the account card, Settings,
// Manage account). The page reads it once after sign-in (loadCustomAvatar).
let chosen = { uid: null, src: null };
const listeners = new Set();
function setChosen(uid, src) {
    chosen = { uid, src };
    listeners.forEach(listener => listener());
}
const subscribe = listener => { listeners.add(listener); return () => listeners.delete(listener); };
export function useCustomAvatar(uid) {
    return useSyncExternalStore(subscribe, () => (uid && chosen.uid === uid ? chosen.src : null), () => null);
}
export async function loadCustomAvatar(uid, signal) {
    const { avatar } = await DataService.Avatar(signal, uid);
    if (!signal?.aborted) setChosen(uid, avatar || null);
}

const SIDE = 256;
// The picked file as a square JPEG, SIDE x SIDE, cut from its middle
async function squareImage(file) {
    if (!file.type.startsWith('image/')) throw new Error('Choose an image file.');
    let bitmap;
    try { bitmap = await createImageBitmap(file); }
    catch { throw new Error('This image could not be opened. Try a JPEG or PNG.'); }
    const cut = Math.min(bitmap.width, bitmap.height);
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = SIDE;
    const context = canvas.getContext('2d');
    context.imageSmoothingQuality = 'high';
    context.drawImage(bitmap, (bitmap.width - cut) / 2, (bitmap.height - cut) / 2, cut, cut, 0, 0, SIDE, SIDE);
    bitmap.close?.();
    return canvas.toDataURL('image/jpeg', 0.86);
}

// Change or remove the rider's picture. `field` is a hidden file input to render once; pick() opens the file chooser.
export function useAvatarPicker(user) {
    const input = useRef(null);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const custom = useCustomAvatar(user?.uid);
    async function run(job) {
        setBusy(true); setError('');
        try { await job(); }
        catch (failure) { if (failure.name !== 'AbortError') setError(failure.message || 'The picture could not be changed.'); }
        finally { setBusy(false); }
    }
    const upload = file => file && run(async () => {
        const { avatar } = await DataService.SetAvatar(await squareImage(file), user.uid);
        setChosen(user.uid, avatar);
    });
    const remove = () => run(async () => {
        await DataService.RemoveAvatar(user.uid);
        setChosen(user.uid, null);
    });
    const field = (
        <input ref={input} type="file" accept="image/*" hidden tabIndex={-1}
            onChange={e => { upload(e.target.files?.[0]); e.target.value = ''; }} />
    );
    return { field, pick: () => input.current?.click(), remove, busy, error, custom: !!custom };
}

const COLOURS = ['#8d6e63', '#5c6bc0', '#26a69a', '#ef6c00', '#ab47bc', '#3d7bd9', '#c2185b', '#558b2f'];

export const displayName = user => (user?.isAnonymous ? 'Guest' : user?.displayName || user?.email?.split('@')[0] || 'Account');

function initials(user) {
    const name = user?.displayName?.trim();
    if (name) {
        const parts = name.split(/\s+/);
        return (parts.length > 1 ? parts[0][0] + parts[parts.length - 1][0] : name.slice(0, 2)).toUpperCase();
    }
    return (user?.email || '?').slice(0, 1).toUpperCase();
}

function colourOf(uid = '') {
    let hash = 0;
    for (const c of uid) hash = (hash * 31 + c.charCodeAt(0)) | 0;
    return COLOURS[Math.abs(hash) % COLOURS.length];
}

export default function Avatar({ user, size = 32 }) {
    const [broken, setBroken] = useState(null);       // the picture that failed to load
    const custom = useCustomAvatar(user?.uid);
    const src = custom || user?.photoURL;
    const style = { width: size, height: size, fontSize: Math.round(size * 0.4) };
    if (src && broken !== src) {
        // eslint-disable-next-line @next/next/no-img-element
        return <img className="avatar" src={src} alt="" width={size} height={size} style={style} referrerPolicy="no-referrer" onError={() => setBroken(src)} />;
    }
    if (!user || user.isAnonymous) {
        return <span className="avatar guest" style={style} aria-hidden="true"><Icon name="account" size={Math.round(size * 0.6)} /></span>;
    }
    return <span className="avatar" style={{ ...style, background: colourOf(user.uid) }} aria-hidden="true">{initials(user)}</span>;
}
