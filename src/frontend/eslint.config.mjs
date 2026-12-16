// ESLint with Next.js's recommended rules. Runs with `npm run lint` and in CI (.github/workflows/frontend.yml).
// The React Compiler checks only warn: they flag code the compiler cannot optimise, not bugs, and this app does not
// use the compiler. Errors fail CI; warnings do not.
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
