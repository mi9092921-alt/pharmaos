// Flat ESLint config (ESLint 9). Applies to JS/TS across the monorepo.
// apps/api is Python and is linted by Ruff/Black (see apps/api/pyproject.toml).
import js from '@eslint/js';
import tseslint from 'typescript-eslint';

export default tseslint.config(
  {
    ignores: [
      '**/node_modules/**',
      '**/dist/**',
      '**/.next/**',
      '**/.turbo/**',
      '**/coverage/**',
      'apps/api/**',
      'supabase/**',
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    // Node CLI scripts (not browser code) — console/process are legitimate
    files: [
      'apps/web/scripts/**/*.{mjs,js}',
      'scripts/**/*.{mjs,js}',
      'tools/**/*.{mjs,js}',
      'installer/**/*.{mjs,js}',
    ],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: 'module',
      globals: {
        console: 'readonly',
        process: 'readonly',
        Buffer: 'readonly',
        URL: 'readonly',
        URLSearchParams: 'readonly',
        setTimeout: 'readonly',
        clearTimeout: 'readonly',
        fetch: 'readonly',
        WebSocket: 'readonly',
        TextDecoder: 'readonly',
        TextEncoder: 'readonly',
        __dirname: 'readonly',
        __filename: 'readonly',
        require: 'readonly',
        module: 'readonly',
        exports: 'readonly',
      },
    },
  },
  {
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: 'module',
    },
    rules: {
      // CLAUDE.md forbidden action #11: no console.log in production code.
      'no-console': ['warn', { allow: ['warn', 'error'] }],
      '@typescript-eslint/no-unused-vars': [
        'error',
        { argsIgnorePattern: '^_', varsIgnorePattern: '^_' },
      ],
    },
  },
  {
    // Build/CI scripts report through stdout; no-console targets production code.
    // Must stay after the global rules block, which would otherwise override it.
    files: ['**/scripts/**/*.{mjs,js}', 'tools/**/*.{mjs,js}', 'installer/**/*.{mjs,js}'],
    rules: { 'no-console': 'off' },
  },
);
