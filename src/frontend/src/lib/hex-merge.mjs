// The phone's heatmap draws at most MAX_DRAWN shapes. With more cells than that in view (a long ride seen whole), each
// patch of 7 cells (or 49, or 343) is drawn as its H3 parent, in the mean colour of its cells. Measured on an iPhone
// (December 2026): a 50-60 km round trip seen whole, 41,000-48,000 cells, only just keeps up; 30,000 leaves room.
export const MAX_DRAWN = 30000;
export const MAX_LEVEL = 3;

/** How many parent steps up to draw, for `seen` cells in view: 0 (the cells themselves) to MAX_LEVEL. */
export function mergeLevel(seen, max = MAX_DRAWN) {
    let level = 0;
    while (seen / 7 ** level > max && level < MAX_LEVEL) level++;
    return level;
}

/**
 * How a parent is drawn from its cells: {count, arrived (cells with an answer), n (with a score), sum (of the scores)}.
 * color: null while none of its cells has an answer (frosted glass), else colorFor(mean score, or null for no score).
 * cover: a parent with few of its cells is fainter, so a sparse edge does not read as a solid block.
 */
export function groupLook({ count, arrived, n, sum }, level, colorFor) {
    return {
        color: arrived ? colorFor(n ? sum / n : null) : null,
        cover: Math.min(1, 0.45 + count / 7 ** level),
    };
}
