'use client';
// The phone map's layers button: a sheet (PhoneSheet) with the map style (Satellite, Map, Plain) and the heatmap and traffic
// switches.
// A style picked closes it (as a model picked does in Claude's); the switch does not. The other layers are in Settings ›
// Map display.
import { BASEMAPS } from './MapBar';
import PhoneSheet, { PhoneGroup, PhoneRow } from './PhoneSheet';
import { Toggle } from './SettingsDialog';

export default function MapOptions({ basemap, onBasemap, heat, onHeat, traffic, onTraffic, onClose, trigger }) {
    return (
        <PhoneSheet title="Map" onClose={onClose} trigger={trigger}>
            {close => (<>
                <PhoneGroup label="Map style">
                    {BASEMAPS.map(([id, name, hint]) => (
                        <PhoneRow key={id} role="radio" name={name} hint={hint} checked={basemap === id} onClick={() => { onBasemap(id); close(); }} />
                    ))}
                </PhoneGroup>
                <PhoneGroup note="Shown while your routes are found, and kept once they are in.">
                    <PhoneRow name="Heatmap" hint="How well each place matches your ride" end={<Toggle checked={heat} onChange={onHeat} label="Heatmap" />} />
                </PhoneGroup>
                <PhoneGroup note="Coloured on the chosen route once the advisor checks the traffic.">
                    <PhoneRow name="Traffic" hint="Slow or jammed stretches on your route" end={<Toggle checked={traffic} onChange={onTraffic} label="Traffic" />} />
                </PhoneGroup>
            </>)}
        </PhoneSheet>
    );
}
