'use client';
import { useEffect, useRef, useState } from 'react';
import { Icon } from './icons';

// An email address to write to, with a button beside it that copies it (a tick, and "Copied", for a moment after)
export default function CopyEmail({ email }) {
    const [copied, setCopied] = useState(false);
    const timer = useRef(0);
    useEffect(() => () => clearTimeout(timer.current), []);
    const copy = async () => {
        try {
            await navigator.clipboard.writeText(email);
        } catch {
            // (no clipboard: select the address instead, so it can be copied by hand)
            const range = document.createRange();
            const link = document.querySelector('.info-mail');
            if (!link) return;
            range.selectNodeContents(link);
            window.getSelection()?.removeAllRanges();
            window.getSelection()?.addRange(range);
            return;
        }
        setCopied(true);
        clearTimeout(timer.current);
        timer.current = setTimeout(() => setCopied(false), 1600);
    };
    return (
        <span className="info-mail-row">
            <a className="info-mail" href={`mailto:${email}`}>{email}</a>
            <button type="button" className="info-copy" onClick={copy} data-copied={copied || undefined}
                aria-label={copied ? 'Email address copied' : 'Copy the email address'} title="Copy">
                <Icon name={copied ? 'check' : 'copy'} size={18} />
                <span aria-live="polite">{copied ? 'Copied' : 'Copy'}</span>
            </button>
        </span>
    );
}
