// What Google's tag is told before it loads. The tag is a Tag Manager container that starts Analytics by itself and ignores the
// `config` that Firebase sends afterwards, so settings given only there are lost: events went out without the analytics ID (which
// erasure looks for), with the page's full address and title, and with a page view of Google's own. A `set` placed in the
// queue first applies to both.
export function applyTagSettings(win, id) {
    const page = win.location.origin + '/';
    const settings = {
        send_page_view: false, allow_google_signals: false, allow_ad_personalization_signals: false,
        // Only the site, never the full address of the page or of the one before it
        page_location: page, page_referrer: page, page_title: 'Cycleur',
        cookie_expires: 180 * 24 * 3600, user_id: id,
    };
    command(win, 'set', settings);
    return settings;
}

export const forgetId = win => command(win, 'set', { user_id: null });

// Google's queue takes `arguments` objects, not arrays
function command(win) {
    win.dataLayer = win.dataLayer || [];
    const [, ...rest] = arguments;
    (function () { win.dataLayer.push(arguments); })(...rest);
}
