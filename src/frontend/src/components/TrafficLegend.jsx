'use client';
// What the colours on the chosen route mean, and when the traffic was looked at: it is not live-updating
import { TRAFFIC_COLORS, TRAFFIC_LABELS } from '@/lib/traffic.mjs';

export default function TrafficLegend({ traffic }) {
    const shown = Object.keys(TRAFFIC_LABELS).filter(status => traffic.spans.some(span => span[2] === status));
    return (
        <div className="legend traffic-legend" role="group" aria-label="Traffic on the route">
            <b>Traffic at {traffic.checked_at}</b>
            {shown.map(status => (
                <span key={status}><i style={{ background: TRAFFIC_COLORS[status] }} aria-hidden="true" />{TRAFFIC_LABELS[status]}</span>
            ))}
        </div>
    );
}
