import InfoPage from '@/components/InfoPage';

export const metadata = { title: 'Contact · Cycleur' };

// Who to write to. Each entry: {label, href, note}; filled in later (an email address as mailto:, or a page of the site).
const CONTACTS = [];

export default function Contact() {
    return (
        <InfoPage current="contact" title="Contact" lead="Questions, ideas for the routes, or something that did not work: we would like to hear it.">
            {CONTACTS.length ? (
                <ul className="info-contacts">
                    {CONTACTS.map(item => (
                        <li key={item.label}><a href={item.href}>{item.label}</a>{item.note && <span>{item.note}</span>}</li>
                    ))}
                </ul>
            ) : <p className="info-soon">How to reach us will be here soon.</p>}
        </InfoPage>
    );
}
