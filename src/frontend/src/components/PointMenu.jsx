'use client';
// The button that pops up above a point of the ride (start, a stop, destination) when the pointer is over it: "Adjust start" /
// "Adjust stop 1" / "Adjust end". Choosing it fades the routes; the next tap on the map moves that point and plans again.
import { Icon } from './icons';

export default function PointMenu({ which, point, onAdjust, onEnter, onLeave }) {
    if (!point) return null;
    return (
        <div className="point-menu" style={{ transform: `translate(${point.x}px, ${point.y}px)` }}>
            <button type="button" className="point-menu-button" onMouseEnter={onEnter} onMouseLeave={onLeave} onClick={onAdjust}>
                <Icon name="move" size={15} />{which === 'origin' ? 'Adjust start' : which === 'destination' ? 'Adjust end' : `Adjust stop ${Number(which.slice(3)) + 1}`}
            </button>
        </div>
    );
}
