// The privacy policy: the text of lib/privacy-policy.mjs
import { POLICY } from '@/lib/privacy-policy.mjs';
import { POLICY_VERSION } from '@/lib/privacy.mjs';

export default function PolicyText() {
    return (
        <div className="policy">
            <p className="policy-version">Version {POLICY_VERSION}</p>
            {POLICY.map((section, i) => (
                <section key={section.title}>
                    <h2>{i + 1}. {section.title}</h2>
                    {section.body.map(parts => (
                        <p key={parts[0]}>{parts.length > 1 && <><b>{parts[0]}</b>{' '}</>}{parts.at(-1)}</p>
                    ))}
                    {section.links && <p className="policy-links">Learn more: {section.links.map(([name, href], n) => (
                        <span key={href}>{n > 0 && ' · '}<a href={href} target="_blank" rel="noreferrer">{name}</a></span>
                    ))}</p>}
                </section>
            ))}
        </div>
    );
}
