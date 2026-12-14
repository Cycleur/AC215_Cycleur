'use client';
// The message box at the bottom, sized like the input of a chat app: grows with the text up to a few lines, Enter sends,
// Shift+Enter starts a new line; a photo can go with the words. While the app is working, light runs around its edge: only the lit side glows, as if a
// light were passing by, with a soft halo behind it.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Icon, Spinner } from './icons';
import { firstImage } from '@/lib/photo.mjs';

// glow: off | on (calculating: the glow springs in and turns) | settle (done: one last swell, then it fades)
// inputRef: optional, lets the page focus the box (for example after quoting into it).
// pulse: a number; each time it changes the box ripples once, like a drop falling into water (a quick swell, a ring
// spreading out and a brief light), to say "this box now does something new".
// secret: {placeholder, error, busy, attempt} asks for a password instead of a message: the light runs round it, the
// typing is hidden, Enter gives it to onSecret(password), Esc to onSecretCancel(). A new `attempt` empties the field.
// onAttach(file): a "+" on the left adds a photo (also a pasted or dropped one); attachment {thumb} or {busy} shows it
// above the text with a button to take it off (onDetach). canAttach false greys the "+" out, attachHint says why.
export default function Composer({ inputRef, pulse = 0, value, onChange, onSubmit, placeholder, disabled, canSend, running, glow, failed,
    secret, onSecret, onSecretCancel, onAttach, onDetach, attachment, canAttach = true, attachHint, simplified = false, tools = null }) {
    const own = useRef(null);
    const input = inputRef || own;
    const picker = useRef(null);
    const [rippling, setRippling] = useState(0);
    const [dropping, setDropping] = useState(false);
    const attaching = !!onAttach && !secret;
    const takes = attaching && canAttach;
    const hasFiles = e => Array.from(e.dataTransfer?.types || []).includes('Files');
    const [pass, setPass] = useState('');
    useEffect(() => { setPass(''); }, [secret?.attempt, !!secret]);
    useEffect(() => {
        if (simplified || !pulse) return undefined;
        setRippling(pulse);
        const t = setTimeout(() => setRippling(0), 1100);
        return () => clearTimeout(t);
    }, [pulse, simplified]);

    // Grow with the text; an empty box is one line (Chrome counts a long placeholder in scrollHeight, which would
    // otherwise make the empty box taller)
    // On a phone an empty box is at least as tall as its placeholder (a hidden copy is measured), so a long hint is
    // never cut off
    const hint = useRef(null);
    const [hintHeight, setHintHeight] = useState(0);
    useEffect(() => {
        const copy = hint.current;
        if (!simplified || !copy || typeof ResizeObserver === 'undefined') return undefined;
        const watch = new ResizeObserver(() => setHintHeight(copy.offsetHeight));
        watch.observe(copy);
        return () => watch.disconnect();
    }, [simplified]);
    useLayoutEffect(() => {
        const el = input.current;
        if (!el) return;
        el.style.height = 'auto';
        if (value) el.style.height = `${Math.min(el.scrollHeight, 168)}px`;
    }, [value, input, placeholder]);

    return (
        <div className={['composer-shell', secret && 'secret', (secret || glow === 'on') && 'thinking', !secret && glow === 'settle' && 'settle',
            rippling && glow !== 'on' && 'activate', dropping && 'dropping'].filter(Boolean).join(' ')}
            onDragOver={takes ? e => { if (hasFiles(e)) { e.preventDefault(); setDropping(true); } } : undefined}
            onDragLeave={takes ? e => { if (!e.currentTarget.contains(e.relatedTarget)) setDropping(false); } : undefined}
            onDrop={takes ? e => {
                if (!hasFiles(e)) return;
                e.preventDefault();
                setDropping(false);
                const file = firstImage(e.dataTransfer.files);
                if (file) onAttach(file);
            } : undefined}>
            {rippling && glow !== 'on' ? <span key={rippling} className="ripple" aria-hidden="true" /> : null}
            {!simplified && <span className="glow glow-halo" aria-hidden="true" />}
            {secret ? (
                <form className={secret.error ? 'composer failed' : 'composer'} onSubmit={e => { e.preventDefault(); if (pass && !secret.busy) onSecret(pass); }}>
                    <input type="password" className="composer-secret" autoFocus autoComplete="off" value={pass} readOnly={secret.busy}
                        onChange={e => setPass(e.target.value)} placeholder={secret.error || secret.placeholder} aria-label="Password"
                        onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); onSecretCancel(); } }} />
                    <button type="button" className="secret-cancel" onClick={onSecretCancel}>Cancel</button>
                    <button type="submit" className="send" aria-label="Start" disabled={!pass || secret.busy}>
                        {secret.busy ? <Spinner /> : <Icon name="enter" size={20} />}
                    </button>
                </form>
            ) : (
                <form className={['composer', failed && 'failed', attaching && 'with-attach', tools && 'has-tools'].filter(Boolean).join(' ')} onSubmit={onSubmit}>
                    {attaching && (
                        <>
                            <button type="button" className="attach" onClick={() => picker.current?.click()} disabled={!canAttach}
                                aria-label="Add a photo" title={canAttach ? 'Add a photo of a place you like (or want to avoid)' : attachHint}>
                                <Icon name="plus" size={20} />
                            </button>
                            <input ref={picker} type="file" accept="image/*" hidden tabIndex={-1}
                                onChange={e => { const file = e.target.files?.[0]; e.target.value = ''; if (file) onAttach(file); }} />
                        </>
                    )}
                    <div className="composer-field">
                        {attaching && attachment && (
                            <div className="attachment">
                                {attachment.busy
                                    ? <span className="attachment-busy" role="status" aria-label="Reading the photo"><Spinner /></span>
                                    : <img src={attachment.thumb} alt="The attached photo" />}
                                <button type="button" className="attachment-remove" onClick={onDetach} aria-label="Remove the photo" title="Remove">
                                    <Icon name="close" size={12} />
                                </button>
                            </div>
                        )}
                        {simplified && <span ref={hint} className="composer-hint-measure" aria-hidden="true">{placeholder}</span>}
                        <textarea
                            ref={input}
                            rows={1}
                            value={value}
                            onChange={e => onChange(e.target.value)}
                            onKeyDown={e => {
                                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                                    e.preventDefault();
                                    e.currentTarget.form.requestSubmit();
                                }
                            }}
                            onPaste={takes ? e => {
                                const file = firstImage(e.clipboardData?.files);
                                if (file) { e.preventDefault(); onAttach(file); }
                            } : undefined}
                            placeholder={placeholder}
                            aria-label="Message"
                            disabled={disabled}
                            style={simplified && !value && hintHeight ? { minHeight: Math.min(hintHeight, 168) } : undefined}
                        />
                    </div>
                    {tools && <div className="composer-tools">{tools}</div>}
                    {/* while the app works: a computer's turns its wheel; a phone's is a square in the round button (as the
                        assistants' apps show it), the wheel turning in the news line above instead */}
                    <button type="submit" className="send" aria-label={running ? 'Working' : 'Send'} disabled={!canSend}
                        data-running={(simplified && running) || undefined}>
                        {running ? (simplified ? <i className="send-stop" aria-hidden="true" /> : <Spinner />)
                            : <Icon name={simplified ? 'arrowUp' : 'enter'} size={simplified ? 18 : 20} />}
                    </button>
                </form>
            )}
            {!simplified && <span className="glow glow-rim" aria-hidden="true" />}
        </div>
    );
}
