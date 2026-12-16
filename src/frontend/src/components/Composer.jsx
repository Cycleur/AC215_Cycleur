'use client';
// The message box at the bottom. It grows with the text up to a few lines, Enter sends, Shift+Enter adds a line, and a
// photo can be attached. While the app works, a light runs around its edge with a soft halo behind it.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Icon, Spinner } from './icons';
import { firstImage } from '@/lib/photo.mjs';

// glow is 'on' while calculating and 'settle' for one last swell when done. inputRef lets the page focus the box.
// pulse is a counter; each change ripples the box once, to show it now does something new.
// secret {placeholder, error, busy, attempt} turns the box into a password field. Enter calls onSecret(password), Esc
// calls onSecretCancel(), and a new attempt clears the field.
// onAttach(file) adds a "+" for a photo, also pasted or dropped. attachment {thumb} or {busy} previews it with a remove
// button (onDetach); canAttach false greys the "+" out and attachHint says why.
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
    // Grow with the text. An empty box stays one line, because Chrome counts a long placeholder in scrollHeight.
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
                    {/* While working, desktop shows a spinner; a phone shows a stop square like chat apps, with the
                        spinner in the status line above */}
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
