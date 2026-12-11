// Only saved record IDs cross the Advisor boundary; the API loads the context.
export function buildRequest({ question, turnId, rideId, versionId, now = new Date(), tz }) {
    return {
        v: 2,
        message: question.slice(0, 2000),
        turn_id: turnId,
        ride_id: rideId,
        route_version_id: versionId,
        client: { now: now.toISOString(), tz: tz || Intl.DateTimeFormat().resolvedOptions().timeZone },
    };
}

// A `step` event replaces the line with the same key where it is, or adds a new line at the end
export function applyStep(steps, event) {
    const { key, text, live = false, scores, note } = event;
    const line = { key, text, live, scores, note };
    return steps.some(s => s.key === key) ? steps.map(s => (s.key === key ? line : s)) : [...steps, line];
}

// A hover note in an answer: [plain words](# "exact figures"), the figures shown on hover. Copying or quoting the answer
// keeps both, as "plain words (exact figures)"; a note without figures keeps only its words.
const NOTE = /\[([^\]]+)\]\(#(?:\s+(?:"([^"]*)"|'([^']*)'))?\s*\)/g;

export function plainText(text) {
    return (text || '').replace(NOTE, (_, words, double, single) => {
        const figures = double ?? single;
        return figures && figures !== words ? `${words} (${figures})` : words;
    });
}
