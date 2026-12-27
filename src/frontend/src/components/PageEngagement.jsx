'use client';
// For pages rendered on the server, which cannot use the hook themselves
import usePageEngagement from '@/hooks/usePageEngagement';

export default function PageEngagement({ page }) {
    usePageEngagement(page);
    return null;
}
