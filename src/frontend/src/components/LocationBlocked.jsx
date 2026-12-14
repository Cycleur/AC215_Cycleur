'use client';
// The phone's window for a position refused by the browser (asked from a press: the map's button, or "My location" in the
// ride's points). A page cannot bring back the browser's own "Allow location?" once it was refused, nor open the phone's
// Settings, so it says where the switch is for this browser (blockedSteps), and "Try again" asks once more from the tap:
// a browser set back to Ask then asks as it did the first time. Over everything, so nothing hides it (the hint line over
// the map is hidden while the points are open).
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
