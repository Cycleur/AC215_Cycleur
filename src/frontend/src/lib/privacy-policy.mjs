// The privacy policy shown at /privacy, from the team's draft (Cycleur_Privacy_Policy_Bilingual). A paragraph is [text] or
// [bold start, text]. It says only what is decided and true of the code: the providers in section 6 are the ones the code calls,
// so change them together. When the text changes what is collected, change POLICY_VERSION in privacy.mjs and api/privacy_store.py
// too, and the summary in components/LegalDialog.jsx.
import { CONTACT_EMAIL } from './contact.mjs';

export const POLICY = [
    {
        title: 'Scope',
        body: [
            ['This Privacy Policy explains how Cycleur collects, uses, shares and protects information when you use our cycling route recommendation website, account features and Ride Assistant. It applies to registered users and guests.'],
        ],
    },
    {
        title: 'Information We Collect',
        body: [
            ['Account information.', 'When you create or access an account, we may process your email address, authentication identifier and profile details provided by you or your sign-in provider. Guest access may use a temporary account identifier.'],
            ['Service content.', 'We process route requests, locations you provide, cycling preferences, saved routes, feedback and Ride Assistant messages as needed to provide the features you use.'],
            ['Technical and activity data.', 'Essential operational records may include request identifiers, errors, latency, service resource usage and security-related information. With your optional analytics consent, we collect usage events, engagement time, device/browser information and a pseudonymous identifier.'],
        ],
    },
    {
        title: 'How We Use Information',
        body: [
            ['We use service information to authenticate users; generate and save personalized routes; respond through Ride Assistant; maintain security, availability and reliability; troubleshoot issues; and manage service resource use.'],
            ['If you opt in to product analytics, we analyze feature adoption, engagement, retention, performance and resource usage to prioritize improvements. We use aggregated reports where practical. Research use is governed separately by Section 9.'],
            ['Where applicable, we process service data as necessary to provide requested services, meet legal obligations or pursue legitimate interests subject to applicable safeguards. Optional analytics relies on your consent.'],
        ],
    },
    {
        title: 'Cookies and Analytics',
        body: [
            ['Essential cookies or local storage support sign-in, session continuity and privacy preferences. Optional Firebase/Google Analytics (GA4) uses cookies or similar technologies to measure interactions only after you opt in. You may decline or withdraw this consent in Privacy & Data without losing access to core services.'],
            ['We do not send names, email addresses, precise route or GPS coordinates, raw chats, credentials or other directly identifying content to GA4. We use a separate random analytics identifier; an identifier that can be linked to an account is pseudonymous, not anonymous.'],
        ],
        links: [
            ['How Google uses information from sites or apps that use its services', 'https://policies.google.com/technologies/partner-sites'],
            ['Google Analytics privacy information', 'https://support.google.com/analytics/answer/6004245'],
        ],
    },
    {
        title: 'Location Data',
        body: [
            ['We process locations you enter and, if you grant device permission, location information necessary for route planning or location-based features. Precise locations and routes are not used as optional analytics events. You can manage device permissions through your browser or device settings.'],
        ],
    },
    {
        title: 'Sharing and Service Providers',
        body: [
            ['We use service providers to operate Cycleur. Depending on the feature, relevant data may be processed by these providers under applicable terms and safeguards:'],
            ['Firebase and Google Cloud.', 'Authentication, Firestore account and service data, hosting, compute, logging and authorized analytics storage.'],
            ['Google Analytics and BigQuery.', 'Consent-based usage measurement, export and aggregation for internal reports. Dashboard and AI analysis should use aggregated datasets by default.'],
            ['AI provider.', 'Google Gemini, on Google Cloud, reads how you describe a ride, any photo you add to it, and your Ride Assistant questions. With a question it also receives the earlier messages of that conversation, facts about the ride such as its area, length and scenery, and the habits you asked the assistant to remember.'],
            ['Place search.', 'Google Places receives the place you type, or the point you tap on the map, and may receive a location to search near. TomTom receives the same when Google does not answer.'],
            ['Conditions along a ride.', 'When the Ride Assistant looks these up, TomTom receives points along your route and the area around it for live traffic; Open-Meteo and Sunsethue receive locations rounded to about 1 km for weather and sunsets; and terrain maps hosted by Amazon Web Services, or the U.S. Geological Survey if those are unavailable, receive the map area or points of the route for hills.'],
            ['Maps and street photos.', 'Your browser loads maps from OpenFreeMap and Esri, and street photos from Mapillary (Meta). They receive your IP address and which map area or photo is shown. Mapillary also receives, from our server, the small area to find a photo in.'],
            ['These providers do not receive your name, email address or Cycleur account identifier from us with these requests.'],
            ['Cycleur team access.', 'Authorized members of the Cycleur team can see your name and email address, when you signed in and were last active, your ride descriptions, and your Ride Assistant questions and answers. They use this to run the service, help users and fix problems. This access does not depend on your analytics choice.'],
            ['We may also disclose necessary information to comply with valid legal obligations or to protect safety and security. We do not use personal information for targeted advertising. Data may be processed in the United States or other provider locations; applicable cross-border safeguards will be used where required.'],
        ],
        links: [
            ['Privacy and Security in Firebase', 'https://firebase.google.com/support/privacy/'],
            ['Google Cloud Privacy Notice', 'https://cloud.google.com/terms/cloud-privacy-notice'],
        ],
    },
    {
        title: 'Data Retention',
        body: [
            ['We retain information only for as long as needed for the stated purposes, applicable obligations and security. During the beta, the limits for optional analytics are 2 months for user and event data in Google Analytics, and 60 days for raw exports in BigQuery and for our own usage records.'],
            ['We keep your account and saved service content until you delete them. Essential service logs contain no names, email addresses, places or conversations. Any approved research retention follows its separate protocol. Anonymized aggregate statistics may be retained for analysis.'],
            ['When you delete your account, we remove your data from our active systems. Copies of deleted data may remain in backups for up to 30 days before they expire. We use backups only to recover from data loss.'],
        ],
    },
    {
        title: 'Data Security',
        body: [
            ['We use appropriate technical and organizational measures designed to protect information, including restricted access, authenticated requests, access rules, encrypted transmission, data minimization and separation of identity mappings from analytics data. No system can guarantee absolute security.'],
        ],
    },
    {
        title: 'Academic Research and Publications',
        body: [
            ['Cycleur may use genuinely anonymized and aggregated statistics for academic evaluation and publications, subject to applicable permissions and institutional requirements. We will not publish identifiable account details, precise individual routes or raw conversations.'],
            ['Research involving human participants or identifiable or linkable individual-level data will proceed only after the applicable institutional determination or review and required informed consent, unless a valid waiver or other authorization applies. Research participation is voluntary and separate from product analytics; declining research will not limit core services.'],
            ['A separate research consent notice will explain the study purpose, data, risks, duration, retention, publication and withdrawal options where required. Withdrawal applies as described in the study notice; information already irreversibly anonymized or published in aggregate may no longer be removable.'],
        ],
    },
    {
        title: 'Your Privacy Choices and Rights',
        body: [
            ['Use Privacy & Data to manage optional analytics, download a copy of your data, and delete your account and data. You can change your name and picture in Settings. To correct anything else, write to us. Depending on applicable law, you may also request a copy, restriction or objection, portability, or lodge a complaint. We may verify your identity and retain limited records where legally necessary.'],
            ['Withdrawing analytics consent stops future optional collection. We also queue the analytics data already collected under your analytics identifier for deletion, including exported copies; you do not need to make a separate request. Deletion may take time to complete. Withdrawal does not delete your account, saved routes or conversations, which you can delete separately.'],
        ],
    },
    {
        title: 'Children, Changes and Contact',
        body: [
            ['We will address data collected from children in accordance with applicable requirements. We may update this policy and will communicate material changes as appropriate; where required, we will obtain renewed consent.'],
            [`For questions about this policy or your data, write to ${CONTACT_EMAIL}.`],
        ],
    },
];
