'use client';
import { useSyncExternalStore } from 'react';
import { PHONE_QUERY } from '@/lib/mobile-layout.mjs';

const subscribe = callback => {
    const media = window.matchMedia(PHONE_QUERY);
    media.addEventListener('change', callback);
    return () => media.removeEventListener('change', callback);
};
export default function usePhone() {
    return useSyncExternalStore(subscribe, () => window.matchMedia(PHONE_QUERY).matches, () => false);
}
