'use client';
// Phone sheet for when the browser refused location. A page cannot re-open the browser's permission prompt or the
// phone's Settings, so it lists where the switch is for this browser (blockedSteps). Try again asks from the tap, which
// prompts again once the browser is set back to Ask. It sits over everything so nothing hides it.
import PhoneSheet from './PhoneSheet';
import { blockedSteps } from '@/lib/location.mjs';

export default function LocationBlocked({ browser, onRetry, onClose }) {
    return (
        <PhoneSheet title="Location is off" onClose={onClose}>
            {close => (
                <div className="loc-blocked">
                    <p className="loc-blocked-lead">Your browser blocked your location, so your ride can&apos;t start where you are. Turn it back on in a few steps:</p>
                    <ol className="phone-card loc-steps">
                        {blockedSteps(browser).map((step, i) => (
                            <li key={step.name} className="phone-row">
                                <span className="loc-step-n" aria-hidden="true">{i + 1}</span>
                                <span className="phone-row-text"><b>{step.name}</b><small>{step.hint}</small></span>
                            </li>
                        ))}
                    </ol>
                    <p className="phone-note">Then come back and press Try again. If nothing asks, reload the page.</p>
                    <div className="loc-blocked-actions">
                        <button type="button" className="loc-retry" onClick={onRetry}>Try again</button>
                        <button type="button" className="loc-later" onClick={close}>Not now</button>
                    </div>
                </div>
            )}
        </PhoneSheet>
    );
}
