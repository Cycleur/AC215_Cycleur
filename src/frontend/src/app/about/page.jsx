import InfoPage, { Figure } from '@/components/InfoPage';

export const metadata = { title: 'About · Cycleur' };

// How Cycleur works. The sections are the outline; the diagrams and the details of each step are added here later.
export default function About() {
    return (
        <InfoPage current="about" title="How Cycleur works"
            lead="Describe the ride you want in your own words, and Cycleur finds bike routes that pass the kind of scenery you asked for.">
            <section>
                <h2>1. Your words, understood</h2>
                <p>What you write (“quiet streets under big trees”, “along the water”) is turned into a preference: how much each
                    kind of scenery matters to you.</p>
                <Figure caption="From a description to a preference." />
            </section>
            <section>
                <h2>2. Every place scored from above</h2>
                <p>The places around your ride are scored from satellite images by our model, which learned what each place looks
                    like from the street. That is the heatmap you see grow on the map.</p>
                <Figure caption="From satellite images to a score for each place." />
            </section>
            <section>
                <h2>3. Routes that fit</h2>
                <p>Routes are searched between your points, weighing how well each road fits what you asked for against how much
                    longer the ride gets: Shortest, Efficient, Balanced and Best match.</p>
                <Figure caption="How the routes are searched and compared." />
            </section>
            <section>
                <h2>4. Advice on the way</h2>
                <p>Once you pick a route, you can ask about it: the light, the traffic, what you will see.</p>
            </section>
        </InfoPage>
    );
}
