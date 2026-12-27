import InfoPage from '@/components/InfoPage';
import CopyEmail from '@/components/CopyEmail';
import { CONTACT_EMAIL } from '@/lib/contact.mjs';

export const metadata = { title: 'Contact · Cycleur' };

// Where to write, and the people who make Cycleur (shown in this order). Help › Contact Support opens this page.
const TEAM = ['Hongyu Yue', 'Xiaozao Wang', 'Liufei Zhu', 'Hailang Jiang'];
const ADVISORS = ['Pavlos Protopapas', 'Javier Ismael Machin Matos'];

export default function Contact() {
    return (
        <InfoPage current="contact" title="Contact" lead="Questions, ideas for the routes, or something that did not work: we would like to hear it.">
            <section>
                <h2>Write to us</h2>
                <p>Send us an email and we will get back to you. If a route looked wrong, tell us where you were riding and what
                    you asked for, so we can see it too.</p>
                <CopyEmail email={CONTACT_EMAIL} />
            </section>
            <section>
                <h2>The team</h2>
                <p>Cycleur is made by:</p>
                <ul className="info-team">
                    {TEAM.map(name => <li key={name}>{name}</li>)}
                </ul>
            </section>
            <section>
                <h2>Advisors</h2>
                <ul className="info-team">
                    {ADVISORS.map(name => <li key={name}>{name}</li>)}
                </ul>
            </section>
            {/* School and course credit in one ink; the shield is a CSS mask of public/seas-shield.png */}
            <section className="info-school" aria-label="Harvard School of Engineering and Applied Sciences, Advanced Practical Data Science">
                <span className="info-school-shield" aria-hidden="true" />
                <span className="info-school-rule" aria-hidden="true" />
                <span className="info-school-names" aria-hidden="true">
                    <span className="info-school-harvard">Harvard</span>
                    <span className="info-school-seas">School of Engineering<br />and Applied Sciences</span>
                </span>
                <span className="info-school-rule" aria-hidden="true" />
                <span className="info-school-course" aria-hidden="true">Advanced Practical<br />Data Science</span>
            </section>
        </InfoPage>
    );
}
