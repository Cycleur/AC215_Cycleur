// Brings the marketing site into the app: node scripts/import-site.mjs <the site's folder> [the address it is served at]
// The site is plain HTML kept in its own folder. This copies what its pages use to public/site and points their links at
// the addresses below (next.config.js serves them): the site is the home page, the app is at /app. The app's own /privacy is
// the one privacy policy, so the site's is left out. Run it again after the site changes; it replaces everything in
// public/site, so take changes made there back to the site's folder first.
import { cpSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const [from, address = 'https://greenpath-frontend-962868787976.us-central1.run.app'] = process.argv.slice(2);
if (!from) throw new Error('Which folder is the site in?');
const to = join(dirname(fileURLToPath(import.meta.url)), '../public/site');
const PAGES = { 'index.html': '/', 'roadmap.html': '/roadmap', 'faq.html': '/faq', 'about.html': '/our-story', 'terms.html': '/terms' };
const LINKS = { ...PAGES, 'privacy.html': '/privacy' };
// Someone who put Cycleur on their home screen before the site existed opens "/": send them on to the app
const INSTALLED = '<script>if (navigator.standalone || matchMedia("(display-mode: standalone)").matches) location.replace("/app");</script>';

rmSync(to, { recursive: true, force: true });
mkdirSync(to, { recursive: true });
const files = new Set(['site.css', 'site.js', 'images/share.jpg']);
for (const page of Object.keys(PAGES)) {
    const html = readFileSync(join(from, page), 'utf8')
        .replace(/<!--[\s\S]*?-->\s*/g, '')
        .replace(/<script>\s*\/\/ Opened with \?try[\s\S]*?<\/script>\s*/, '')
        .replace(/https:\/\/greenpath-frontend-[\w.-]+\.run\.app(?=")/g, '/app')
        .replace(/https:\/\/cycleur\.app\/images\//g, `${address}/site/images/`)
        .replace(/https:\/\/cycleur\.app\/(?=")/g, `${address}/`)
        .replace(/href="([\w-]+\.html)(#[\w-]+)?"/g, (_, name, part = '') => {
            if (!LINKS[name]) throw new Error(`${page} links to ${name}, which has no address`);
            return `href="${LINKS[name]}${part}"`;
        })
        .replace(/((?:src|href|poster)="|url\(')((?:images|videos|hero)\/[\w/.-]+|site\.(?:css|js))/g, (_, before, file) => {
            files.add(file);
            return `${before}/site/${file}`;
        });
    writeFileSync(join(to, page), page === 'index.html' ? html.replace('<head>', `<head>\n${INSTALLED}`) : html);
}
for (const [, file] of readFileSync(join(from, 'site.css'), 'utf8').matchAll(/url\("(images\/[\w/.-]+)"\)/g)) files.add(file);
for (const file of files) cpSync(join(from, file), join(to, file));
// the opening of the home page: its scripts fetch the rest of the folder by themselves
cpSync(join(from, 'hero'), join(to, 'hero'), { recursive: true });
console.log(`${Object.keys(PAGES).length} pages, ${files.size} files and the hero folder in public/site`);
