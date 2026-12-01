// ESLint for the frontend: `npm run lint`, and on GitHub in .github/workflows/frontend.yml. Next.js's recommended rules.
// The React Compiler checks below only warn: they mark code the compiler could not optimise, not bugs, and this app
// does not use the compiler (next.config.js). Errors fail CI; warnings are only shown.
import { defineConfig, globalIgnores } from 'eslint/config';
import nextVitals from 'eslint-config-next/core-web-vitals';

export default defineConfig([
    ...nextVitals,
    {
        rules: {
            'react-hooks/set-state-in-effect': 'warn',
            'react-hooks/refs': 'warn',
            'react-hooks/purity': 'warn',
        },
    },
    globalIgnores(['.next/**', 'public/**']),
]);
