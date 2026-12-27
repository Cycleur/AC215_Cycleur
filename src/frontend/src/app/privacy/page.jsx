import InfoPage from '@/components/InfoPage';
import PolicyText from '@/components/PolicyText';

// Open to everyone, signed in or not (PUBLIC_PAGES in components/AuthProvider.jsx)
export const metadata = { title: 'Privacy Policy · Cycleur' };

export default function Privacy() {
    return <InfoPage current="privacy" title="Privacy Policy"><PolicyText /></InfoPage>;
}
